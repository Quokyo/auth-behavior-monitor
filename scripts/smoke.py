"""No external services. Start clean instances and make real HTTP requests."""

import argparse
import contextlib
import http.cookiejar
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("console", "shop", "office")


def wait(fetch, seconds=35):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            value = fetch()
            if value:
                return value
        except OSError, ValueError:
            pass
        time.sleep(0.2)
    raise AssertionError("Service did not reach expected state in time")


def ports():
    for _ in range(50):
        base = 20000 + secrets.randbelow(30000)
        with contextlib.ExitStack() as stack:
            try:
                for i in range(3):
                    sock = stack.enter_context(socket.socket())
                    sock.bind(("127.0.0.1", base + i))
                return base
            except OSError:
                continue
    raise OSError("Unable to find three free ports")


class Client:
    def __init__(self, url):
        self.url = url
        self.http = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        )

    def request(self, path, body=None, expected=200):
        headers = {"Origin": self.url}
        if body is not None:
            headers.update({"X-CSRFToken": self.get()["csrf"], "Content-Type": "application/json"})
        req = urllib.request.Request(
            self.url + path,
            data=None if body is None else json.dumps(body).encode(),
            headers=headers,
        )
        try:
            response = self.http.open(req, timeout=180 if path == "/api/research" else 10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            data = response.read()
            assert response.code == expected, (path, response.code, data[:150])
            return json.loads(data)

    def get(self, name="state", status=200):
        return self.request("/api/" + name, expected=status)

    def post(self, name, body=None, status=200, **fields):
        return self.request("/api/" + name, {"id": str(uuid4()), **(body or {}), **fields}, status)


class Lab:
    def __init__(self, home, engine=None):
        self.base = ports()
        self.home = home
        self.command = [str(engine)] if engine else [sys.executable, str(ROOT / "run.py")]
        self.processes = {}
        self.clients = {
            role: Client(f"http://127.0.0.1:{self.base + i}") for i, role in enumerate(ROLES)
        }
        self.marker = secrets.token_hex(10)

    def start(self, role):
        p = subprocess.Popen(
            [
                *self.command,
                "--role",
                role,
                "--home",
                str(self.home),
                "--port",
                str(self.base),
                "--stdio",
            ],
            stdin=subprocess.PIPE,
            env={**os.environ, "ABM_INSTANCE": self.marker, "ABM_PUBLIC": "0"},
        )
        self.processes[role] = p
        for key in ROLES if role == "all" else (role,):

            def ready(client=self.clients[key]):
                assert p.poll() is None, "Engine exited prematurely"
                return client.request("/health").get("run") == self.marker

            wait(ready, 60)

    def stop(self, role):
        p = self.processes.pop(role)
        p.stdin.close()
        try:
            assert p.wait(15) == 0
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        for key in list(self.processes)[::-1]:
            self.stop(key)


def credentials():
    return {"username": "student" + secrets.token_hex(3), "password": secrets.token_urlsafe(24)}


def smoke(engine=None):
    with tempfile.TemporaryDirectory() as home, Lab(home, engine) as lab:
        lab.start("all")
        admin, shop, office = lab.clients.values()
        wait(lambda: shop.get()["policy"] and office.get()["policy"])
        assert admin.get()["setup"]
        admin.post("register", credentials())
        d = credentials()
        shop.post("register", d)
        shop.post("scenario", {"name": "home"})
        start = time.monotonic()
        shop.post("login", d)
        elapsed = round(1000 * (time.monotonic() - start))
        assert shop.get()["user"]["username"] == d["username"]
        assert office.get()["user"] is None

        def completed():
            found = admin.get("events")["events"]
            return found if found and found[0]["outcome"] == "ok" else None

        events = wait(completed)
        assert len(events) == 1 and events[0]["site"] == "shop"
        evaluation = events[0]["evaluation"]
        assert not events[0]["fallback"] and evaluation["baseline"], {
            "fallback": events[0]["fallback"],
            "engine": evaluation["engine"],
            "baseline": evaluation["baseline"],
            "score": evaluation["score"],
            "login_ms": elapsed,
        }
        assert d["password"] not in json.dumps(events) and d["username"] not in json.dumps(events)
        assert "192.0.2.7" not in json.dumps(events)
        shop.post("logout")
        assert shop.get()["user"] is None
        print("PASS: registration, session, risk, actual outcome, isolation and logout")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path)
    smoke(parser.parse_args().engine)
