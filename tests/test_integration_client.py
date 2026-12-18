import json
import secrets
import ssl
import time
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest

from integrations.python import abm_client as api
from integrations.python import example
from sentinel import rules, wire


def uid():
    return str(uuid4())


class Transport:
    """Sign using the actual server's wire protocol, independently of the client."""

    def __init__(self):
        self.key = secrets.token_hex(32)
        self.calls = []
        self.status = 200
        self.tamper = None
        self.reply = {"rules": rules.defaults("shop"), "version": 1, "stop": []}

    def connect(self, host, port, *, timeout, context):
        assert host == "api.example.test" and port == 443
        assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
        assert timeout > 0
        return self

    def request(self, method, path, body, headers):
        assert method == "POST"
        self.kind = path.split("/v1/")[1]
        self.site = headers["X-ABM-Site"]
        self.stamp = headers["X-ABM-Time"]
        self.sig = headers["X-ABM-Signature"]
        assert self.sig == wire.sign(self.key, self.site, self.kind, self.stamp, body)
        assert set(headers) == {"Content-Type", "X-ABM-Time", "X-ABM-Site", "X-ABM-Signature"}
        self.calls.append((self.kind, wire.decode(body)))

    def getresponse(self):
        raw = self.reply if isinstance(self.reply, bytes) else wire.encode(self.reply)
        request_sig = "0" * 64 if self.tamper == "binding" else self.sig
        sig = wire.sign(self.key, self.site, self.kind, self.stamp, raw, request_sig)
        headers = {"Content-Type": "application/json", "X-ABM-Signature": sig}
        if self.tamper == "signature":
            del headers["X-ABM-Signature"]
        if self.tamper == "body":
            raw += b" "
        return nullcontext(
            SimpleNamespace(status=self.status, read=lambda n: raw[:n], getheader=headers.get)
        )

    def close(self):
        pass


@pytest.fixture
def pair(monkeypatch):
    transport = Transport()
    monkeypatch.setattr(api, "HTTPSConnection", transport.connect)
    monkeypatch.setenv("ABM_SITE", "shop")
    monkeypatch.setenv("ABM_CONSOLE_URL", "https://api.example.test")
    monkeypatch.setenv("ABM_SHOP_KEY", transport.key)
    monkeypatch.setenv("ABM_FINGERPRINT_KEY", secrets.token_hex(32))
    return example.connect(), transport


def make(client, **values):
    return client.event(
        **{
            "subject": uid(),
            "sid": uid(),
            "op": "read",
            "remote_addr": "192.0.2.7",
            "valid": True,
            **values,
        }
    )


def assessment(event, action="allow"):
    return {"eid": event.eid, "action": action, "score": 17, "version": 1}


def test_server_contract_and_minimal_observation(pair):
    client, link = pair
    assert client.sync() == ()
    ev = make(client)
    link.reply = assessment(ev)
    decision = client.assess(ev)
    assert decision.action == "allow" and not decision.fallback
    sent = link.calls[-1][1]["event"]
    wire.parse_event(sent)
    assert sent["group"] == "" and sent["simulated"] is False
    assert "192.0.2.7" not in json.dumps(sent) and "192.0.2.0" not in json.dumps(sent)
    assert link.key not in repr(client) + repr(ev) + repr(decision) + json.dumps(link.calls)
    link.reply = {"received": True}
    client.report(decision, "ok")
    assert link.calls[-1][1]["event"] == sent
    client.label(ev.subject, ev.eid, "regular")
    client.forget(ev.subject)
    assert [kind for kind, _ in link.calls] == ["sync", "assess", "report", "label", "forget"]


def test_separate_sites_and_ip_prefixes(pair):
    client, link = pair
    privacy = secrets.token_hex(32)
    a = api.Client("https://api.example.test", "shop", link.key, privacy)
    b = api.Client("https://api.example.test", "office", link.key, privacy)
    event = make(a)
    assert event.ip != make(b).ip
    assert event.ip != make(client).ip
    assert event.network == make(a, remote_addr="192.0.2.25").network
    assert event.network != make(a, remote_addr="192.0.3.25").network
    assert make(a, remote_addr="2001:db8::1").network == make(a, remote_addr="2001:db8::2").network
    with pytest.raises(ValueError):
        b.assess(event)
    assert link.calls == []


@pytest.mark.parametrize(
    "origin",
    [
        "http://api.example.test",
        "https://name@api.example.test",
        "https://api.example.test/",
        "https://api.example.test?q=x",
        "https://api.example.test#x",
        "https://api.example.test:0",
        "https://api.example.test\\other",
        " https://api.example.test",
    ],
)
def test_https_origin_only(origin):
    with pytest.raises(ValueError):
        api.Client(origin, "shop", secrets.token_hex(32), secrets.token_hex(32))


def test_rejects_leaks_before_io(pair):
    client, link = pair
    for extra in (
        {"password": "discard"},
        {"user_agent": "discard"},
        {"subject": "account-number"},
        {"remote_addr": "192.0.2.7, 192.0.2.8"},
        {"browser": "Chrome 150"},
        {"failures": True},
        {"valid": 1},
        {"group": "B"},
        {"simulated": True},
        {"region": "exact location"},
        {"op": "other"},
    ):
        with pytest.raises((ValueError, TypeError)):
            make(client, **extra)
    with pytest.raises(ValueError):
        client.sync(sessions=[{"sid": uid(), "username": "not-needed"}])
    with pytest.raises(ValueError):
        client.sync(closed=[uid()] * 101)
    with pytest.raises(ValueError):
        client.sync(queue=True)
    with pytest.raises(ValueError):
        client.label(uid(), uid(), "free text")
    assert not link.calls


@pytest.mark.parametrize("change", ["body", "binding", "signature"])
def test_untrusted_or_unbound_response(pair, change):
    client, link = pair
    link.tamper = change
    with pytest.raises(api.ProtocolError):
        client.sync()
    assert client.version == 0


@pytest.mark.parametrize(
    "payload",
    [
        b'{"received":true,"received":true}',
        b'{"received":1}',
        b"x" * 65537,
        b"[]",
        b"\\xff",
    ],
)
def test_invalid_receipt_including_signed_malformed_json(pair, payload):
    client, link = pair
    link.reply = payload
    with pytest.raises(api.ProtocolError):
        client.forget(uid())


def test_unavailable_reserve_and_expiry(pair, monkeypatch):
    client, link = pair
    assert client.reserve(make(client)).action == "deny"
    assert client.reserve(make(client, op="logout")).action == "allow"
    client.sync()
    link.status = 503
    ev = make(client)
    with pytest.raises(api.Unavailable):
        client.assess(ev)
    for op in rules.OPS[:-1]:
        event = make(client, op=op)
        reserve = client.reserve(event)
        assert reserve.action == rules.defaults("shop")["matrix"][op][-1]
        assert reserve.fallback and reserve.score is None
    assert client.reserve(make(client, valid=False)).action == "deny"
    future = time.monotonic() + 901
    monkeypatch.setattr(api.time, "monotonic", lambda: future)
    assert client.reserve(ev).action == "deny"


def test_revoke_only_after_local_success_and_reject_policy_rollback(pair):
    client, link = pair
    sid = uid()
    link.reply.update(version=2, stop=[sid])
    revoked = []
    closed = example.refresh(client, revoke=revoked.append)
    assert closed == (sid,) and revoked == [sid]
    link.reply["stop"] = []
    example.refresh(client, revoke=revoked.append, closed=closed)
    assert link.calls[-1][1]["closed"] == [sid]
    link.reply.update(version=1)
    with pytest.raises(api.ProtocolError):
        client.sync()
    link.reply.update(version=2, rules=rules.defaults("office"))
    with pytest.raises(api.ProtocolError):
        client.sync()
    assert client.version == 2


def test_decision_checks_are_stricter_than_signed_json(pair):
    client, link = pair
    client.sync()
    event = make(client)
    for change in ({"version": True}, {"eid": uid()}, {"score": False}, {"action": "accept"}):
        link.reply = {**assessment(event), **change}
        with pytest.raises(api.ProtocolError):
            client.assess(event)
    link.reply = assessment(event)
    for invalid in [replace(event, valid=False), replace(event, op="logout", valid=False)]:
        link.reply = assessment(event, "notice")
        with pytest.raises(api.ProtocolError):
            client.assess(invalid)
    link.reply = assessment(event, "deny")
    decision = client.assess(event)
    with pytest.raises(ValueError):
        client.report(decision, "ok")
    link.status = 403
    with pytest.raises(api.ProtocolError):
        example.check_login(
            client, subject=uid(), sid=uid(), identity_ok=True, remote_addr="192.0.2.7", failures=0
        )
