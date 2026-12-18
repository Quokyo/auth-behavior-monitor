"""Launch the same application as run.py in an isolated VS Code workspace."""

import argparse
import json
import os
import re
import secrets
import signal
import socket
import stat
import subprocess
import sys
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("console", "shop", "office")
BASE = 9740
DEMO_BASE = 9840
HOST = "127.0.0.1"
DATA_FILES = (
    {f"{role}.sqlite3{suffix}" for role in ROLES for suffix in ("", "-journal", "-wal", "-shm")}
    | {role + "_secret.secret" for role in ROLES}
    | {"shop_key.secret", "office_key.secret"}
)


def plain_directory(path, *, create=False):
    try:
        if path.is_symlink() or path.is_junction():
            return False
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        return path.is_dir() and path.resolve(strict=True) == path
    except OSError:
        return False


def single_file(path, *, optional=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return optional
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def storage(demo, *, create=False):
    # Check each component before creating its child, even for an in-project redirect.
    directory = ROOT.resolve()
    for part in (".local", "rehearsal") if demo else (".local", "studio", "data"):
        directory /= part
        if not plain_directory(directory, create=create):
            raise SystemExit("Проверьте каталоги .local проекта. Ссылки не допускаются.")
    return directory


def prepare(*, demo=False):
    base = DEMO_BASE if demo else BASE
    directory = storage(demo, create=True)
    if not demo and not all(single_file(directory / name, optional=True) for name in DATA_FILES):
        raise SystemExit("Для баз и ключей в .local нужны обычные файлы без ссылок.")
    if not (ROOT / "dist" / "index.html").exists():
        raise SystemExit("Выполните npm run setup в корне проекта")
    for port in range(base, base + len(ROLES)):
        try:
            with socket.socket() as test:
                if os.name == "posix":
                    # Match Waitress when the previous demonstration left sockets in TIME_WAIT.
                    test.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                test.bind((HOST, port))
                test.listen(1)
        except OSError as exc:
            raise SystemExit(
                f"Порт {port} занят. Остановите предыдущий запуск через Shift+F5."
            ) from exc
    return directory


def ready(port, role, marker):
    connection = HTTPConnection(HOST, port, timeout=1)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        return response.status == 200 and json.loads(response.read(4096)) == {
            "service": role,
            "ok": True,
            "run": marker,
        }
    except OSError, ValueError, HTTPException:
        return False
    finally:
        connection.close()


def discard_trials(parent):
    """Remove only isolated trial directories left by this project's debugger."""
    if parent != storage(True):
        raise SystemExit("Некорректный путь к временным базам")
    allowed = DATA_FILES | {".trial"}
    for trial in parent.iterdir():
        if not re.fullmatch("trial-[0-9a-f]{32}", trial.name) or not plain_directory(trial):
            continue
        tag = trial / ".trial"
        files = list(trial.iterdir())
        if not all(p.name in allowed and single_file(p) for p in files):
            continue
        if (
            tag in files
            and tag.stat().st_size == len(trial.name)
            and tag.read_bytes() == trial.name.encode("ascii")
        ):
            for p in files:
                if p != tag:
                    p.unlink()
            tag.unlink()
            trial.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--pilot-demo", action="store_true")
    modes.add_argument("--finish-demo", action="store_true")
    options = parser.parse_args()
    if options.finish_demo:
        # VS Code terminates the entire debuggee process group, bypassing Python finally blocks.
        # Only the post-debug task runs after all listeners have stopped.
        discard_trials(prepare(demo=True))
        return
    if options.pilot_demo:
        parent = prepare(demo=True)
        directory = parent / ("trial-" + secrets.token_hex(16))
        try:
            directory.mkdir(mode=0o700)
            if not plain_directory(directory) or any(directory.iterdir()):
                raise OSError
            with (directory / ".trial").open("xb") as tag:
                tag.write(directory.name.encode("ascii"))
        except OSError:
            raise SystemExit("Не удалось создать пустой каталог репетиции.") from None
        try:
            launch(directory, True)
        finally:
            discard_trials(prepare(demo=True))
    else:
        launch(prepare(), False)


def launch(directory, demo):
    base = DEMO_BASE if demo else BASE
    marker = secrets.token_hex(16)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ABM_")}
    env.update(ABM_PUBLIC="0", ABM_INSTANCE=marker, PYTHONUTF8="1", PYTHONNOUSERSITE="1")
    if demo:
        env.update(
            ABM_PILOT_OPEN="1",
            ABM_CONTACT="Локальная репетиция · только вымышленные данные",
            ABM_PILOT_END=str(int(time.time()) + 3600),
        )
        print("Репетиция на один час. При обычной остановке временные данные удалятся.", flush=True)
    print("Подготовка локальных баз и запуск трёх служб…", flush=True)
    process = subprocess.Popen(
        [
            sys.executable,
            str(ROOT / "run.py"),
            "--role",
            "all",
            "--home",
            str(directory),
            "--port",
            str(base),
            "--stdio",
        ],
        cwd=ROOT,
        stdin=subprocess.PIPE,
        env=env,
    )

    def finish(*_):
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, finish)
        until = time.monotonic() + 70
        while not all(ready(base + i, role, marker) for i, role in enumerate(ROLES)):
            if process.poll() is not None or time.monotonic() > until:
                raise SystemExit("Не все службы готовы. Проверьте ошибки в терминале.")
            time.sleep(0.2)
        print(f"Кабинет готов http://{HOST}:{base}", flush=True)
        print(f"Магазин http://{HOST}:{base + 1}     Бюро http://{HOST}:{base + 2}", flush=True)
        print("Остановить все службы можно через Shift+F5 или Ctrl+C в терминале.", flush=True)
        if process.wait():
            raise SystemExit("Приложение завершилось с ошибкой")
    except KeyboardInterrupt:
        pass
    finally:
        process.stdin.close()
        try:
            process.wait(18)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(8)


if __name__ == "__main__":
    main()
