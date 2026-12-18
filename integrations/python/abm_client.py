"""Server-side ABM/1 client. Python 3.11+, standard library only.

Use one client per site and serialize sync calls. This module never handles
passwords, OTPs, cookies, browser headers or identifiers from your user table.
"""

import hashlib
import hmac
import ipaddress
import json
import os
import re
import ssl
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlsplit
from uuid import UUID, uuid4

SITES = ("shop", "office")
OPERATIONS = ("login", "read", "order", "address", "document", "password", "logout")
ACTIONS = ("allow", "notice", "challenge", "deny")
OUTCOMES = ("ok", "rejected", "denied", "waiting", "verified", "expired", "closed", "forbidden")
DEVICES = ("desktop", "phone", "tablet", "unknown")
SYSTEMS = ("Windows", "macOS", "Android", "iOS", "Linux", "unknown")
BROWSERS = ("Firefox", "Safari", "Chrome", "Edge", "Opera", "Yandex", "unknown")
LIMIT = 65536
MAX_VERSION = 2**31 - 1


class Unavailable(Exception):
    """Temporary outage. Apply a local reserve decision or postpone delivery."""


class ProtocolError(Exception):
    """Authentication, TLS or schema failure. Never treat this as approval."""


def _check(condition):
    if not condition:
        raise ValueError("Invalid ABM/1 field")


def _number(value, low, high):
    _check(type(value) is int and low <= value <= high)


def _identifier(value):
    _check(type(value) is str and len(value) == 36)
    try:
        parsed = UUID(value)
    except ValueError:
        raise ValueError("Expected an opaque UUIDv4") from None
    _check(str(parsed) == value and parsed.version == 4)


def _exact(value, *names):
    _check(type(value) is dict and set(value) == set(names))


def _unique(pairs):
    result = dict(pairs)
    _check(len(result) == len(pairs))
    return result


def _signature(key, site, method, stamp, body, request_signature=""):
    prefix = f"ABM/1\n{site}\n{method}\n{stamp}\n{request_signature}\n".encode()
    return hmac.digest(key, prefix + body, hashlib.sha256).hex()


@dataclass(frozen=True, slots=True, repr=False)
class Event:
    site: str
    eid: str
    sid: str
    subject: str
    at: str
    op: str
    valid: bool
    failures: int
    version: int
    device: str
    os: str
    browser: str
    ip: str
    network: str
    region: str | None

    def __post_init__(self):
        for value in (self.eid, self.sid, self.subject):
            _identifier(value)
        _check(self.site in SITES and self.op in OPERATIONS and type(self.valid) is bool)
        _check(self.device in DEVICES and self.os in SYSTEMS and self.browser in BROWSERS)
        _number(self.failures, 0, 100)
        _number(self.version, 0, MAX_VERSION)
        for token in (self.ip, self.network):
            _check(type(token) is str and re.fullmatch("[0-9a-f]{32}", token))
        _check(
            self.region is None
            or (type(self.region) is str and re.fullmatch("[A-Z]{2}(-[A-Z0-9]{1,3})?", self.region))
        )
        _check(
            type(self.at) is str
            and re.fullmatch(
                r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?\+00:00", self.at, re.ASCII
            )
        )
        datetime.fromisoformat(self.at)


@dataclass(frozen=True, slots=True, repr=False)
class Decision:
    event: Event
    action: str
    score: int | None
    fallback: bool


def _policy(data, previous):
    _exact(data, "version", "rules", "stop")
    _number(data["version"], 1, MAX_VERSION)
    rules = data["rules"]
    _exact(rules, "mode", "thresholds", "matrix")
    _check(rules["mode"] in ("observe", "active"))
    levels = rules["thresholds"]
    _check(type(levels) is list and len(levels) == 3)
    for level in levels:
        _number(level, 1, 100)
    _check(levels[0] < levels[1] < levels[2])
    _exact(rules["matrix"], *OPERATIONS[:-1])
    for row in rules["matrix"].values():
        _check(type(row) is list and len(row) == 5 and all(a in ACTIONS for a in row))
    _check(type(data["stop"]) is list and len(data["stop"]) <= 100)
    for sid in data["stop"]:
        _identifier(sid)
    if previous:
        _check(
            data["version"] > previous["version"]
            or (data["version"] == previous["version"] and data["rules"] == previous["rules"])
        )


class Client:
    def __init__(self, url, site, signing_key, fingerprint_key, *, timeout=1.5, ca_file=None):
        _check(site in SITES)
        for key in (signing_key, fingerprint_key):
            _check(type(key) is str and len(key) >= 48 and key.isprintable())
        _check(signing_key != fingerprint_key)
        _check(type(timeout) in (float, int) and 0 < timeout <= 10)
        _check(type(url) is str and url.isascii() and all(32 < ord(c) < 127 for c in url))
        origin = urlsplit(url)
        _check(
            origin.scheme == "https"
            and origin.hostname
            and url == "https://" + origin.netloc
            and origin.username is None
            and origin.password is None
            and not origin.netloc.endswith(":")
            and origin.port != 0
            and re.fullmatch("[a-z0-9.:-]+", origin.hostname)
        )
        self.site = site
        self._host, self._port = origin.hostname, origin.port or 443
        self._key, self._privacy = signing_key.encode(), fingerprint_key.encode()
        self._tls = ssl.create_default_context(cafile=ca_file)
        self._timeout = timeout
        self._policy = None
        self._expires = 0

    @classmethod
    def from_env(cls):
        site = os.environ["ABM_SITE"]
        _check(site in SITES)
        return cls(
            os.environ["ABM_CONSOLE_URL"],
            site,
            os.environ[f"ABM_{site.upper()}_KEY"],
            os.environ["ABM_FINGERPRINT_KEY"],
        )

    @property
    def version(self):
        return self._policy["version"] if self._policy else 0

    def _post(self, method, payload):
        body = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        _check(len(body) <= LIMIT)
        stamp = str(int(time.time()))
        signature = _signature(self._key, self.site, method, stamp, body)
        headers = {
            "Content-Type": "application/json",
            "X-ABM-Site": self.site,
            "X-ABM-Time": stamp,
            "X-ABM-Signature": signature,
        }
        start = time.monotonic()
        conn = HTTPSConnection(self._host, self._port, timeout=self._timeout, context=self._tls)
        try:
            conn.request("POST", "/v1/" + method, body, headers)
            with conn.getresponse() as reply:
                if reply.status in (408, 429) or 500 <= reply.status <= 599:
                    raise Unavailable("ABM temporarily unavailable")
                if reply.status != 200:
                    raise ProtocolError(f"ABM rejected request (HTTP {reply.status})")
                raw = reply.read(LIMIT + 1)
                if time.monotonic() - start > self._timeout:
                    raise Unavailable("ABM deadline exceeded")
                _check(len(raw) <= LIMIT)
                _check(
                    reply.getheader("Content-Type", "").split(";")[0].strip() == "application/json"
                )
                actual = reply.getheader("X-ABM-Signature", "")
                expected = _signature(self._key, self.site, method, stamp, raw, signature)
                _check(
                    re.fullmatch("[a-f0-9]{64}", actual) and hmac.compare_digest(actual, expected)
                )
                result = json.loads(raw.decode("utf8"), object_pairs_hook=_unique)
                _check(type(result) is dict)
                return result
        except ssl.SSLError:
            raise ProtocolError("TLS validation failed") from None
        except OSError, HTTPException:
            raise Unavailable("ABM transport unavailable") from None
        except ValueError, RecursionError:
            raise ProtocolError("Unverified ABM response") from None
        finally:
            conn.close()

    def sync(self, *, closed=(), sessions=(), count=None, queue=0, lost=0):
        """Return session UUIDs to revoke. Acknowledge only after local revocation."""
        _check(type(closed) in (list, tuple) and len(closed) <= 100)
        _check(type(sessions) in (list, tuple) and len(sessions) <= 150)
        for sid in closed:
            _identifier(sid)
        for row in sessions:
            _exact(row, "sid", "subject", "os", "browser", "started", "last", "expires")
            _identifier(row["sid"])
            _identifier(row["subject"])
            _check(row["os"] in SYSTEMS and row["browser"] in BROWSERS)
            for field in ("started", "last", "expires"):
                _number(row[field], 1, 2**40)
        count = len(sessions) if count is None else count
        _number(count, len(sessions), 10**7)
        _number(queue, 0, 100000)
        _number(lost, 0, 2**53 - 1)
        data = self._post(
            "sync",
            {
                "version": self.version,
                "closed": closed,
                "sessions": sessions,
                "count": count,
                "queue": queue,
                "lost": lost,
            },
        )
        try:
            _policy(data, self._policy)
        except ValueError, TypeError:
            raise ProtocolError("Invalid or downgraded policy") from None
        self._policy = data
        self._expires = time.monotonic() + 900
        return tuple(data["stop"])

    def event(
        self,
        *,
        subject,
        sid,
        op,
        valid,
        remote_addr,
        failures=0,
        device="unknown",
        system="unknown",
        browser="unknown",
        region=None,
    ):
        """Pass the actual client address after trusted-proxy validation on your server."""
        _check(type(remote_addr) is str and "%" not in remote_addr)
        try:
            ip = ipaddress.ip_address(remote_addr)
        except ValueError:
            raise ValueError("Invalid client address") from None
        net = ipaddress.ip_network((ip, 24 if ip.version == 4 else 48), strict=False)

        def pseudonym(kind, value):
            data = f"{self.site}:{kind}:{value}".encode()
            return hmac.digest(self._privacy, data, "sha256").hex()[:32]

        return Event(
            self.site,
            str(uuid4()),
            sid,
            subject,
            datetime.now(timezone.utc).isoformat(),
            op,
            valid,
            failures,
            self.version,
            device,
            system,
            browser,
            pseudonym("ip", ip),
            pseudonym("net", net),
            region,
        )

    def _payload(self, event):
        _check(type(event) is Event and event.site == self.site)
        data = asdict(event)
        data.pop("site")
        return {**data, "group": "", "simulated": False}

    def assess(self, event):
        payload = self._payload(event)
        if not self.version or event.version != self.version or time.monotonic() >= self._expires:
            raise Unavailable("Refresh the policy")
        result = self._post("assess", {"event": payload})
        try:
            _exact(result, "eid", "version", "action", "score")
            _number(result["version"], 1, MAX_VERSION)
            _number(result["score"], 0, 100)
            _check(result["eid"] == event.eid and result["version"] == event.version)
            action = result["action"]
            _check(action in ACTIONS)
            if event.op == "logout":
                _check(action == "allow")
            elif not event.valid:
                _check(action == "deny")
        except TypeError, ValueError:
            raise ProtocolError("Invalid decision") from None
        return Decision(event, action, result["score"], False)

    def reserve(self, event):
        self._payload(event)
        action = "deny"
        if event.op == "logout":
            action = "allow"
        elif (
            event.valid
            and self._policy
            and event.version == self.version
            and time.monotonic() < self._expires
        ):
            action = self._policy["rules"]["matrix"][event.op][4]
        return Decision(event, action, None, True)

    def _receipt(self, method, data):
        response = self._post(method, data)
        if set(response) != {"received"} or response["received"] is not True:
            raise ProtocolError("Missing acknowledgement")

    def report(self, decision, outcome, *, actual=None):
        _check(type(decision) is Decision and type(decision.fallback) is bool)
        payload = self._payload(decision.event)
        action = decision.action if actual is None else actual
        _check(action in ACTIONS and outcome in OUTCOMES)
        if action != decision.action:
            _check(
                decision.event.op == "password"
                and action == "challenge"
                and decision.action in ("allow", "notice")
            )
        if outcome in ("waiting", "verified"):
            _check(action == "challenge")
        if action == "deny":
            _check(outcome in ("denied", "rejected", "forbidden", "expired"))
        self._receipt(
            "report",
            {
                "event": payload,
                "actual": action,
                "outcome": outcome,
                "fallback": decision.fallback,
            },
        )

    def label(self, subject, eid, label):
        _identifier(subject)
        _identifier(eid)
        _check(label in ("regular", "unknown"))
        self._receipt("label", {"subject": subject, "eid": eid, "label": label})

    def forget(self, subject):
        _identifier(subject)
        self._receipt("forget", {"subject": subject})
