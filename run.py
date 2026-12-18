"""Single entry point for source installs, the bundled local engine and one server role."""

import argparse
import importlib
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROLES = ("console", "shop", "office")


def supervise(args, stop):
    if os.getenv("ABM_PUBLIC", "0") != "0":
        raise SystemExit("Select exactly one --role for a server process.")
    processes = []
    try:
        for role in ROLES:
            cmd = [sys.executable]
            if not getattr(sys, "frozen", False):
                cmd.append(str(Path(__file__).resolve()))
            cmd.extend(["--role", role, "--stdio"])
            child = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
            processes.append(child)
        while not stop.wait(0.3):
            if any(child.poll() is not None for child in processes):
                raise SystemExit("Service stopped. Check storage and ports.")
    finally:
        for child in processes:
            child.stdin.close()
        for child in processes:
            try:
                child.wait(timeout=6)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait(timeout=6)


def background(stop, site):
    from django.core.management import call_command
    from django.db import close_old_connections

    from sentinel import bridge
    from sentinel.housekeeping import cleanup

    log = logging.getLogger("worker")
    next_sync = next_cleanup = 0
    while not stop.is_set():
        try:
            close_old_connections()
            now = time.monotonic()
            if site and now >= next_sync:
                next_sync = now + 5
                try:
                    bridge.refresh()
                except bridge.Unavailable:
                    pass
            if site:
                bridge.drain()
            if now >= next_cleanup:
                next_cleanup = now + 300
                call_command("clearsessions", verbosity=0)
                cleanup()
            close_old_connections()
        except Exception as exc:
            log.error("Background task failed (%s)", type(exc).__name__)
        stop.wait(0.6)


def serve(role, stop):
    from django.conf import settings
    from django.core.management import call_command
    from django.core.wsgi import get_wsgi_application
    from waitress.server import create_server

    app = get_wsgi_application()
    if not settings.PUBLIC:
        call_command("migrate", interactive=False, verbosity=0)
    options = {}
    if settings.PUBLIC:
        proxy = os.environ["ABM_TRUSTED_PROXY"]
        if not proxy or "*" in proxy:
            raise SystemExit("Use the reverse proxy's dedicated address.")
        options.update(
            trusted_proxy=proxy,
            trusted_proxy_count=1,
            trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto"},
        )
    sockets = {}
    server = create_server(
        app,
        map=sockets,
        host=os.environ.get("ABM_BIND", "127.0.0.1") if settings.PUBLIC else "127.0.0.1",
        port=settings.BASE_PORT + ROLES.index(role),
        threads=6,
        max_request_body_size=65536,
        max_request_header_size=16384,
        channel_timeout=20,
        ident="ABM",
        **options,
    )
    thread = threading.Thread(target=background, args=(stop, role != "console"), daemon=True)
    thread.start()
    print("Serving", role, settings.ORIGINS[role], flush=True)
    from waitress import wasyncore

    try:
        while not stop.is_set():
            wasyncore.loop(timeout=0.25, map=sockets, count=1)
    finally:
        server.task_dispatcher.shutdown(timeout=3)
        server.close()
        thread.join(timeout=3)


def watch_parent(stop, source):
    # A blocking read must not own sys.stdin or the CRT lock on descriptor 0.
    # Libraries imported later by a request may inspect the original stream.
    try:
        with os.fdopen(os.dup(source), "rb", buffering=0) as pipe:
            os.set_inheritable(pipe.fileno(), False)
            while pipe.read(1):
                pass
    finally:
        stop.set()


def report_slow_experiment():
    # CI runs an isolated synthetic example. Only publish code locations, never arguments.
    for frame in sys._current_frames().values():
        stack = []
        active = False
        while frame:
            code = frame.f_code
            if frame.f_globals.get("__name__") == "sentinel.research" and code.co_name == "start":
                active = True
            if len(stack) < 14:
                stack.append(f"{Path(code.co_filename).name}:{frame.f_lineno}/{code.co_name}")
            frame = frame.f_back
        if active:
            print("::warning title=Experiment in progress::" + " <- ".join(stack), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--role", choices=("all", *ROLES), default=os.environ.get("ABM_ROLE", "all")
    )
    parser.add_argument("--home", type=Path)
    parser.add_argument("--port", type=int)
    parser.add_argument("--stdio", action="store_true", help="Stop when the parent closes stdin")
    args = parser.parse_args()
    if args.home:
        os.environ["ABM_HOME"] = str(args.home.resolve())
    if args.port:
        os.environ["ABM_PORT"] = str(args.port)
    os.environ["DJANGO_SETTINGS_MODULE"] = "sentinel.settings"
    stop = threading.Event()

    def halt(*_):
        stop.set()

    signal.signal(signal.SIGTERM, halt)
    signal.signal(signal.SIGINT, halt)
    if args.role == "console" and sys.platform == "win32":
        # Load the native NumPy/SciPy extensions on the main thread. A cold import in
        # a Waitress thread can stall at multiarray initialization on Windows.
        importlib.import_module("sentinel.lab.v2.study")
    if args.stdio:
        threading.Thread(target=watch_parent, args=(stop, sys.stdin.fileno()), daemon=True).start()
    if args.role == "console" and os.getenv("GITHUB_ACTIONS") == "true" and args.stdio:
        check = threading.Timer(75, report_slow_experiment)
        check.daemon = True
        check.start()
    if args.role == "all":
        supervise(args, stop)
    else:
        os.environ["ABM_ROLE"] = args.role
        serve(args.role, stop)


if __name__ == "__main__":
    main()
