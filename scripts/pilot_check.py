"""End-to-end rehearsal using disposable accounts. No real participants or external API."""

import json
import os
import sqlite3
import tempfile
import time
import urllib.request
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

if __package__:
    from .smoke import Lab, credentials, wait
else:
    from smoke import Lab, credentials, wait


def observer(admin):
    # A full reproducibility check can outlast the normal ten-second UI test deadline.
    req = urllib.request.Request(
        admin.url + "/api/research",
        data=json.dumps({"kind": "run", "protocol": 2, "seed": 8601}).encode(),
        headers={
            "Origin": admin.url,
            "Content-Type": "application/json",
            "X-CSRFToken": admin.get()["csrf"],
        },
    )
    with admin.http.open(req, timeout=600) as response:
        number = json.load(response)["run"]
    admin.post("research", kind="observe", run=number)
    assert admin.get("pilot")["canInvite"]


def removals_delivered(home):
    # The console commits before replying. A site deletes its durable withdrawal
    # only after it has verified that reply. Keep the processes alive until then.
    for role in ("console", "shop", "office"):
        url = (home / f"{role}.sqlite3").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(url, uri=True, timeout=1)) as db:
            if db.execute("SELECT 1 FROM sentinel_pilotremoval LIMIT 1").fetchone():
                return False
    return True


def exercise(lab):
    for role in ("console", "shop", "office"):
        lab.start(role)
    admin, shop, office = lab.clients.values()
    wait(lambda: shop.get()["policy"] and office.get()["policy"])
    admin.post("register", credentials())
    assert not admin.get("pilot")["canInvite"]
    observer(admin)
    print("Опыт 2 с зерном 8601 закреплён для наблюдения.", flush=True)
    issued = admin.post("pilot", kind="invite")
    code = issued["code"]
    assert code not in json.dumps(admin.get("pilot"))
    read = {}
    subjects = set()
    for role, client in [("shop", shop), ("office", office)]:
        version = client.get()["pilot"]["version"]
        account = credentials()
        join = {"kind": "join", "code": code, "version": version, "consent": True}
        client.post("pilot", {**join, **account, "consent": False}, status=403)
        client.post("pilot", {**join, **account})
        client.post("pilot", {**join, **credentials()}, status=409)
        login = client.post("login", account)
        assert not {"decision", "fallback", "group"} & login.keys()
        state = client.get()["user"]
        assert state["study"] and "group" not in state
        subjects.add(state["subject"])
        if role == "shop":
            client.post("resource", kind="history")
        else:
            client.post("resource", kind="open", ref="brief")
        state = client.get("pilot")
        assert state["active"] and not client.get("account")["recent"]
        assert {e["op"] for e in state["events"]} == {"login", "read"}
        assert all(set(e) == {"eid", "op", "at", "label", "source"} for e in state["events"])
        read[role] = next(e["eid"] for e in state["events"] if e["op"] == "read")
        client.post("pilot", kind="label", eid=read[role], label="regular", source="task")
    assert len(subjects) == 2
    assert admin.get("pilot")["invitations"][0]["status"] == "used"
    shop.post(
        "pilot", kind="label", eid=read["office"], label="unknown", source="ordinary", status=404
    )

    def complete():
        events = admin.get("events")["events"]
        return (
            events
            if len(events) == 4 and sum(e["label"] == "regular" for e in events) == 2
            else None
        )

    events = wait(complete)
    assert len({e["context"]["group"] for e in events}) == 1
    assert all(
        e["context"]["group"] in ("A", "B") and not e["context"]["simulated"] for e in events
    )
    print("Два отдельных аккаунта, один вариант и слепая разметка проверены.", flush=True)
    # A disconnected withdrawal must survive an actual site restart.
    lab.stop("console")
    assert shop.post("pilot", kind="withdraw", confirm=True)["pending"]
    assert not shop.get()["user"]
    lab.stop("shop")
    lab.start("shop")
    lab.start("console")

    def erased():
        pilot = admin.get("pilot")
        return (
            not pilot["invitations"]
            and not pilot["pending"]
            and not office.get()["user"]
            and removals_delivered(lab.home)
        )

    wait(erased, 60)
    assert not admin.get("events")["events"]
    assert not any(item["sessions"] for item in admin.get("control")["sites"])
    print("После отказа и перезапуска удаление подтверждено обоими сайтами.", flush=True)


def check_storage(home):
    for role in ("console", "shop", "office"):
        tables = [
            "pilotinvitation",
            "pilotenrollment",
            "pilotlabel",
            "pilotentry",
            "pilotremoval",
            "delivery",
            "intent",
            "event",
            "termination",
        ]
        if role != "console":
            tables.extend(["profile", "access", "purchase", "document", "trail"])
        db = sqlite3.connect((home / (role + ".sqlite3")).as_uri() + "?mode=ro", uri=True)
        try:
            for name in tables:
                assert db.execute("SELECT COUNT(*) FROM sentinel_" + name).fetchone()[0] == 0, (
                    role,
                    name,
                )
            if role != "console":
                assert db.execute("SELECT COUNT(*) FROM auth_user").fetchone()[0] == 0
        finally:
            db.close()


def main():
    env = {k: v for k, v in os.environ.items() if not k.startswith("ABM_")}
    env.update(
        ABM_PILOT_OPEN="1",
        ABM_PILOT_END=str(int(time.time()) + 3600),
        ABM_CONTACT="study@example.test",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
    )
    with patch.dict(os.environ, env, clear=True), tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        with Lab(home) as lab:
            exercise(lab)
        check_storage(home)
    print("Проверены три базы. Временный стенд удалён.")


if __name__ == "__main__":
    main()
