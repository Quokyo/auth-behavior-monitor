import os
import subprocess
import sys

import pytest
from django.conf import settings
from django.test import Client

from sentinel.models import Setting


def test_request_boundary():
    host = settings.ORIGINS["console"].split("//")[1]
    client = Client(HTTP_HOST=host)
    response = client.get("/health")
    assert response.json() == {"service": "console", "ok": True, "run": ""}
    assert response["Cache-Control"] == "no-store"
    assert response["X-Frame-Options"] == "DENY"
    assert client.post("/health", data={}).status_code == 415
    assert client.get("/health", HTTP_HOST="127.0.0.1:99").status_code == 400
    assert client.post("/health", "x" * 65537, content_type="application/json").status_code == 413
    assert client.put("/health").status_code == 405


@pytest.mark.django_db
def test_storage():
    Setting.objects.create(name="control", data={"cycle": 2})
    assert Setting.objects.get(pk="control").data["cycle"] == 2


def test_process_separation(tmp_path):
    env = {**os.environ, "ABM_HOME": str(tmp_path), "ABM_PUBLIC": "0"}
    for role in settings.ROLES:
        p = subprocess.run(
            [
                sys.executable,
                "-c",
                "from sentinel import settings as s; print(s.SESSION_COOKIE_NAME,s.DATABASES['default']['NAME'].name,','.join(s.SITE_KEYS))",
            ],
            env={**env, "ABM_ROLE": role},
            capture_output=True,
            text=True,
            check=True,
        )
        assert p.stdout.strip() == f"abm_{role} {role}.sqlite3 " + (
            "shop,office" if role == "console" else role
        )
    files = list(tmp_path.glob("*.secret"))
    assert len(files) == len({file.read_bytes() for file in files}) == 5
    if os.name == "posix":
        assert all(file.stat().st_mode & 0o077 == 0 for file in files)
    p = subprocess.run(
        [sys.executable, "-c", "import sentinel.settings"],
        env={**env, "ABM_PUBLIC": "1", "ABM_CONSOLE_URL": "http://example.test"},
        capture_output=True,
    )
    assert p.returncode != 0 and b"ImproperlyConfigured" in p.stderr


def test_parent_pipe_uses_separate_descriptor(monkeypatch):
    import threading

    from run import watch_parent

    ready, stop = threading.Event(), threading.Event()
    reader, writer = os.pipe()
    sharing = []
    real = os.set_inheritable

    def remember(fd, inheritable):
        real(fd, inheritable)
        sharing.append((fd == reader, os.get_inheritable(fd)))
        ready.set()

    monkeypatch.setattr(os, "set_inheritable", remember)
    worker = threading.Thread(target=watch_parent, args=(stop, reader), daemon=True)
    worker.start()
    try:
        assert ready.wait(3)
        assert sharing == [(False, False)]
        os.write(writer, b"still connected")
        assert not stop.wait(0.1)
    finally:
        os.close(writer)
        worker.join(4)
        os.close(reader)
    assert stop.is_set() and not worker.is_alive()


@pytest.mark.parametrize(
    ("platform", "role", "preload"),
    [("win32", "console", True), ("win32", "shop", False), ("darwin", "console", False)],
)
def test_numeric_import_before_windows_threads(monkeypatch, platform, role, preload):
    import signal

    import run

    steps = []
    monkeypatch.setattr(run.sys, "argv", ["run.py", "--role", role, "--stdio"])
    monkeypatch.setattr(run.sys, "platform", platform)
    monkeypatch.setattr(run.sys, "stdin", type("Pipe", (), {"fileno": lambda _: 0})())
    monkeypatch.setattr(signal, "signal", lambda *_: None)
    monkeypatch.setenv("ABM_ROLE", role)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(run.threading.Thread, "start", lambda _: steps.append("watch"))
    monkeypatch.setattr(run.importlib, "import_module", steps.append)
    monkeypatch.setattr(run, "serve", lambda *_: steps.append("serve"))

    run.main()

    assert steps == (["sentinel.lab.v2.study"] if preload else []) + ["watch", "serve"]
