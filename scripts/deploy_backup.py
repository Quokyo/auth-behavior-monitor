"""Stream a private PostgreSQL backup to age, or restore it in a fresh database."""

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from . import deploy_restore
    from .deploy import ROLES, outside_git, private, require, write
else:
    import deploy_restore

    from deploy import ROLES, outside_git, private, require, write


def db(node, role, *args, admin=False):
    """The password is read inside the database container only."""
    password = "admin" if admin else "password"
    return [
        "docker",
        "compose",
        "--file",
        str(node / "compose.yaml"),
        "exec",
        "-T",
        "db-" + role,
        "sh",
        "-ec",
        f'export PGPASSWORD="$(cat /run/secrets/{password})"; exec "$@"',
        "sh",
        *args,
    ]


def run(cmd):
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True)
    require(proc.returncode == 0, "Ошибка команды PostgreSQL. Проверьте узел и доступ к базе.")
    return proc.stdout


def pipe(source, target, *, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL):
    # Never leave plaintext on disk. A successful consumer alone is not enough:
    # age could have encrypted a truncated dump or pg_restore could see early EOF.
    with subprocess.Popen(
        source, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as a:
        try:
            b = subprocess.run(target, stdin=a.stdout, stdout=stdout, stderr=subprocess.DEVNULL)
        finally:
            a.stdout.close()
        require(a.wait() == b.returncode == 0, "Сбой конвейера PostgreSQL и age")


def auth(node, metadata):
    key = (node / "backup.auth.key").read_text("ascii")
    require(re.fullmatch(r"[a-f0-9]{64}", key), "Проверьте ключ проверки резервной копии")
    content = json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode()
    return hmac.digest(bytes.fromhex(key), content, "sha256").hex()


def sql(node, role, name, statement, *, admin=False):
    """Quiet, transactional PostgreSQL command. No untrusted identifiers or row output."""
    return run(
        db(
            node,
            role,
            "psql",
            "-X",
            "-w",
            "-U",
            "postgres" if admin else "abm_app",
            "-d",
            name,
            "--set=ON_ERROR_STOP=on",
            "--single-transaction",
            "-Atqc",
            statement,
            admin=admin,
        )
    )


def check_db(node, role, name):
    marker = run(
        db(
            node,
            role,
            "psql",
            "-X",
            "-w",
            "-U",
            "abm_app",
            "-d",
            name,
            "-Atqc",
            "SELECT role FROM abm_node_marker WHERE EXISTS "
            "(SELECT 1 FROM django_migrations WHERE app = 'sentinel')",
        )
    )
    require(marker.strip() == role.encode(), "База не готова или принадлежит другой службе")


def save(node, role, image, directory, recipient):
    directory = private(directory)
    require(
        re.fullmatch(r"age1(?:[a-z0-9]{58}|pq1[a-z0-9]{1952})", recipient),
        "Нужен открытый ключ от age-keygen",
    )
    check_db(node, role, "abm")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    suffix = f"{role}-{stamp}-{secrets.token_hex(4)}"
    archive = directory / suffix
    with tempfile.TemporaryDirectory(dir=directory, prefix=".partial-") as tmp:
        path = Path(tmp)
        with (path / "data.age").open("x+b") as output:
            pipe(
                db(
                    node,
                    role,
                    "pg_dump",
                    "-w",
                    "-U",
                    "abm_app",
                    "-d",
                    "abm",
                    "--format=custom",
                    "--no-owner",
                    "--no-privileges",
                ),
                ["age", "-r", recipient],
                stdout=output,
            )
            output.flush()
            os.fsync(output.fileno())
            require(output.tell() > 0, "Пустая резервная копия")
            output.seek(0)
            metadata = {
                "format": 1,
                "role": role,
                "utc": stamp,
                "image": image,
                "sha256": hashlib.file_digest(output, "sha256").hexdigest(),
            }
        os.chmod(path / "data.age", 0o600)
        write(path / "metadata.json", {**metadata, "hmac": auth(node, metadata)}, 0o600)
        path.rename(archive)
    return archive


def verify(node, role, archive, source):
    metadata = json.loads((archive / "metadata.json").read_text("utf8"))
    require(isinstance(metadata, dict), "Неверные метаданные")
    signature = metadata.pop("hmac", None)
    require(
        isinstance(signature, str) and hmac.compare_digest(auth(node, metadata), signature),
        "Подпись метаданных не совпала",
    )
    require(
        metadata.get("role") == role and metadata.get("format") == 1, "Неверная служба или формат"
    )
    digest = hashlib.file_digest(source, "sha256").hexdigest()
    require(digest == metadata["sha256"], "Архив повреждён")
    source.seek(0)
    return metadata


def restore(node, role, image, archive, identity):
    archive = private(archive)
    identity = outside_git(identity)
    require(
        identity.is_file() and not stat.S_IMODE(identity.stat().st_mode) & 0o077,
        "Закройте доступ к файлу расшифрования",
    )
    require(not (archive / "data.age").is_symlink(), "Неверный путь к архиву")
    with (archive / "data.age").open("rb") as source:
        metadata = verify(node, role, archive, source)
        require(metadata["image"] == image, "Сначала разверните версию из резервной копии")
        name = "abm_pending_" + secrets.token_hex(8)
        run(
            db(
                node,
                role,
                "createdb",
                "-w",
                "-U",
                "postgres",
                "-O",
                "abm_app",
                "-T",
                "template0",
                name,
                admin=True,
            )
        )
        try:
            sql(node, role, "postgres", deploy_restore.prepare(name), admin=True)
            pipe(
                ["age", "-d", "-i", str(identity)],
                db(
                    node,
                    role,
                    "pg_restore",
                    "-w",
                    "-U",
                    "abm_app",
                    "-d",
                    name,
                    "--exit-on-error",
                    "--single-transaction",
                    "--no-owner",
                    "--no-privileges",
                ),
                stdin=source,
            )
            check_db(node, role, name)
            result = sql(node, role, name, deploy_restore.cleanup(name, role))
            require(result.strip() == deploy_restore.CLEAN, "Проверка очистки не пройдена.")
            target, finalize = deploy_restore.publish(name)
            sql(node, role, "postgres", finalize, admin=True)
        except (OSError, ValueError, KeyboardInterrupt) as exc:
            # Never expose a failed copy as an abm_restore_* candidate.
            try:
                sql(node, role, "postgres", deploy_restore.quarantine(name), admin=True)
            except (OSError, ValueError) as isolation_error:
                raise ValueError(
                    f"Восстановление прервано. Не удалось подтвердить изоляцию базы {name}."
                ) from isolation_error
            raise ValueError(
                f"Восстановление не завершено. Подключения к временной базе {name} запрещены."
            ) from exc
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", required=True, type=Path)
    parser.add_argument("--role", choices=ROLES, required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    create = commands.add_parser("save")
    create.add_argument("--directory", type=Path, required=True)
    create.add_argument("--recipient", required=True)
    recover = commands.add_parser("restore")
    recover.add_argument("--archive", required=True, type=Path)
    recover.add_argument("--identity", required=True, type=Path)
    args = parser.parse_args()
    if os.name != "posix":
        raise SystemExit("Run on Linux or macOS with POSIX file permissions.")
    try:
        node = private(args.node)
        services = json.loads((node / "compose.yaml").read_text("utf8"))["services"]
        require(args.role in services, "Служба отсутствует на этом узле")
        image = services[args.role]["image"]
        if args.action == "save":
            print(save(node, args.role, image, args.directory, args.recipient))
        else:
            print(restore(node, args.role, image, args.archive, args.identity))
    except (ValueError, KeyError, OSError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
