"""Disposable HTTPS participant. Only the private Compose test network can run this probe."""

import http.cookiejar
import json
import os
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.request
from uuid import uuid4

SITES = ("shop", "office")
DOMAINS = {role: role + ".ci.test" for role in ("console", *SITES)}
CONTACT = "study@ci.test"
PHASES = ("closed", "opening", "trial", "closing")
HIDDEN = {"decision", "fallback", "group", "score", "evaluation"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Client:
    def __init__(self, role, context):
        self.origin = "https://" + DOMAINS[role]
        self.http = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=context),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            NoRedirect(),
        )

    def get(self, route="state"):
        return self.request(route)

    def post(self, route, *, status=200, **fields):
        return self.request(route, body={"id": str(uuid4()), **fields}, status=status)

    def request(self, route, *, body=None, status=200):
        headers = {"Origin": self.origin}
        if body is not None:
            headers.update({"Content-Type": "application/json", "X-CSRFToken": self.get()["csrf"]})
        request = urllib.request.Request(
            self.origin + "/api/" + route,
            headers=headers,
            data=json.dumps(body).encode() if body is not None else None,
        )
        try:
            response = self.http.open(request, timeout=205 if route == "research" else 10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            if response.status in (502, 503, 504):
                raise OSError("Temporary service failure")
            assert response.status == status
            assert response.headers["Cache-Control"] == "no-store"
            return json.load(response)


def wait(read, seconds=35):
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        try:
            value = read()
            if value:
                return value
        except OSError:
            pass
        time.sleep(0.5)
    raise RuntimeError("The study did not reach the expected state")


def synced(clients, phase, end):
    """Observe the two rollout windows where only the console has been restarted."""
    for role, client in clients.items():
        state = client.get()
        assert state["remote"] and state["service"] == role and not state["user"]
        control = role == "console"
        current = phase == "trial" or (phase == "opening" and control)
        configured = current or (phase == "closing" and not control)
        config = state["pilot"]
        if (
            config["open"] is not current
            or config["end"] != (end if configured else 0)
            or config["contact"] != (CONTACT if configured else "")
            or config["otp"] is not True
        ):
            return False
    return True


def register(client, code):
    import pyotp

    login = {
        "username": "trial-" + secrets.token_hex(6),
        "password": secrets.token_urlsafe(24),
        "id": str(uuid4()),
    }
    join = {**login, "kind": "join", "code": code, "version": "1"}
    client.post("pilot", **join, consent=False, status=403)
    client.post("pilot", **join, consent=True, status=403)
    # Choose a fresh demonstration seed if two adjacent ticks happen to collide.
    for _ in range(3):
        seed = client.post("enroll", username=login["username"])["secret"]
        otp = pyotp.TOTP(seed)
        step = int(time.time()) // 30
        first = otp.at(step * 30)
        if first != otp.at((step + 1) * 30):
            break
    else:
        raise RuntimeError("Could not establish an unambiguous replay test")
    client.post("pilot", **join, consent=True, otp=first)
    assert not client.get()["user"]
    for proof in ({}, {"otp": first}):
        reply = client.post("login", **login, **proof)
        assert reply["challenge"] and not HIDDEN.intersection(reply)
        assert not client.get()["user"]
    return login, otp, step


def visit(client, role, login, otp):
    result = client.post("login", **login, otp=otp.now())
    assert "challenge" not in result and not HIDDEN.intersection(result)
    user = client.get()["user"]
    assert user["study"] and user["otp"] and "group" not in user
    if role == "shop":
        result = client.post("resource", kind="history")
    else:
        result = client.post("resource", kind="open", ref="brief")
    assert not HIDDEN.intersection(result) and not client.get("account")["recent"]
    entries = client.get("pilot")["events"]
    assert len(entries) == 2 and {e["op"] for e in entries} == {"login", "read"}
    for entry in entries:
        assert set(entry) == {"eid", "op", "at", "label", "source"}
        client.post(
            "pilot",
            kind="label",
            eid=entry["eid"],
            label="regular",
            source="ordinary" if entry["op"] == "login" else "task",
        )
    return user["subject"]


def check_results(owner, number, subjects, end):
    def ready():
        events = owner.get("events")["events"]
        return (
            events
            if len(events) == 4
            and all(
                e["label"] == "regular" and e["outcome"] not in ("waiting", "pending")
                for e in events
            )
            else None
        )

    events = wait(ready)
    assert len(set(subjects.values())) == 2
    assert {(e["site"], e["op"]) for e in events} == {
        (site, op) for site in SITES for op in ("login", "read")
    }
    group = events[0]["context"]["group"]
    assert group in ("A", "B")
    for event in events:
        assert event["subject"] == subjects[event["site"]]
        assert event["context"]["group"] == group and not event["context"]["simulated"]
        assert not event["fallback"]
        assert event["outcome"] == ("verified" if event["op"] == "login" else "ok")
        model = event["evaluation"]["comparison"]
        assert model["status"] == "ok" and model["run"] == number
    (cohort,) = owner.get("pilot-stats")["cohorts"]
    assert cohort["mode"] == "server" and cohort["end"] == end
    assert sum(arm["people"] for arm in cohort["enrolled"].values()) == 1
    assert cohort["enrolled"][group]["both"] == 1
    assert cohort["flow"]["login"][group]["ordinary"] == 2
    assert cohort["flow"]["read"][group]["task"] == 2


def trial(clients, job):
    import pyotp

    owner = clients["console"]
    owner.post(
        "login", username="synthetic", password=job["password"], otp=pyotp.TOTP(job["otp"]).now()
    )
    assert owner.get()["user"]["owner"] and not owner.get("pilot")["canInvite"]
    owner.post("pilot", kind="invite", status=409)
    run = owner.post("research", kind="run", protocol=2, seed=8601)["run"]
    owner.post("research", kind="observe", run=run)
    assert owner.get("pilot")["canInvite"]
    code = owner.post("pilot", kind="invite")["code"]
    assert len(code) == 32 and code not in json.dumps(owner.get("pilot"))
    accounts = {role: register(clients[role], code) for role in SITES}
    assert owner.get("pilot")["invitations"][0]["status"] == "used"
    # Both accounts wait for one clock boundary together. No synthetic future codes.
    next_tick = 30 * (1 + max(step for _, _, step in accounts.values()))
    time.sleep(min(31, max(0, next_tick - time.time() + 0.1)))
    subjects = {
        role: visit(clients[role], role, login, otp) for role, (login, otp, _) in accounts.items()
    }
    check_results(owner, run, subjects, job["end"])
    shop, office = clients["shop"], clients["office"]
    shop.post("pilot", kind="withdraw", confirm=True)
    assert not shop.get()["user"]

    def erased():
        record = owner.get("pilot")
        return not record["pending"] and not record["invitations"] and not office.get()["user"]

    wait(erased)
    assert not owner.get("events")["events"] and not owner.get("pilot-stats")["cohorts"]
    assert not any(peer["sessions"] for peer in owner.get("control")["sites"])


def exercise(job, context):
    phase, end = job["phase"], job["end"]
    assert phase in PHASES and type(end) is int
    assert set(job) == (
        {"phase", "end", "password", "otp"} if phase == "trial" else {"phase", "end"}
    )
    assert end == 0 if phase == "closed" else time.time() < end <= time.time() + 3600
    clients = {role: Client(role, context) for role in DOMAINS}
    wait(lambda: synced(clients, phase, end))
    if phase == "trial":
        trial(clients, job)
    else:
        for role in SITES:
            clients[role].post("enroll", username="synthetic", status=403)


def main():
    if not __debug__ or os.environ.get("ABM_CI_ISOLATED") != "1":
        raise SystemExit("Use the disposable Compose runner only")
    try:
        job = json.load(sys.stdin)
        exercise(job, ssl.create_default_context(cafile="/ci-root.crt"))
    except Exception:
        # Never pass response data, registration codes, seeds or exception bodies to CI.
        raise SystemExit("Private HTTPS study check failed") from None


if __name__ == "__main__":
    main()
