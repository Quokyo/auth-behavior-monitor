"""No live address source or external service. All tables are generated in disposable directories."""

import hashlib
import ipaddress
import json
import os
import random
import secrets
import socket
import subprocess
import sys
import time
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import pyotp
import pytest
from django.test import Client
from django.utils import timezone

from scripts import deploy
from sentinel import bridge, collector, identity, regions, rules, wire
from sentinel.models import (
    Access,
    Delivery,
    Event,
    PilotEnrollment,
    PilotInvitation,
    Profile,
    Research,
)
from sentinel.pilot import registry


def synthetic(version):
    """Generate arithmetic fixtures in memory, never send a packet to these numbers."""
    family, bits = (ipaddress.IPv4Network, 16) if version == 4 else (ipaddress.IPv6Network, 32)
    generator = random.Random(8601 + version)
    for _ in range(1000):
        network = family((generator.getrandbits(family.max_prefixlen), bits), strict=False)
        addr = network.network_address
        if addr.is_global and not addr.is_reserved and not addr.is_multicast:
            return network
    raise AssertionError("Synthetic prefix unavailable")


def write(path, raw):
    path.write_bytes(raw)
    return path, hashlib.sha256(raw).hexdigest()


def table(tmp_path, *rows):
    data = "\r\n".join(["cidr,region", *rows, ""]).encode("ascii")
    return regions.load("shop", *write(tmp_path / "source.csv", data))


@pytest.mark.parametrize("version", [4, 6])
@pytest.mark.parametrize("gap", ["", "-"])
def test_longest_prefix_explicit_gaps_and_no_network_calls(tmp_path, monkeypatch, version, gap):
    def offline(*args, **kwargs):
        pytest.fail("unexpected network operation")

    monkeypatch.setattr(socket, "getaddrinfo", offline)
    monkeypatch.setattr(socket, "create_connection", offline)
    root = synthetic(version)
    _, narrow = root.subnets()
    leaves = narrow.subnets(new_prefix=regions.MAX_BITS[version])
    left, excluded = next(leaves), next(leaves)
    rows = (f"{narrow},RU-SPE", f"{root},RU-MOW", f"{excluded},{gap}", "192.0.2.0/24,FR")
    for order in (rows, reversed(rows)):
        source = table(tmp_path, *order)
        assert source.count == 4
        assert source.lookup(root[3]) == "RU-MOW"
        assert source.lookup(left[4]) == "RU-SPE"
        assert source.lookup(excluded[-2]) is None
        assert source.lookup(root.broadcast_address + 1) is None
        if version == 4:
            assert source.lookup(ipaddress.ip_address(f"::ffff:{left[4]}")) == "RU-SPE"
        else:
            assert source.lookup(ipaddress.ip_address(f"{left[4]}%test")) is None


def test_private_special_and_unknown_addresses_cannot_match(tmp_path):
    addresses = [
        "0.0.0.0",
        "10.0.0.1",
        "127.0.0.1",
        "100.64.0.1",
        "169.254.1.1",
        "192.0.2.1",
        "224.0.0.1",
        "255.255.255.255",
        "::",
        "::1",
        "2001:db8::1",
        "fc00::1",
        "fe80::1",
        "ff02::1",
        "::ffff:192.0.2.1",
    ]
    source = table(tmp_path, "0.0.0.0/1,FR", "128.0.0.0/1,FR", "::/1,FR", "8000::/1,FR")
    for value in addresses:
        assert source.lookup(ipaddress.ip_address(value)) is None
    assert source.lookup(None) is None and source.lookup("unknown") is None


@pytest.mark.parametrize(
    "row",
    [
        "192.0.2.0/24,FR",
        "192.0.2.1/24,FR",
        "192.0.2.0/25,FR",
        "0.0.0.0/0,FR",
        "192.0.2.0/255.255.255.0,FR",
        "192.0.2.0,FR",
        "192.0.2.0/024,FR",
        "2001:db8::/49,FR",
        "2001:db8::%test/32,FR",
        "2001:db8::/129,FR",
        "2001:db8::/32,FR\n2001:0db8:0:0::/32,FR",
        "2001:db8::/32,RU",
        "2001:db8::/32,RU-UNK",
        "2001:db8::/32,XX",
        "2001:db8::/32,ZZ",
        "2001:db8::/32,UN",
        "2001:db8::/32,ru",
        "2001:db8::/32,FR-ABCD",
        "2001:db8::/32, FR",
        '2001:db8::/32,"FR"',
        "2001:db8::/32,FR,secret",
        "2001:db8::/32,FR\n",
        "invalid,DE",
    ],
)
def test_one_bad_row_disables_the_whole_table_without_leaks(tmp_path, caplog, row):
    assert table(tmp_path, "192.0.2.0/24,RU-MOW", row) is None
    assert caplog.messages == [regions.NOTICE]
    assert caplog.records[0].exc_info is None


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"cidr,region",
        b"\xef\xbb\xbfcidr,region\n192.0.2.0/24,FR",
        b"network,region\n192.0.2.0/24,FR",
        b"cidr,region\n192.0.2.0/24,-",
    ],
)
def test_bad_header_encoding_and_empty_coverage(tmp_path, raw):
    assert regions.load("shop", *write(tmp_path / "malformed", raw)) is None


def test_configuration_is_optional_checked_bounded_and_read_once(tmp_path, monkeypatch, caplog):
    raw = b"cidr,region\n192.0.2.0/24,DE-BE\n2001:db8::/32,FR-75\n"
    path, digest = write(tmp_path / "private.csv", raw)
    for role in ("shop", "office"):
        assert regions.load(role, "", "") is None
        source = regions.load(role, path, digest)
        assert source.count == 2
    assert regions.load("console", str(path), "invalid") is None and not caplog.records
    for candidate, checksum in (
        (path, ""),
        ("", digest),
        (path, digest.upper()),
        (path, "0" * 64),
        (path.name, digest),
        (tmp_path, digest),
        (tmp_path / "missing", digest),
        ("//invalid.test/regions.csv", digest),
        ("https://invalid.test/", digest),
    ):
        assert regions.load("shop", candidate, checksum) is None
    with monkeypatch.context() as limits:
        limits.setattr(regions, "MAX_ROWS", 1)
        assert regions.load("shop", path, digest) is None
    with monkeypatch.context() as limits:
        limits.setattr(regions, "MAX_BYTES", len(raw) - 1)
        assert regions.load("office", path, digest) is None
    if os.name == "posix":
        alias = tmp_path / "link"
        alias.symlink_to(path)
        assert regions.load("shop", alias, digest) is None
    path.write_bytes(b"modified")
    assert source.count == 2 and regions.load("shop", path, digest) is None
    assert set(caplog.messages) == {regions.NOTICE}


def test_only_remote_addr_matters_and_scenarios_are_separate(tmp_path, rf, settings):
    root = synthetic(4)
    settings.ROLE = "shop"
    settings.REGIONS = table(tmp_path, f"{root},FR")
    spoof = rf.get(
        "/",
        REMOTE_ADDR="127.0.0.1",
        HTTP_X_FORWARDED_FOR=str(root[1]),
        HTTP_X_REAL_IP=str(root[1]),
        HTTP_X_ABM_REGION="FR",
    )
    request = rf.get("/", REMOTE_ADDR=str(root[1]))
    assert bridge.fingerprint(spoof, ordinary_login=True)["region"] is None
    assert bridge.fingerprint(request)["region"] is None
    fake = bridge.fingerprint(request, "home", ordinary_login=True)
    assert fake["simulated"] and fake["region"] == "RU-MOW"
    settings.PUBLIC = True
    actual = bridge.fingerprint(request, "home", ordinary_login=True)
    assert not actual["simulated"] and actual["region"] == "FR"
    assert str(root[1]) not in str(actual) and str(root) not in str(actual)
    assert actual["network"] == bridge.fingerprint(request)["network"]
    settings.ROLE = "console"
    assert bridge.fingerprint(request, ordinary_login=True)["region"] is None
    with pytest.raises(ValueError) as error:
        bridge.fingerprint(rf.get("/", REMOTE_ADDR="private-value"))
    assert "private-value" not in str(error.value)


@pytest.mark.parametrize(
    "before,after,signal",
    [
        (None, None, 0),
        (None, "FR", 0),
        ("FR", None, 0),
        ("FR", "FR", 0),
        ("FR", "DE", 1),
    ],
)
def test_unknown_region_does_not_trigger_change(before, after, signal):
    base = {"hour": 12, "ip": "0" * 32, "sid": str(uuid4()), "op": "login"}
    result = rules.evaluate({**base, "region": after}, [{**base, "region": before}])
    assert result["features"]["region"] == signal
    assert result["score"] == signal * rules.WEIGHTS["region"]


@pytest.mark.django_db
@pytest.mark.parametrize("role,group,version", [("shop", "A", 4), ("office", "B", 6)])
def test_only_authenticated_nonparticipant_login_uses_source(
    role, group, version, settings, monkeypatch, tmp_path
):
    root = synthetic(version)
    settings.ROLE = role
    settings.PUBLIC = True
    settings.ORIGINS = {key: f"https://{key}.ci.test" for key in deploy.ROLES}
    settings.ALLOWED_HOSTS = [role + ".ci.test"]
    settings.PILOT_OPEN = True
    settings.PILOT_END = int(time.time()) + 3600
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.REGIONS = Mock(wraps=table(tmp_path, f"{root},FR-75"))
    events = []

    def transport(kind, data, timeout=None):
        if kind == "sync":
            return {"version": 1, "stop": [], "rules": rules.defaults(role)}
        if kind == "pilot" and data["kind"] == "poll":
            return {"open": True, "end": settings.PILOT_END, "remove": []}
        if kind == "pilot" and data["kind"] == "withdraw":
            assert "region" not in data
            return {"received": True, "pending": False}
        if kind == "report":
            return {"received": True}
        assert kind == "assess"
        event = data["event"]
        wire.parse_event(event)
        events.append(event)
        action = "deny" if not event["valid"] else "allow"
        if event["valid"] and event["group"] and event["op"] == "login":
            action = "challenge"
        return {"version": 1, "action": action, "eid": event["eid"], "score": 8}

    monkeypatch.setattr(bridge, "call", transport)
    bridge.refresh()
    client = Client(
        HTTP_HOST=settings.ALLOWED_HOSTS[0], enforce_csrf_checks=True, REMOTE_ADDR=str(root[3])
    )

    def post(route, status=200, **values):
        csrf = client.get("/api/state", secure=True).json()["csrf"]
        response = client.post(
            "/api/" + route,
            {"id": str(uuid4()), **values},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
            secure=True,
            HTTP_ORIGIN=settings.ORIGINS[role],
        )
        assert response.status_code == status
        return response.json()

    password = secrets.token_urlsafe(24)
    identity.create("ordinary", password)
    secret = pyotp.random_base32()
    study_password = secrets.token_urlsafe(24)
    user = identity.create(
        "participant",
        study_password,
        group=group,
        participant=secrets.token_hex(16),
        confirmed_at=timezone.now(),
        otp=identity.seal(secret),
        extra={
            "consent_version": "1",
            "pilot_public": True,
            "pilot_end": settings.PILOT_END,
            "retire": settings.PILOT_END,
            "role": "member",
        },
    )
    subject = user.identity.subject
    for username in ("missing", "ordinary", "participant"):
        post("login", 401, username=username, password="incorrect")
    settings.REGIONS.lookup.assert_not_called()
    assert len(events) == 2 and all(e["region"] is None for e in events)
    post("login", username="ordinary", password=password)
    assert events[-1]["region"] == "FR-75" and Access.objects.get().context["region"] is None
    read = {"kind": "history"} if role == "shop" else {"kind": "open", "ref": "brief"}
    post("resource", **read)
    post("logout")
    post("login", username="participant", password=study_password, otp=pyotp.TOTP(secret).now())
    post("resource", **read)
    assert any(e["group"] == group and e["op"] == "login" and e["valid"] for e in events)
    assert all(e["region"] is None for e in events[3:])
    assert str(root[3]) not in json.dumps(events)
    assert not post("pilot", kind="withdraw", confirm=True)["pending"]
    assert not Profile.objects.filter(group=group).exists()
    assert not Delivery.objects.filter(subject=subject).exists()
    settings.REGIONS.lookup.assert_called_once_with(root[3])


@pytest.mark.django_db
@pytest.mark.parametrize("group", ["A", "B"])
def test_console_refuses_region_in_pilot_live_and_queued_messages(settings, rf, group):
    settings.PILOT_OPEN = True
    settings.PILOT_END = int(time.time()) + 3600
    settings.PUBLIC = True
    expires = timezone.now() + timedelta(hours=1)
    item = PilotInvitation.objects.create(
        digest=secrets.token_hex(32),
        group=group,
        public=True,
        research=Research.objects.create(seed=8601, result={}),
        study_end=settings.PILOT_END,
        expires=expires,
        retire_at=expires,
    )
    subject = str(uuid4())
    PilotEnrollment.objects.create(invitation=item, site="shop", subject=subject, version="1")
    observation = {**bridge.fingerprint(rf.get("/")), "region": "DE-BE"}
    ticket = bridge.decide(observation, subject, uuid4(), "login", group=group)
    event = ticket["event"]
    assert ticket["fallback"] and event["region"] is None
    for late in (False, True):
        with pytest.raises(ValueError):
            collector.ingest("shop", {**event, "region": "DE-BE"}, late)
        with pytest.raises(ValueError):
            collector.ingest("shop", {**event, "region": "DE-BE", "group": ""}, late)
    assert not Event.objects.exists()
    assert collector.ingest("shop", event, True).observation["region"] is None
    registry.withdraw("shop", subject)
    assert not Event.objects.exists()
    with pytest.raises(ValueError):
        collector.ingest("shop", event, True)


def test_public_bundles_load_the_optional_table_only_for_sites(tmp_path):
    root = deploy.generate(
        tmp_path / "nodes",
        {s: f"{s}.ci.test" for s in deploy.ROLES},
        "local/abm:testing",
        isolated=True,
    )
    path, digest = write(tmp_path / "operator.csv", b"cidr,region\n192.0.2.0/24,DE-BE\n")
    for node, roles in deploy.NODES.items():
        bundle = root / node
        specs = json.loads((bundle / "compose.yaml").read_text("utf8"))["services"]
        for role in roles:
            env = {k: v for k, v in os.environ.items() if not k.startswith(("ABM_", "PG"))}
            env.update(specs[role]["environment"])
            env.update(json.loads((bundle / f"{role}.key").read_text("utf8")))
            env.update(
                ABM_HOME=str(tmp_path / role),
                ABM_REGIONS_FILE=str(path),
                ABM_REGIONS_SHA256=digest,
                PYTHONUTF8="1",
            )
            # Bare settings import never opens a database or network connection.
            check = (
                "from sentinel import settings as s; assert s.PUBLIC; "
                "print(s.REGIONS.count if s.REGIONS else 0)"
            )
            result = subprocess.run(
                [sys.executable, "-c", check], env=env, capture_output=True, timeout=20
            )
            assert result.returncode == 0 and not result.stderr
            assert result.stdout.strip() == (b"0" if role == "console" else b"1")
