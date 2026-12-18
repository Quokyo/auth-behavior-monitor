"""Exercise both the source checkout and an installed sidecar via their real HTTP interface."""

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from smoke import ROOT, Client, Lab, credentials, wait


def download(admin, number, kind, output):
    url = f"{admin.url}/api/export?run={number}&format={kind}"
    with admin.http.open(url, timeout=60) as response:
        assert response.getheader("Cache-Control") == "no-store"
        assert response.getheader("Content-Disposition") == (
            f'attachment; filename="abm-{number}-{kind}.json"'
        )
        content = response.read()
        assert hashlib.sha256(content).hexdigest() == response.getheader("X-Content-SHA256")
    output.write_bytes(content)
    return json.loads(content)


def verify_run(admin, protocol, directory):
    seed = {1: 224, 2: 8601}[protocol]
    reply = admin.post("research", kind="run", protocol=protocol, seed=seed)
    number = reply["run"]
    lab = admin.get("lab")
    row = next(r for r in lab["runs"] if r["id"] == number)
    assert not row["active"] and not lab["running"]
    assert row["result"]["protocol"] == protocol and row["result"]["recounted"]
    assert row["seed"] == seed and row["result"]["revision"] == lab["revision"]
    journal = directory / "journal.json"
    trees = directory / "trees.json"
    summary = download(admin, number, "summary", directory / "summary.json")
    assert download(admin, number, "log", journal)["result"] == summary
    download(admin, number, "model", trees)
    assert hashlib.sha256(trees.read_bytes()).hexdigest() == summary["model_sha256"]
    subprocess.run(
        [sys.executable, "-S", ROOT / "scripts/recount.py", journal, "--model", trees],
        check=True,
        timeout=90,
    )
    print(
        f"PASS: protocol {protocol}, seed {seed}, exported data, model and independent recount",
        flush=True,
    )
    return number


def run(engine=None, protocol=1):
    with tempfile.TemporaryDirectory() as home, Lab(home, engine) as lab:
        lab.start("all")
        admin, shop, office = lab.clients.values()
        wait(lambda: shop.get()["policy"] and office.get()["policy"])
        admin.get("lab", status=401)
        admin.post("register", credentials())
        limited = credentials()
        admin.post("operator", limited, kind="add", sites=["shop"])
        operator = Client(admin.url)
        operator.post("login", limited)
        operator.get("lab", status=403)
        operator.post("research", kind="run", seed=1, protocol=1, status=403)
        number = verify_run(admin, protocol, Path(home))
        operator.get(f"export?run={number}&format=model", status=403)
        admin.post("research", kind="observe", run=number)
        assert admin.get("lab")["runs"][0]["active"]
        for site in (shop, office):
            account = credentials()
            site.post("register", account)
            site.post("scenario", {"name": "home"})
            assert site.post("login", account)["decision"] == "allow"
            site.post("scenario", {"name": "roaming"})
        assert shop.post("resource", kind="history")["decision"] == "notice"
        office.post("resource", kind="open", ref="brief", status=403)

        def completed():
            found = admin.get("events")["events"]
            return found if len(found) == 4 and all(e["actual"] for e in found) else None

        found = wait(completed)
        assert {e["site"] for e in found} == {"shop", "office"}
        for event in found:
            score = event["evaluation"]
            assert not event["fallback"] and score["engine"] == "rules"
            assert score["score"] == (8 if event["op"] == "login" else 100)
            shadow = score["comparison"]
            assert shadow["status"] == "ok" and shadow["run"] == number
            assert shadow["alert"] == (shadow["raw"] >= shadow["threshold"])
            assert 0 <= shadow["score"] <= 100
        assert {e["site"]: e["actual"] for e in found if e["op"] == "read"} == {
            "shop": "notice",
            "office": "deny",
        }
        operator.post("research", kind="disable", run=number, status=403)
        admin.post("research", kind="disable", run=number)
        admin.post("research", kind="disable", run=number, status=409)
        assert shop.post("resource", kind="history")["decision"] == "notice"
        assert "comparison" not in admin.get("events")["events"][0]["evaluation"]
        print("PASS: model compared alongside rules, site-specific actions unchanged, observer off")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--engine", type=Path)
    cli.add_argument("--protocol", type=int, choices=(1, 2), default=1)
    args = cli.parse_args()
    run(args.engine, args.protocol)
