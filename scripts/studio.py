"""Launch the same application as run.py in an isolated VS Code workspace."""

import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("console", "shop", "office")
BASE = 9740
HOST = "127.0.0.1"


def prepare():
    directory = ROOT / ".local" / "studio" / "data"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not directory.resolve().is_relative_to(ROOT.resolve()):
        raise SystemExit("Хранилище демонстрации должно остаться в .local проекта")
    if not (ROOT / "dist" / "index.html").exists():
        raise SystemExit("Выполните npm run setup в корне проекта")
    for port in range(BASE, BASE + len(ROLES)):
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


def main():
    directory = prepare()
    marker = secrets.token_hex(16)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ABM_")}
    env.update(ABM_PUBLIC="0", ABM_INSTANCE=marker, PYTHONUTF8="1", PYTHONNOUSERSITE="1")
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
            str(BASE),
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
        while not all(ready(BASE + i, role, marker) for i, role in enumerate(ROLES)):
            if process.poll() is not None or time.monotonic() > until:
                raise SystemExit("Не все службы готовы. Проверьте ошибки в терминале.")
            time.sleep(0.2)
        print(f"Кабинет готов http://{HOST}:{BASE}", flush=True)
        print(f"Магазин http://{HOST}:{BASE + 1}     Бюро http://{HOST}:{BASE + 2}", flush=True)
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
