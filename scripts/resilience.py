"""Operational acceptance test with independent site processes and a real console outage."""

import argparse
import copy
import secrets
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import pyotp
from smoke import Client, Lab, credentials, wait


def run(engine=None):
    with tempfile.TemporaryDirectory() as home, Lab(home, engine) as lab:
        lab.start("console")
        lab.start("shop")
        lab.start("office")
        admin, shop, office = lab.clients.values()
        wait(lambda: shop.get()["policy"] and office.get()["policy"])
        admin.post("register", credentials())

        def site(which):
            return next(s for s in admin.get("control")["sites"] if s["site"] == which)

        def events():
            return admin.get("events")["events"]

        def last(which, op, outcome):
            return next(
                (
                    e
                    for e in events()
                    if e["site"] == which and e["op"] == op and e["outcome"] == outcome
                ),
                None,
            )

        d = credentials()
        shop.post("register", d)
        otp = pyotp.TOTP(office.post("enroll", d)["secret"])
        # Enroll against the preceding 30-second step to test single-use confirmation without sleeping.
        while time.time() % 30 > 22:
            time.sleep(0.2)
        office.post("register", {**d, "otp": otp.at(int(time.time()) - 30)})
        for c in (shop, office):
            c.post("scenario", {"name": "home"})
            c.post("login", d)
        wait(lambda: last("shop", "login", "ok") and last("office", "login", "ok"))
        assert shop.get()["user"]["subject"] != office.get()["user"]["subject"]
        for c in (shop, office):
            c.post("scenario", {"name": "roaming"})
        assert shop.post("resource", kind="history")["decision"] == "notice"
        office.post("resource", kind="open", ref="brief", status=403)
        alarm = wait(lambda: last("office", "read", "denied"))
        warning = wait(lambda: last("shop", "read", "ok"))
        assert alarm["evaluation"]["score"] == warning["evaluation"]["score"] == 100
        assert warning["actual"] == "notice" and alarm["actual"] == "deny"
        admin.post(
            "review",
            site="office",
            eid=alarm["eid"],
            base="new",
            review="confirmed",
            note="Synthetic handoff",
        )
        print("PASS: same risk, two responses, separate site identities", flush=True)
        restricted = credentials()
        admin.post("operator", restricted, kind="add", sites=["shop"])
        operator = Client(admin.url)
        operator.post("login", restricted)
        assert [x["site"] for x in operator.get("control")["sites"]] == ["shop"]
        assert {x["site"] for x in operator.get("events")["events"]} == {"shop"}
        operator.post("stop", site="office", sid=alarm["sid"], status=403)
        operator.post("policy", site="office", status=403)
        admin.post("operator", kind="toggle", username=restricted["username"], active=False)
        operator.get("events", status=401)
        print("PASS: scoped operator and revocation", flush=True)
        # A challenge on a fresh login never returns the protected resource until the proof succeeds.
        other = Client(office.url)
        other.post("scenario", {"name": "mobile"})
        tx = {**d, "id": str(uuid4())}
        assert other.post("login", tx)["challenge"]
        other.post("resource", kind="open", ref="brief", status=401)
        assert other.post("login", tx, otp=otp.now())["decision"] == "challenge"
        assert other.post("resource", kind="open", ref="brief")["document"]["body"]
        sid = other.get()["user"]["sid"]
        wait(lambda: any(row["sid"] == sid for row in site("office")["sessions"]))
        admin.post("stop", site="office", sid=sid)
        admin.post("stop", site="office", sid=sid)
        wait(lambda: not other.get()["user"])
        other.post("resource", kind="open", ref="brief", status=401)
        wait(lambda: any(row["sid"] == sid and row["confirmed"] for row in site("office")["stops"]))
        print(
            "PASS: protected resource before and after confirmation, acknowledged session termination",
            flush=True,
        )
        now = site("shop")
        changed = copy.deepcopy(now["policies"][0]["rules"])
        changed["mode"] = "active"
        changed["matrix"]["read"][3] = "deny"
        admin.post("policy", site="shop", base=1, rules=changed, reason="Trial")
        admin.post("policy", site="shop", base=1, rules=changed, reason="Conflict", status=409)
        wait(lambda: site("shop")["active"] == 2)
        shop.post("resource", kind="history", status=403)
        admin.post("policy", site="shop", base=2, restore=1, reason="Restore")
        wait(lambda: site("shop")["active"] == 3)
        assert shop.post("resource", kind="history")["decision"] == "notice"
        print("PASS: policy acceptance, optimistic conflict and restore", flush=True)
        for c in (shop, office):
            c.post("scenario", {"name": "home"})
        lab.stop("console")
        assert shop.post("resource", kind="history")["fallback"]
        assert office.post("resource", kind="open", ref="brief")["challenge"]
        replacement = secrets.token_urlsafe(24)
        assert shop.post("password", password=d["password"], new=replacement, status=403)[
            "fallback"
        ]
        assert office.post("password", password=d["password"], new=replacement, status=403)[
            "fallback"
        ]
        for c in (shop, office):
            c.post("logout")
            assert not c.get()["user"]
        assert shop.post("login", d)["fallback"]
        assert office.post("login", d)["challenge"]
        assert not office.get()["user"]
        lab.start("console")
        wait(lambda: len([e for e in events() if e["fallback"]]) == 8)
        wait(lambda: site("office")["queue"] == site("shop")["queue"] == 0)
        fallback = [e for e in events() if e["fallback"]]
        assert len({e["eid"] for e in fallback}) == 8
        assert all(e["evaluation"]["score"] is None for e in fallback)
        assert not office.get()["user"]
        assert shop.get()["user"]
        lab.stop("shop")
        lab.stop("office")
        assert len(events()) >= 8
        print(
            "PASS: actual console shutdown, 8 fallback receipts, no late grant; history survives site outage"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path)
    run(parser.parse_args().engine)
