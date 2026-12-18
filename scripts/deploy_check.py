"""Exercise two private Linux Compose projects on a disposable GitHub runner."""

import base64
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

if __package__:
    from . import deploy, deploy_backup
else:
    import deploy_backup

    import deploy

IMAGE = "local/abm:ci"
CLIENT = "172.29.246.220"
DOMAINS = {s: s + ".ci.test" for s in deploy.ROLES}


def run(*args, stdin="", capture=False, check=True):
    # No raw service logs, credentials or probe requests in public build output.
    result = subprocess.run(
        args, input=stdin, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    if check and result.returncode:
        # Only the tool and exit status leave the test process.
        raise RuntimeError(f"{Path(args[0]).name} exited with status {result.returncode}")
    if capture:
        return result.stdout.strip()


def certificates(root, domains):
    """Use a private throwaway CA. No DNS registration or external issuer."""
    ca = root / "root.crt"
    key = root / "root.key"
    run(
        "openssl",
        "req",
        "-newkey",
        "ec",
        "-pkeyopt",
        "ec_paramgen_curve:prime256v1",
        "-x509",
        "-nodes",
        "-days",
        "1",
        "-subj",
        "/CN=ABM isolated CI",
        "-addext",
        "basicConstraints=critical,CA:TRUE",
        "-addext",
        "keyUsage=critical,keyCertSign,cRLSign",
        "-addext",
        "subjectKeyIdentifier=hash",
        "-keyout",
        key,
        "-out",
        ca,
    )
    for node, roles in deploy.NODES.items():
        dest = root / node
        deploy.write(dest / "ci-root.crt", ca.read_text())
        req, private = dest / "site.csr", dest / "site.key"
        run(
            "openssl",
            "req",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-nodes",
            "-subj",
            "/CN=" + domains[roles[0]],
            "-keyout",
            private,
            "-out",
            req,
        )
        ext = dest / "site.ext"
        deploy.write(
            ext,
            "basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\n"
            "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n"
            "extendedKeyUsage=serverAuth\nsubjectAltName="
            + ",".join("DNS:" + domains[r] for r in roles)
            + "\n",
        )
        run(
            "openssl",
            "x509",
            "-req",
            "-in",
            req,
            "-CA",
            ca,
            "-CAkey",
            key,
            "-CAcreateserial",
            "-out",
            dest / "site.crt",
            "-days",
            "1",
            "-extfile",
            ext,
        )
        os.chmod(private, 0o444)  # Only this file is mounted, from inside a 0700 directory.


def credentials():
    return {
        "password": secrets.token_urlsafe(24),
        "otp": base64.b32encode(secrets.token_bytes(20)).decode("ascii"),
    }


def setup(auth):
    return f"""
from django.contrib.auth.models import User
from sentinel.models import Profile
from sentinel.identity import seal
user = User.objects.create_superuser(username='synthetic', password={auth["password"]!r})
Profile.objects.create(user=user, otp=seal({auth["otp"]!r}))
"""


def forwarded(client):
    return f"""
from sentinel import bridge
from sentinel.models import Rate
def recorded(address):
    return Rate.objects.filter(token=bridge.digest("frequency", "ip:" + address)).exists()
assert recorded({client!r}), "The actual client was not identified"
assert not any(recorded(s) for s in ("192.0.2.1", "192.0.2.3", "192.0.2.4"))
"""


def probe(root, auth=None):
    roles = deploy.ROLES if auth else deploy.NODES["sites"]
    urls = {r: "https://" + DOMAINS[r] for r in roles}
    run(
        "docker",
        "run",
        "--rm",
        "-i",
        "--network",
        deploy.EDGE,
        "--ip",
        CLIENT,
        "--entrypoint",
        "python",
        "--read-only",
        "--cap-drop=ALL",
        "-v",
        f"{root}/analysis/ci-root.crt:/ci-root.crt:ro",
        "-v",
        f"{deploy.REPO}/deploy/probe.py:/probe.py:ro",
        "-e",
        "SSL_CERT_FILE=/ci-root.crt",
        IMAGE,
        "/probe.py",
        stdin=json.dumps({"urls": urls, **(auth or {})}),
    )


def compose(root, node, *args, **kwargs):
    return run("docker", "compose", "-f", root / node / "compose.yaml", *args, **kwargs)


def shell(root, code, role="console"):
    compose(
        root,
        "analysis" if role == "console" else "sites",
        "exec",
        "-T",
        role,
        "python",
        "deploy/entrypoint.py",
        "python",
        "manage.py",
        "shell",
        "--verbosity",
        "0",
        stdin=code,
    )


def heartbeat(root):
    # A previous success must not mask a stale signature or a failed restart.
    shell(
        root,
        """
from sentinel.models import Setting
Setting.objects.filter(pk__in=['peer:shop', 'peer:office']).delete()
""",
    )
    for _ in range(30):
        try:
            shell(
                root,
                """
from sentinel import control
for role in ('shop', 'office'):
    item = control.status(role)
    assert item['connected'] and item['current'] == item['active'] > 0
""",
            )
            return
        except RuntimeError:
            time.sleep(1)
    raise RuntimeError("The sites did not resynchronize")


def rotation(root):
    print("Checking dual-key rollout and retirement", flush=True)
    deploy.rotate(root, "shop")

    def restart(node, role):
        compose(
            root,
            node,
            "up",
            "-d",
            "--wait",
            "--wait-timeout",
            "120",
            "--no-deps",
            "--force-recreate",
            role,
        )
        heartbeat(root)

    restart("analysis", "console")  # old key accepted
    restart("sites", "shop")  # new key accepted
    deploy.rotate(root, "shop", finish=True)
    restart("analysis", "console")  # new key only


def outage(root):
    print("Checking site availability during analyzer outage", flush=True)
    compose(root, "analysis", "stop", "console")
    probe(root)
    for role in deploy.NODES["sites"]:
        shell(
            root,
            """
import uuid
from sentinel import bridge
policy = bridge.cached()
for op, row in policy["rules"]["matrix"].items():
    result = bridge.decide({}, uuid.uuid4(), uuid.uuid4(), op)
    assert result["fallback"] and result["actual"] == row[4]
""",
            role,
        )
    compose(root, "analysis", "up", "-d", "--wait", "--wait-timeout", "120")
    heartbeat(root)


def round_trip(root):
    identity = root / "identity"
    run("age-keygen", "-o", identity)
    recipient = run("age-keygen", "-y", identity, capture=True)
    for node, roles in deploy.NODES.items():
        for role in roles:
            print("Backup and restore", role, flush=True)
            directory = root / node
            archive = deploy_backup.save(directory, role, IMAGE, root, recipient)
            name = deploy_backup.restore(directory, role, IMAGE, archive, identity)
            if role == "console":
                users = deploy_backup.run(
                    deploy_backup.db(
                        directory,
                        role,
                        "psql",
                        "-X",
                        "-w",
                        "-U",
                        "abm_app",
                        "-d",
                        name,
                        "-Atqc",
                        "SELECT count(*) FROM auth_user WHERE username = 'synthetic'",
                    )
                )
                assert users.strip() == b"1"


def exercise(root):
    for node, roles in deploy.NODES.items():
        print("Checking", node, "and starting its private databases", flush=True)
        compose(root, node, "config", "-q")
        compose(
            root, node, "up", "-d", "--wait", "--wait-timeout", "180", *("db-" + s for s in roles)
        )
        for role in roles:
            print("Migrating", role, flush=True)
            compose(
                root,
                node,
                "run",
                "--rm",
                "-T",
                "--no-deps",
                role,
                "python",
                "manage.py",
                "migrate",
                "--noinput",
            )
    for node in ("analysis", "sites"):
        print("Checking application health", node, flush=True)
        compose(root, node, "up", "-d", "--wait", "--wait-timeout", "180")
    print("Checking HTTPS, operator MFA, signed heartbeats and trusted proxy", flush=True)
    auth = credentials()
    shell(root, setup(auth))
    probe(root, auth)
    shell(root, forwarded(CLIENT))
    rotation(root)
    round_trip(root)
    outage(root)
    print("Server checks passed", flush=True)


def main():
    if not (sys.platform == "linux" and os.getenv("GITHUB_ACTIONS") == "true"):
        raise SystemExit("Use only on a disposable GitHub-hosted Linux runner")
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as tmp:
        root = deploy.generate(Path(tmp) / "nodes", DOMAINS, IMAGE, isolated=True)
        certificates(root, DOMAINS)
        run("docker", "network", "create", "--internal", "--subnet", "172.29.246.0/24", deploy.EDGE)
        try:
            exercise(root)
        finally:
            # Only these two ephemeral CI projects are removed, never a deployment.
            for node in deploy.NODES:
                compose(root, node, "down", "-v", "--remove-orphans", check=False)
            run("docker", "network", "rm", deploy.EDGE, check=False)


if __name__ == "__main__":
    main()
