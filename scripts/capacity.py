"""A bounded capacity rehearsal against three fresh local application processes."""

import argparse
import contextlib
import json
import math
import os
import platform
import secrets
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from uuid import uuid4

if __package__:
    from .smoke import ROLES, ROOT, Client, credentials, ports, wait
else:
    from smoke import ROLES, ROOT, Client, credentials, ports, wait

SITES = ("shop", "office")
WIDTHS = (1, 2, 4, 8)
PER_WIDTH = 24
PHASES = {"rules": "Правила", "training": "Расчёт протокола 2", "observe": "Наблюдение"}
INTERVAL = 0.125
MIB = 1024**2


def environment():
    # A configured production environment must never be inherited by this rehearsal.
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("ABM_", "PG"))
        and not k.upper().endswith("_PROXY")
        and k != "GITHUB_ACTIONS"
    }
    env.update(
        ABM_PUBLIC="0",
        ABM_INSTANCE=secrets.token_hex(16),
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        VECLIB_MAXIMUM_THREADS="1",
        MKL_NUM_THREADS="1",
    )
    return env


class NoRedirect(urllib.request.HTTPRedirectHandler):
    handler_order = 100

    def redirect_request(self, *args):
        raise urllib.error.URLError("Перенаправления в измерении отключены")


def local_client(port):
    client = Client(f"http://127.0.0.1:{port}")
    client.http.add_handler(NoRedirect())
    return client


def stop(child):
    child.stdin.close()
    try:
        child.wait(timeout=12)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


@contextlib.contextmanager
def sandbox():
    env, base = environment(), ports()
    services, pids = {}, {}
    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
        home = Path(tmp).resolve()
        for i, role in enumerate(ROLES):
            child = subprocess.Popen(
                [
                    sys.executable,
                    str(ROOT / "run.py"),
                    "--role",
                    role,
                    "--home",
                    str(home),
                    "--port",
                    str(base),
                    "--stdio",
                ],
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            stack.callback(stop, child)
            services[role] = client = local_client(base + i)
            pids[role] = child.pid

            def ready(process=child, session=client, expected=role):
                if process.poll() is not None:
                    raise RuntimeError("Не удалось запустить локальную службу")
                health = session.request("/health")
                if health != {"ok": True, "service": expected, "run": env["ABM_INSTANCE"]}:
                    raise RuntimeError("Ответила чужая служба")
                return True

            wait(ready, 60)
        wait(lambda: all(services[site].get()["policy"] for site in SITES))
        yield home, services["console"], base, pids


def windows_rss(pid):
    """Working set in bytes, via the native Windows API. No command output to localize."""
    import ctypes as c
    from ctypes import wintypes

    class Counters(c.Structure):
        _fields_ = [
            ("size", wintypes.DWORD),
            ("faults", wintypes.DWORD),
            ("peak", c.c_size_t),
            ("working", c.c_size_t),
            ("rest", c.c_size_t * 6),
        ]

    kernel, psapi = (
        c.WinDLL("kernel32", use_last_error=True),
        c.WinDLL("psapi", use_last_error=True),
    )
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, c.POINTER(Counters), wintypes.DWORD]
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        data = Counters(size=c.sizeof(Counters))
        if not psapi.GetProcessMemoryInfo(handle, c.byref(data), data.size):
            raise c.WinError(c.get_last_error())
        return data.working
    finally:
        kernel.CloseHandle(handle)


def resident(pids):
    if sys.platform == "win32":
        return {key: windows_rss(pid) for key, pid in pids.items()}
    if sys.platform == "linux":
        page = os.sysconf("SC_PAGE_SIZE")
        return {
            key: int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * page
            for key, pid in pids.items()
        }
    # Restrict ps to our children and the two numeric fields needed for matching.
    rows = subprocess.check_output(
        ["/bin/ps", "-o", "pid=,rss=", "-p", ",".join(map(str, pids.values()))],
        text=True,
        timeout=3,
    )
    sizes = {int(pid): int(kib) * 1024 for pid, kib in (line.split() for line in rows.splitlines())}
    return {key: sizes[pid] for key, pid in pids.items()}


def sample(pids):
    result = resident(pids)
    # The two site processes share a node. Their peaks need not coincide.
    return {**result, "sites": result["shop"] + result["office"]}


@contextlib.contextmanager
def monitor(pids):
    stats = {"samples": 1, "peak_bytes": sample(pids)}
    stopped = threading.Event()

    def track():
        while not stopped.wait(INTERVAL):
            for name, value in sample(pids).items():
                stats["peak_bytes"][name] = max(stats["peak_bytes"][name], value)
            stats["samples"] += 1

    with ThreadPoolExecutor(max_workers=1) as sampler:
        task = sampler.submit(track)
        try:
            yield stats
        finally:
            stopped.set()
            task.result()


def database_sizes(home):
    return {role: (home / (role + ".sqlite3")).stat().st_size for role in ROLES}


def query(home, sql):
    uri = (home / "console.sqlite3").as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        return db.execute(sql).fetchone()


def accounts(base, offset):
    users = []
    for i in range(max(WIDTHS)):
        site = SITES[i % len(SITES)]
        client = local_client(base + ROLES.index(site))
        account = {"username": f"capacity{offset + i:02d}", "password": secrets.token_urlsafe(24)}
        client.post("register", account)
        client.post("scenario", {"name": "home"})
        reply = client.post("login", account)
        if reply.get("fallback") is not False or reply.get("decision") != "allow":
            raise RuntimeError("Не удалось подготовить обычный сеанс")
        users.append((site, client, reply["csrf"]))
    return users


def batches():
    """24 reads per width. Each width visits each one of the eight accounts three times."""
    for wave in range(PER_WIDTH):
        for width in WIDTHS:
            if wave % width == 0:
                yield width, tuple((wave + i) % max(WIDTHS) for i in range(width))


@dataclass(frozen=True)
class Read:
    site: str
    width: int
    elapsed_ms: float
    status: str
    finished: float


def classify(site, status, reply):
    if not isinstance(reply, dict):
        return "error"
    if status == 403 and reply.get("fallback") is True:
        return "reserve_denied"
    key, expected = ("orders", list) if site == "shop" else ("document", dict)
    if (
        status != 200
        or reply.get("decision") not in ("allow", "notice")
        or type(reply.get("fallback")) is not bool
        or not isinstance(reply.get(key), expected)
    ):
        return "error"
    return "reserve" if reply["fallback"] else "online"


def read(user, width, gate):
    site, client, csrf = user
    action = {"kind": "history"} if site == "shop" else {"kind": "open", "ref": "brief"}
    request = urllib.request.Request(
        client.url + "/api/resource",
        data=json.dumps({"id": str(uuid4()), **action}).encode(),
        headers={"Origin": client.url, "X-CSRFToken": csrf, "Content-Type": "application/json"},
    )
    gate.wait(timeout=5)
    begin = time.perf_counter()
    try:
        try:
            response = client.http.open(request, timeout=12)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            status = classify(site, response.status, json.load(response))
    except OSError, ValueError, HTTPException:
        status = "error"
    end = time.perf_counter()
    return Read(site, width, (end - begin) * 1000, status, end)


def series(users):
    results = []
    with ThreadPoolExecutor(max_workers=max(WIDTHS)) as pool:
        for width, ids in batches():
            gate = threading.Barrier(width)
            jobs = [pool.submit(read, users[i], width, gate) for i in ids]
            results.extend(job.result() for job in jobs)
            time.sleep(0.02)
    return results


def describe(rows):
    times = sorted(row.elapsed_ms for row in rows)
    return {
        "requests": len(times),
        "decisions": sum(row.status == "online" for row in rows),
        "reserve": sum(row.status in ("reserve", "reserve_denied") for row in rows),
        "reserve_denied": sum(row.status == "reserve_denied" for row in rows),
        "errors": sum(row.status == "error" for row in rows),
        "median_ms": round(statistics.median(times), 2) if times else None,
        "p95_ms": round(times[math.ceil(0.95 * len(times)) - 1], 2) if times else None,
    }


def phase(rows, memory):
    return {
        **memory,
        "total": describe(rows),
        "widths": {
            str(width): describe([row for row in rows if row.width == width]) for width in WIDTHS
        },
        "sites": {site: describe([row for row in rows if row.site == site]) for site in SITES},
    }


def train(admin):
    started = time.perf_counter()
    reply = admin.post("research", kind="run", protocol=2, seed=8601)
    return reply["run"], started, time.perf_counter()


def with_training(home, admin, users, pids):
    def active():
        row = query(home, "SELECT data FROM sentinel_setting WHERE name = 'lab:lease'")
        return row and json.loads(row[0]).get("until", 0) > time.time()

    with monitor(pids) as memory, ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(train, admin)
        wait(lambda: job.done() or active(), 30)
        if job.done():
            job.result()
            raise RuntimeError("Расчёт завершился до первого пакета")
        rows = series(users)
        lease_held = active()
        run, start, end = job.result()
    overlap = sum(start <= row.finished <= end for row in rows)
    return (
        run,
        rows,
        memory,
        {
            "seconds": round(end - start, 3),
            "finished_during_request": overlap,
            "all_during_lease": bool(lease_held and overlap == len(rows)),
        },
    )


def ledger(home):
    summary = query(
        home,
        """
        SELECT COUNT(*), SUM(outcome IN ('ok','verified')), SUM(fallback),
               SUM(COALESCE(json_extract(evaluation, '$.comparison.status')='ok', 0)),
               SUM(json_extract(observation, '$.simulated')=1), COUNT(DISTINCT subject)
        FROM sentinel_event WHERE op='read'
        """,
    )
    return dict(
        zip(
            ("reads", "success", "reserve", "compared", "synthetic", "accounts"),
            summary,
            strict=True,
        )
    )


def exercise():
    with sandbox() as (home, admin, base, pids):
        sizes = {"empty": database_sizes(home)}
        admin.post("register", credentials())
        # New accounts for each phase give all three series the same history depth.
        users = {name: accounts(base, i * max(WIDTHS)) for i, name in enumerate(PHASES)}
        sizes["ready"] = database_sizes(home)
        idle = sample(pids)
        report = {}
        for name in PHASES:
            if name == "training":
                run, rows, memory, experiment = with_training(home, admin, users[name], pids)
            else:
                if name == "observe":
                    admin.post("research", kind="observe", run=run)
                with monitor(pids) as memory:
                    rows = series(users[name])
            report[name] = phase(rows, memory)
            sizes[name] = database_sizes(home)
        # Reconcile the aggregate against the server's own receipt log, allowing deferred delivery.
        until = time.monotonic() + 6
        expected = len(PHASES) * PER_WIDTH * len(WIDTHS)
        while True:
            audit = ledger(home)
            if audit["success"] == expected or time.monotonic() >= until:
                break
            time.sleep(0.2)
        sizes["final"] = database_sizes(home)
        journal, model, result = query(
            home,
            """SELECT length(journal), length(CAST(artifact AS BLOB)), length(CAST(result AS BLOB))
               FROM sentinel_research WHERE seed=8601 AND active=1""",
        )
        experiment.update(journal_bytes=journal, model_bytes=model, result_bytes=result)
        return {
            "platform": platform.system(),
            "architecture": platform.machine(),
            "python": platform.python_version(),
            "sample_ms": INTERVAL * 1000,
            "accounts": len(PHASES) * max(WIDTHS),
            "idle_bytes": idle,
            "database_bytes": sizes,
            "phases": report,
            "protocol_2": experiment,
            "ledger": audit,
        }


def verified(report):
    expected = PER_WIDTH * len(WIDTHS)
    return (
        report["protocol_2"]["all_during_lease"]
        and report["phases"].keys() == PHASES.keys()
        and all(row["total"]["decisions"] == expected for row in report["phases"].values())
        and report["ledger"]
        == {
            "reads": expected * len(PHASES),
            "success": expected * len(PHASES),
            "reserve": 0,
            "compared": expected,
            "synthetic": expected * len(PHASES),
            "accounts": len(PHASES) * max(WIDTHS),
        }
    )


def render(report):
    print("Три временных процесса на одном компьютере. Задержка указана в мс.")
    print("Пакет  Запросы  Решения  Резерв  Ошибки  Медиана    p95")
    for name, title in PHASES.items():
        data = report["phases"][name]
        print(title)
        for width, row in data["widths"].items():
            print(
                f"{width:>5}  {row['requests']:>7}  {row['decisions']:>7}  {row['reserve']:>6}  "
                f"{row['errors']:>6}  {row['median_ms']:>7.2f} {row['p95_ms']:>7.2f}"
            )
    print("Память в МиБ. Сначала покой, затем наблюдаемые максимумы по этапам.")
    for name, values in [
        ("Покой", report["idle_bytes"]),
        *((title, report["phases"][key]["peak_bytes"]) for key, title in PHASES.items()),
    ]:
        print(name, " ".join(f"{key}={value / MIB:.1f}" for key, value in values.items()))
    sizes = report["database_bytes"]
    for role in ROLES:
        before, after = sizes["ready"][role], sizes["final"][role]
        print(
            f"SQLite {role} после подготовки {before / MIB:.2f} МиБ, прирост {(after - before) / MIB:.2f} МиБ"
        )
    exp = report["protocol_2"]
    print(
        f"Расчёт занял {exp['seconds']} с. До ответа завершено {exp['finished_during_request']} чтений."
    )
    print(
        f"В журнале центра {report['ledger']['reads']} чтений, с моделью {report['ledger']['compared']}."
    )
    if not exp["all_during_lease"]:
        print("Расчёт не покрывал всю серию. Сравнение этой фазы ограничено.")
    print("Сверка пройдена." if verified(report) else "Есть расхождения. Проверьте отчёт --json.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Измерить один изолированный локальный стенд.")
    parser.add_argument("--json", action="store_true", help="Вывести агрегаты в JSON")
    args = parser.parse_args(argv)
    try:
        report = exercise()
    except Exception as error:
        # Never echo HTTP bodies, session data, child output or local paths into reports.
        raise SystemExit(
            f"Замер прерван ({type(error).__name__}). Проверьте запуск локальных служб."
        ) from None
    if args.json:
        print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))
    else:
        render(report)
    return 0 if verified(report) else 1


if __name__ == "__main__":
    sys.exit(main())
