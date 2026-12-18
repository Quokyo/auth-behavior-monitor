"""Verify VS Code profiles 01, 02 and 05 over DAP, without opening VS Code or a browser.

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
from http.client import HTTPConnection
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


def workspace(directory):
    # Explicit project inputs only. Never copy a .local tree, database, or user settings.
    files = [
        ".vscode/launch.json",
        ".vscode/tasks.json",
        "scripts/studio.mjs",
        "scripts/studio.py",
        "scripts/lesson.py",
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
    # Copy instead of linking so a preLaunchTask can never reinstall into the original.
    for name in (".venv", "node_modules"):
        if not (ROOT / name / ".abm-deps").is_file():
            # A fresh CI checkout uses the same first-launch setup as VS Code.
            continue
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
    module = {"01": "scripts.studio", "02": "scripts.lesson", "05": "scripts.studio"}[profile]
    subdir = ".local/rehearsal" if profile == "05" else ".local/studio/data"
    require(
        launch["type"] == "debugpy"
        and launch["request"] == "launch"
        and launch["module"] == module
        and launch["console"] == "internalConsole"
        and launch["cwd"] == str(directory)
        and Path(launch["python"]).is_relative_to(directory / ".venv")
        and Path(launch["env"]["ABM_HOME"]) == directory / subdir
        and launch.get("args", []) == (["--pilot-demo"] if profile == "05" else []),
        "Unexpected launch configuration",
    )
    (task,) = [
        item for item in config("tasks.json", "tasks") if item["label"] == launch["preLaunchTask"]
    ]
    require(
        task["type"] == "process"
        and task["command"] == "node"
        and task["args"] == ["scripts/studio.mjs", "prepare"]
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
        result.returncode == 0 and (directory / "dist/index.html").is_file(), "preLaunchTask failed"
    )
    return launch


class Adapter:
    """One local stdio connection. Never print protocol packets or debuggee output."""

    def __init__(self, directory, env, adapter):
        self.directory = directory
        self.seq = 0
        self.inbox = queue.Queue()
        self.pending = []
        self.ready_pattern = None
        self.tail = ""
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
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        stream = self.process.stdout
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
                if name == "output" and self.ready_pattern:
                    self.tail = (self.tail + message["body"].get("output", ""))[-512:]
                    if match := self.ready_pattern.search(self.tail):
                        self.inbox.put({"event": "serverReady", "body": {"url": match.group(1)}})
                        self.ready_pattern = None
                        self.tail = ""
                elif message["type"] == "response" or name in {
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

    def send(self, command, **arguments):
        self.seq += 1
        data = json.dumps(
            {"seq": self.seq, "type": "request", "command": command, "arguments": arguments}
        ).encode()
        self.process.stdin.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
        self.process.stdin.flush()
        return self.seq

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
            if value == "serverReady" and packet.get("event") in {"exited", "terminated"}:
                raise CheckError("Studio exited before serverReadyAction")
            require(packet.get("success", True), f"DAP request {packet.get('command')} failed")
            self.pending.append(packet)

    def call(self, command, **arguments):
        return self.wait("request_seq", self.send(command, **arguments))

    def launch(self, configuration, source=None, line=None):
        self.call(
            "initialize",
            clientID="abm-check",
            adapterID="debugpy",
            pathFormat="path",
            linesStartAt1=True,
            columnsStartAt1=True,
            supportsVariableType=True,
        )
        if "serverReadyAction" in configuration:
            self.ready_pattern = re.compile(configuration["serverReadyAction"]["pattern"])
        request = self.send("launch", **configuration)
        self.wait("event", "initialized")
        if source:
            result = self.call(
                "setBreakpoints", source={"path": str(source)}, breakpoints=[{"line": line}]
            )
            (bp,) = result["breakpoints"]
            require(bp["verified"] and bp["line"] == line, "Lesson breakpoint was not verified")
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

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=5)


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
    dap.launch(configuration, source, line)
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
    require(dap.wait("event", "exited")["exitCode"] == 0, "Lesson failed")
    require(scores == [8, 5, 100], "Unexpected risk scores")
    dap.disconnect()
    print(
        f"PASS 02: scripts/lesson.py:{line}, stepIn rules.evaluate, risk.score {scores}", flush=True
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
    end = time.monotonic() + 25
    while not ports_free(base) and time.monotonic() < end:
        time.sleep(0.2)
    require(ports_free(base), "Ports were not released after disconnect")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", type=Path, help="Path to debugpy/adapter from Python Debugger")
    parser.add_argument("--scratch", type=Path, help="Parent for a temporary test workspace")
    args = parser.parse_args()
    if args.adapter:
        args.adapter = args.adapter.resolve()
        require((args.adapter / "__main__.py").is_file(), "Cannot find debugpy adapter")
    else:
        require(find_spec("debugpy") is not None, "Install debugpy or specify --adapter")
    with tempfile.TemporaryDirectory(prefix="abm-dap-", dir=args.scratch) as name:
        directory = Path(name).resolve()
        env = workspace(directory)
        runs = set()
        for profile, check in (("02", lesson), ("01", studio), ("01", studio), ("05", studio)):
            launch = prepare(directory, profile, env)
            dap = Adapter(directory, env, args.adapter)
            try:
                marker = check(dap, launch)
                if marker:
                    runs.add(marker)
            finally:
                dap.close()
        require(len(runs) == 3, "F5 did not start a fresh service group")
        print("PASS: consecutive F5 launches used distinct service groups")


if __name__ == "__main__":
    try:
        main()
    except CheckError as error:
        sys.exit(str(error))
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        StopIteration,
        subprocess.SubprocessError,
    ) as error:
        sys.exit(f"Debug check failed ({type(error).__name__})")
