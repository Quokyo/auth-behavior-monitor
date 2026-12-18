"""Verify VS Code profiles over DAP, without opening VS Code or a browser.

Default: 01, 02 and 05. Use --extra for 03 and 04 only, or --all for all five.

Reuse a copy of the project's prepared dependencies where available. Pass --adapter with the path to
the Python Debugger extension's bundled/libs/debugpy/adapter directory, or install
debugpy separately. All databases, build files and debug sessions are disposable.
"""

import argparse
import ast
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, suppress
from http.client import HTTPConnection, HTTPException
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
ROLES = ("console", "shop", "office")


class CheckError(Exception):
    pass


def require(ok, message):
    if not ok:
        raise CheckError(message)


def workspace(directory, *, install=False):
    # Explicit project inputs only. Never copy a .local tree, database, or user settings.
    files = [
        ".vscode/launch.json",
        ".vscode/tasks.json",
        "scripts/studio.mjs",
        "scripts/studio_hash.mjs",
        "scripts/check_paths.mjs",
        "scripts/studio.py",
        "scripts/lesson.py",
        "scripts/experiment.py",
        "run.py",
        "dev.txt",
        "package.json",
        "package-lock.json",
        "tsconfig.json",
    ]
    # Copy the same source modules that F5 imports, including the control model.
    sources = {
        "web": {".js", ".css", ".tsx", ".ts", ".svg", ".html", ".woff2", ".png"},
        "sentinel": {".py"},
    }
    for folder, extensions in sources.items():
        files.extend(
            str(path.relative_to(ROOT))
            for path in (ROOT / folder).rglob("*")
            if path.suffix in extensions and path.is_file()
        )
    reference = "sentinel/lab/v2/reference.json"
    if (ROOT / reference).is_file():
        files.append(reference)
    for name in files:
        source = ROOT / name
        require(source.is_file() and not source.is_symlink(), "Missing project source")
        dest = directory / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    # The normal F5 path must work without package downloads.
    for name in () if install else (".venv", "node_modules"):
        require(
            (ROOT / name / ".abm-deps").is_file(),
            "Use npm run setup before the offline check",
        )
        shutil.copytree(
            ROOT / name,
            directory / name,
            symlinks=True,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    home = directory / "home"
    home.mkdir()
    variables = ("PATH", "SystemRoot", "WINDIR", "ComSpec", "PATHEXT", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in variables if key in os.environ}
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        TMPDIR=str(home),
        TEMP=str(home),
        TMP=str(home),
        PYTHONUTF8="1",
        PYTHONNOUSERSITE="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    if install:
        subprocess.run(
            ["node", "scripts/studio.mjs", "install"],
            cwd=directory,
            env=env,
            timeout=420,
            check=True,
        )
    env.update(
        PIP_NO_INDEX="1",
        npm_config_offline="true",
        npm_config_update_notifier="false",
        # Exercise isolation from unrelated server and pilot settings.
        ABM_PILOT_OPEN="1",
        ABM_PILOT_END="0",
        ABM_PORT="99999",
        ABM_HOME=str(home / "unused"),
        ABM_PUBLIC="1",
    )
    return env


def resolve(value, directory):
    if isinstance(value, dict):
        return {key: resolve(v, directory) for key, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, directory) for v in value]
    if isinstance(value, str):
        return value.replace("${workspaceFolder}", str(directory))
    return value


def prepare(directory, profile, env):
    def config(name, key):
        data = json.loads((directory / ".vscode" / name).read_text("utf-8"))[key]
        return resolve(data, directory)

    (launch,) = [
        item
        for item in config("launch.json", "configurations")
        if item["name"].startswith(profile + " ")
    ]
    windows = launch.pop("windows", {})
    if os.name == "nt":
        launch.update(windows)
    module = {"02": "scripts.lesson", "04": "scripts.experiment"}.get(profile, "scripts.studio")
    args = {"04": ["--seed", "224", "--brief"], "05": ["--pilot-demo"]}.get(profile, [])
    python = directory / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    subdir = ".local/rehearsal" if profile == "05" else ".local/studio/data"
    require(
        launch["type"] == "debugpy"
        and launch["request"] == "launch"
        and launch["module"] == module
        and launch["console"] == ("integratedTerminal" if profile == "03" else "internalConsole")
        and launch["subProcess"] is (profile == "03")
        and launch["cwd"] == str(directory)
        and Path(launch["python"]) == python
        and Path(launch["env"]["ABM_HOME"]) == directory / subdir
        and launch.get("args", []) == args,
        "Unexpected launch configuration",
    )
    if profile in {"03", "04"}:
        require(
            set(launch)
            <= {
                "name",
                "type",
                "request",
                "module",
                "python",
                "cwd",
                "env",
                "preLaunchTask",
                "justMyCode",
                "subProcess",
                "console",
                "internalConsoleOptions",
                "args",
            }
            and launch["justMyCode"] is True
            and launch["env"]
            == {
                "PYTHONUTF8": "1",
                "PYTHONNOUSERSITE": "1",
                "ABM_PUBLIC": "0",
                "ABM_HOME": str(directory) + "/.local/studio/data",
                "OPENBLAS_NUM_THREADS": "1",
                "OMP_NUM_THREADS": "1",
            },
            "Unexpected debugger options",
        )
    python_only = profile in {"02", "04"}
    mode = "prepare-python" if python_only else "prepare"
    (task,) = [
        item for item in config("tasks.json", "tasks") if item["label"] == launch["preLaunchTask"]
    ]
    require(
        task["type"] == "process"
        and task["command"] == "node"
        and task["args"] == ["scripts/studio.mjs", mode]
        and task["options"]["cwd"] == str(directory),
        "Unexpected preLaunchTask",
    )
    result = subprocess.run(
        [task["command"], *task["args"]],
        cwd=directory,
        env=env,
        timeout=420,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    require(
        result.returncode == 0 and (python_only or (directory / "dist/index.html").is_file()),
        "preLaunchTask failed",
    )
    return launch


def terminal_command(request, directory, launcher, sockets):
    """Accept only the local adapter's exact launcher request for profile 03."""
    args = request.get("args")
    require(
        request.get("kind") == "integrated"
        and request.get("cwd") == str(directory)
        and not request.get("argsCanBeInterpretedByShell")
        and request.get("env", {}) == {}
        and isinstance(args, list)
        and len(args) == 6,
        "Unexpected terminal request",
    )
    python = directory / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    ports = {str(s["port"]) for s in sockets if s["host"] == HOST and s["internal"] is True}
    port = args[2]
    require(
        isinstance(port, str) and port in ports and port.isdecimal() and 1024 <= int(port) <= 65535,
        "Unexpected launcher port",
    )
    # The extension may report its launcher via adapter/../../debugpy/launcher.
    # Compare that spelling lexically, then run only our own canonical path.
    command = [str(python), str(launcher), port, "--", "-m", "scripts.studio"]
    require(
        args[0] == command[0]
        and isinstance(args[1], str)
        and os.path.normpath(args[1]) == command[1]
        and args[3:] == command[3:]
        and python.is_file()
        and (launcher / "__main__.py").is_file(),
        "Unexpected launcher executable or arguments",
    )
    return command


class Adapter:
    """Root stdio or child DAP channel. Never print packets or debuggee output."""

    def __init__(self, directory, env, adapter, *, connection=None):
        self.directory = directory
        self.env = env
        self.adapter = adapter
        self.connection = connection
        self.terminal = None
        self.sockets = []
        self.allow_terminal = False
        self.experiment_output = None
        self.seq = 0
        self.inbox = queue.Queue()
        self.pending = []
        self.ready_pattern = None
        self.tail = ""
        if connection is None:
            command = [sys.executable, "-B"]
            command.extend([str(adapter)] if adapter else ["-m", "debugpy.adapter"])
            self.process = subprocess.Popen(
                command,
                cwd=directory,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            self.reader, self.writer = self.process.stdout, self.process.stdin
        else:
            connection.settimeout(None)
            self.reader, self.writer = connection.makefile("rb"), connection.makefile("wb")
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        stream = self.reader
        try:
            while True:
                length = 0
                while (line := stream.readline(4096)) != b"\r\n":
                    if not line:
                        return
                    if line.lower().startswith(b"content-length:"):
                        length = int(line.partition(b":")[2])
                if not 0 < length < 4_000_000:
                    return
                message = json.loads(stream.read(length))
                name = message.get("event")
                if name == "debugpySockets":
                    self.sockets = message["body"]["sockets"]
                elif name == "output" and self.experiment_output is not None:
                    if message["body"].get("category") == "stdout":
                        self.experiment_output += message["body"].get("output", "")
                        if len(self.experiment_output) > 2_000_000:
                            return
                elif name == "output" and self.ready_pattern:
                    self.tail = (self.tail + message["body"].get("output", ""))[-512:]
                    if match := self.ready_pattern.search(self.tail):
                        self.inbox.put({"event": "serverReady", "body": {"url": match.group(1)}})
                        self.ready_pattern = None
                        self.tail = ""
                elif message["type"] in {"request", "response"} or name in {
                    "debugpyAttach",
                    "process",
                    "initialized",
                    "stopped",
                    "exited",
                    "terminated",
                }:
                    self.inbox.put(message)
        except OSError, ValueError, KeyError:
            pass
        finally:
            self.inbox.put(None)

    def write(self, **packet):
        self.seq += 1
        data = json.dumps({"seq": self.seq, **packet}).encode()
        self.writer.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
        self.writer.flush()
        return self.seq

    def send(self, command, **arguments):
        return self.write(type="request", command=command, arguments=arguments)

    def start_terminal(self, packet):
        require(
            self.allow_terminal and self.terminal is None and packet["command"] == "runInTerminal",
            "Unexpected reverse DAP request",
        )
        adapter = self.adapter or Path(find_spec("debugpy").origin).parent / "adapter"
        command = terminal_command(
            packet["arguments"], self.directory, adapter.parent / "launcher", self.sockets
        )
        self.terminal = subprocess.Popen(
            command,
            cwd=self.directory,
            env=self.env,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.write(
            type="response",
            command="runInTerminal",
            request_seq=packet["seq"],
            success=True,
            body={"processId": self.terminal.pid},
        )

    def wait(self, key, value, timeout=30):
        deadline = time.monotonic() + timeout
        while True:
            for index, packet in enumerate(self.pending):
                if packet.get(key) == value:
                    return self.pending.pop(index).get("body", {})
            try:
                packet = self.inbox.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                raise CheckError(f"Timeout waiting for {key} {value}") from None
            require(packet is not None, f"Adapter ended before {key} {value}")
            if packet.get("type") == "request":
                self.start_terminal(packet)
                continue
            if value == "serverReady" and packet.get("event") in {"exited", "terminated"}:
                raise CheckError("Studio exited before serverReadyAction")
            require(packet.get("success", True), f"DAP request {packet.get('command')} failed")
            self.pending.append(packet)

    def call(self, command, **arguments):
        return self.wait("request_seq", self.send(command, **arguments))

    def launch(self, configuration, source=None, line=None):
        self.allow_terminal = (
            self.connection is None and configuration.get("console") == "integratedTerminal"
        )
        self.call(
            "initialize",
            clientID="abm-check",
            adapterID="debugpy",
            pathFormat="path",
            linesStartAt1=True,
            columnsStartAt1=True,
            supportsVariableType=True,
            supportsRunInTerminalRequest=self.allow_terminal,
        )
        if "serverReadyAction" in configuration:
            self.ready_pattern = re.compile(configuration["serverReadyAction"]["pattern"])
        request = self.send("attach" if self.connection else "launch", **configuration)
        self.wait("event", "initialized")
        if source:
            lines = line if isinstance(line, tuple) else (line,)
            result = self.call(
                "setBreakpoints",
                source={"path": str(source)},
                breakpoints=[{"line": n} for n in lines],
            )
            confirmed = tuple(bp["line"] for bp in result["breakpoints"] if bp["verified"])
            require(confirmed == lines, "Breakpoint was not verified")
        self.call("configurationDone")
        self.wait("request_seq", request)

    def frame(self, expected, reason):
        event = self.wait("event", "stopped")
        require(event["reason"] == reason, "Unexpected stop reason")
        tid = event["threadId"]
        frame = self.call("stackTrace", threadId=tid, startFrame=0, levels=1)["stackFrames"][0]
        require(
            Path(frame["source"]["path"]).samefile(expected), "Debugger stopped in a different file"
        )
        return tid, frame

    def disconnect(self):
        self.call("disconnect", restart=False, terminateDebuggee=True)

    @contextmanager
    def child(self, source=None, line=None):
        info = self.wait("event", "debugpyAttach")
        pid = info["subProcessId"]
        if self.connection is not None:
            # Nested children reuse the same client listener as their supervisor.
            host, port = self.connection.getpeername()
            require(host == HOST, "Unexpected child DAP host")
        else:
            (port,) = [
                s["port"] for s in self.sockets if s["host"] == HOST and s["internal"] is False
            ]
        endpoint = {"host": HOST, "port": port}
        require(
            info["request"] == "attach"
            and info["connect"] == endpoint
            and type(pid) is int
            and pid > 0
            and type(port) is int
            and 1024 <= port <= 65535,
            "Unexpected child DAP endpoint",
        )
        # Use the same adapter and the announced subprocess. Never attach by arbitrary processId.
        connection = socket.create_connection((HOST, port), timeout=5)
        child = Adapter(self.directory, self.env, self.adapter, connection=connection)
        try:
            child.launch(
                {
                    "type": "debugpy",
                    "subProcessId": pid,
                    "connect": endpoint,
                    "justMyCode": True,
                    "subProcess": True,
                },
                source,
                line,
            )
            require(
                child.wait("event", "process")["systemProcessId"] == pid,
                "Unexpected child identity",
            )
            try:
                yield child
            finally:
                child.call("disconnect", restart=False, terminateDebuggee=False)
        finally:
            child.close()

    def close(self):
        if self.connection is not None:
            with suppress(OSError):
                self.connection.shutdown(socket.SHUT_RDWR)
            self.writer.close()
            self.reader.close()
            self.connection.close()
            return
        self.writer.close()
        for process in (self.process, self.terminal):
            if process is None:
                continue
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)
        self.reader.close()


def lesson(dap, configuration):
    source = dap.directory / "scripts/lesson.py"
    tree = ast.parse(source.read_text("utf-8"))
    (line,) = [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id == "risk"
    ]
    (outcome,) = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Yield)]
    dap.launch(configuration, source, (line, outcome))
    scores = []
    for case in range(3):
        tid, frame = dap.frame(source, "breakpoint")
        require(frame["line"] == line, "Wrong breakpoint location")
        if not case:
            dap.call("stepIn", threadId=tid)
            tid, frame = dap.frame(dap.directory / "sentinel/rules.py", "step")
            require(frame["name"] == "evaluate", "F11 did not enter the risk calculation")
            dap.call("stepOut", threadId=tid)
            tid, frame = dap.frame(source, "step")
        if frame["line"] == line:
            dap.call("next", threadId=tid)
            tid, frame = dap.frame(source, "step")
        scopes = dap.call("scopes", frameId=frame["id"])["scopes"]
        local = next(s for s in scopes if s["name"] == "Locals")
        names = dap.call("variables", variablesReference=local["variablesReference"])["variables"]
        risk = next(item for item in names if item["name"] == "risk")
        values = dap.call("variables", variablesReference=risk["variablesReference"])["variables"]
        score = next(v for v in values if v["name"].strip("'\"") == "score")
        scores.append(int(score["value"]))
        dap.call("continue", threadId=tid)
        tid, frame = dap.frame(source, "breakpoint")
        require(frame["line"] == outcome, "Missing decision breakpoint")
        scopes = dap.call("scopes", frameId=frame["id"])["scopes"]
        local = next(s for s in scopes if s["name"] == "Locals")
        names = dap.call("variables", variablesReference=local["variablesReference"])["variables"]
        actions = {
            v["name"]: v["value"].strip("'\"")
            for v in names
            if v["name"] in ("at_shop", "at_office")
        }
        expected = ("notice", "deny") if case == 2 else ("allow", "allow")
        require(
            (actions.get("at_shop"), actions.get("at_office")) == expected, "Wrong site actions"
        )
        dap.call("continue", threadId=tid)
    require(dap.wait("event", "exited")["exitCode"] == 0, "Lesson failed")
    require(scores == [8, 5, 100], "Unexpected risk scores")
    dap.disconnect()
    print(
        f"PASS 02: scripts/lesson.py:{line}/{outcome}, stepIn rules.evaluate, risk.score {scores}, notice/deny",
        flush=True,
    )


def ports_free(base):
    for port in range(base, base + 3):
        try:
            with socket.socket() as test:
                if os.name == "posix":
                    # A closed HTTP session can leave a TIME_WAIT entry after Shift+F5.
                    test.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                test.bind((HOST, port))
                test.listen(1)
        except OSError:
            return False
    return True


def studio(dap, configuration):
    profile = configuration["name"][:2]
    demo = profile == "05"
    base = 9840 if demo else 9740
    urls = {role: f"http://{HOST}:{base + i}" for i, role in enumerate(ROLES)}
    home = Path(configuration["env"]["ABM_HOME"])
    require(ports_free(base), f"Ports {base}-{base + 2} are busy. Stop the previous session.")
    action = configuration["serverReadyAction"]
    require(
        action["action"] == "openExternally" and action["uriFormat"] == "%s",
        "Unexpected serverReadyAction",
    )
    dap.launch(configuration)
    try:
        shown = dap.wait("event", "serverReady", 85)["url"]
        require(shown == urls["console"], "serverReadyAction did not identify this console")
        require(not ports_free(base), "Port probe missed an active service")
        markers = set()
        for i, role in enumerate(ROLES):
            connection = HTTPConnection(HOST, base + i, timeout=5)
            try:
                for path in ("/health", "/api/state", "/"):
                    connection.request("GET", path)
                    response = connection.getresponse()
                    require(response.status == 200, f"Unexpected response from {role} {path}")
                    body = response.read()
                    if path == "/":
                        require(f'data-app="{role}"'.encode() in body, "Wrong site HTML")
                        continue
                    data = json.loads(body)
                    require(data["service"] == role, "Wrong service role")
                    if path == "/health":
                        require(data["ok"] and data["run"], "Missing service marker")
                        markers.add(data["run"])
                    else:
                        require(
                            data["remote"] is False and data["origins"] == urls, "Wrong environment"
                        )
                        require(
                            data["pilot"]["open"] is demo, "Pilot option leaked between profiles"
                        )
                        require(
                            f"abm_{role}_{base}_csrf=" in response.getheader("Set-Cookie", ""),
                            "Missing per-port cookie namespace",
                        )
            finally:
                connection.close()
        require(len(markers) == 1, "Services belong to different runs")
        if demo:
            require(len(list(home.glob("trial-*/*.sqlite3"))) == 3, "Missing disposable databases")
    finally:
        dap.disconnect()
    released(base)
    if demo:
        tasks = json.loads((dap.directory / ".vscode/tasks.json").read_text("utf8"))["tasks"]
        (task,) = [t for t in tasks if t["label"] == configuration["postDebugTask"]]
        task = resolve(task, dap.directory)
        if os.name == "nt":
            task.update(task.pop("windows"))
        require(
            task["type"] == "process"
            and task["command"] == configuration["python"]
            and task["args"] == ["-m", "scripts.studio", "--finish-demo"]
            and task["options"]["cwd"] == str(dap.directory),
            "Unexpected cleanup task",
        )
        subprocess.run([task["command"], *task["args"]], cwd=dap.directory, timeout=20, check=True)
        require(not any(home.iterdir()), "Trial data survived disconnect")
        saved = dap.directory / ".local/studio/data"
        require(len(list(saved.glob("*.sqlite3"))) == 3, "Normal studio databases disappeared")
    print(
        f"PASS {profile}: serverReadyAction, HTML and API, disconnect, ports {base}-{base + 2} free",
        flush=True,
    )
    return markers.pop()


def released(base):
    end = time.monotonic() + 25
    while not ports_free(base) and time.monotonic() < end:
        time.sleep(0.2)
    require(ports_free(base), "Ports were not released after disconnect")


def request_json(port, path, timeout):
    connection = HTTPConnection(HOST, port, timeout=timeout)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        require(response.status == 200, "Unexpected child HTTP response")
        return json.loads(response.read())
    finally:
        connection.close()


def debug_services(dap, configuration):
    base = 9740
    require(ports_free(base), "Ports 9740-9742 are busy")
    source = dap.directory / "sentinel/views.py"
    tree = ast.parse(source.read_text("utf-8"))
    (line,) = [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id == "info"
    ]
    dap.launch(configuration)
    try:
        require(dap.terminal is not None, "Missing integrated terminal launcher")
        with ExitStack() as stack:
            supervisor = stack.enter_context(dap.child())
            services = [stack.enter_context(supervisor.child(source, line)) for _ in ROLES]
            deadline = time.monotonic() + 55
            for i, role in enumerate(ROLES):
                while True:
                    try:
                        health = request_json(base + i, "/health", 2)
                        break
                    except OSError, HTTPException:
                        require(time.monotonic() < deadline, "Service did not start")
                        time.sleep(0.2)
                if i == 0:
                    marker = health["run"]
                require(
                    marker and health == {"service": role, "ok": True, "run": marker},
                    "Unrelated local service",
                )
            # Pause once in each real HTTP handler, then let all three requests finish.
            with ThreadPoolExecutor(max_workers=3) as executor:
                responses = [
                    executor.submit(request_json, base + i, "/api/state", 45) for i in range(3)
                ]
                for service in services:
                    tid, frame = service.frame(source, "breakpoint")
                    require(
                        frame["name"] == "api" and frame["line"] == line, "Wrong child breakpoint"
                    )
                    service.call("continue", threadId=tid)
                for role, response in zip(ROLES, responses, strict=True):
                    data = response.result()
                    require(data["service"] == role and data["remote"] is False, "Wrong local role")
    finally:
        try:
            dap.disconnect()
        finally:
            released(base)
    print(
        f"PASS 03: supervisor, three child breakpoints at sentinel/views.py:{line}, "
        "GET /api/state, disconnect, ports 9740-9742 free",
        flush=True,
    )


def experiment(dap, configuration):
    dap.experiment_output = ""
    dap.launch(configuration)
    require(dap.wait("event", "exited", 240)["exitCode"] == 0, "Experiment failed")
    dap.disconnect()
    text = dap.experiment_output
    require(
        "Протокол 1 · зерно 224" in text
        and "7 440 событий · 240 аккаунтов" in text
        and "Пересчёт показателей по журналу совпал." in text
        and re.search(r"Ложные тревоги при входе +\d+/1800 .* +\d+/1800 ", text)
        and len(text.splitlines()) <= 16,
        "Wrong synthetic experiment",
    )
    print("PASS 04: protocol 1, seed 224, 7440 test events, independent recount", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", type=Path, help="Path to debugpy/adapter from Python Debugger")
    parser.add_argument("--scratch", type=Path, help="Parent for a temporary test workspace")
    parser.add_argument(
        "--install",
        action="store_true",
        help="Install dependencies in the disposable workspace before testing (CI)",
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--extra", action="store_true", help="Run only profiles 03 and 04")
    selection.add_argument(
        "--all", action="store_true", help="Run all five profiles using one copy"
    )
    args = parser.parse_args()
    if args.adapter:
        args.adapter = args.adapter.resolve()
        require((args.adapter / "__main__.py").is_file(), "Cannot find debugpy adapter")
    else:
        require(find_spec("debugpy") is not None, "Install debugpy or specify --adapter")
    with tempfile.TemporaryDirectory(prefix="abm-dap-", dir=args.scratch) as name:
        directory = Path(name).resolve()
        env = workspace(directory, install=args.install)
        runs = set()
        checks = (("02", lesson), ("01", studio), ("01", studio), ("05", studio))
        if args.extra or args.all:
            extra = (("04", experiment), ("03", debug_services))
            checks = extra if args.extra else checks + extra
        for profile, check in checks:
            launch = prepare(directory, profile, env)
            dap = Adapter(directory, env, args.adapter)
            try:
                marker = check(dap, launch)
                if marker:
                    runs.add(marker)
            finally:
                dap.close()
        require(not (directory / "home/unused").exists(), "Inherited storage used")
        if args.extra:
            return
        require(len(runs) == 3, "F5 did not start a fresh service group")
        print("PASS: consecutive F5 launches used distinct service groups")


if __name__ == "__main__":
    try:
        main()
    except CheckError as error:
        sys.exit(str(error))
    except (
        OSError,
        HTTPException,
        ValueError,
        KeyError,
        IndexError,
        StopIteration,
        subprocess.SubprocessError,
    ) as error:
        sys.exit(f"Debug check failed ({type(error).__name__})")
