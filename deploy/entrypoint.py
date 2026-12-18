"""Supply per-role secrets from one read-only file, never from image layers or argv."""

import json
import os
import subprocess
import sys
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit


def health(role):
    # A local, untrusted HTTP connection is redirected. TLS and proxy identity
    # are checked separately via the real Caddy endpoint.
    import psycopg

    origin = os.environ[f"ABM_{role.upper()}_URL"]
    port = 8740 + ("console", "shop", "office").index(role)
    try:
        client = HTTPConnection("127.0.0.1", port, timeout=3)
        client.request("GET", "/health", headers={"Host": urlsplit(origin).netloc})
        response = client.getresponse()
        if response.status != 301 or response.getheader("Location") != origin + "/health":
            raise SystemExit(1)
        client.close()
        with psycopg.connect(connect_timeout=3) as db:
            if db.execute("SELECT role FROM abm_node_marker").fetchall() != [(role,)]:
                raise SystemExit(1)
            db.execute("SELECT id FROM django_migrations LIMIT 1").fetchone()
    except Exception:
        raise SystemExit(1) from None


def main():
    role = os.environ["ABM_ROLE"]
    if os.environ.get("ABM_PUBLIC") != "1" or role not in ("shop", "office", "console"):
        raise SystemExit("A dedicated public service configuration is required")
    secrets = json.loads(Path("/run/secrets/service.json").read_text("utf8"))
    allowed = {"PGPASSWORD", f"ABM_{role.upper()}_SECRET"}
    for site in ("SHOP", "OFFICE") if role == "console" else (role.upper(),):
        allowed.add(f"ABM_{site}_KEY")
        if role == "console":
            allowed.add(f"ABM_{site}_PREVIOUS_KEY")
    if set(secrets) - allowed:
        raise SystemExit("Unexpected secret variable")
    os.environ.update(secrets)
    command = sys.argv[1:] or ["serve"]
    if command == ["health"]:
        return health(role)
    if command == ["serve"]:
        # Starting a new image on an older schema must fail before serving traffic.
        subprocess.run(["python", "manage.py", "migrate", "--check", "--noinput"], check=True)
        command = ["python", "run.py", "--role", role]
    os.execvp(command[0], command)


if __name__ == "__main__":
    main()
