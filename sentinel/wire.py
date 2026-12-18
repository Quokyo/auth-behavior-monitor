"""Versioned service protocol. Only servers hold the keys."""

import hashlib
import hmac
import json
import re
import time
from datetime import datetime
from uuid import UUID

from django.conf import settings
from django.utils import timezone

from .rules import OPS

DEVICE = ("desktop", "phone", "tablet", "unknown")
OS = ("Windows", "macOS", "Android", "iOS", "Linux", "unknown")
BROWSER = ("Firefox", "Safari", "Chrome", "Edge", "Opera", "Yandex", "unknown")
KINDS = ("assess", "report", "sync", "forget", "label", "pilot")
OUTCOMES = ("ok", "rejected", "denied", "waiting", "verified", "expired", "closed", "forbidden")


def require(ok):
    if not ok:
        raise ValueError("Недопустимый формат сообщения")


def exact(data, *fields):
    require(type(data) is dict and set(data) == set(fields))


def number(n, low, high):
    require(type(n) is int and low <= n <= high)


def as_id(val):
    require(isinstance(val, str) and str(UUID(val)) == val and UUID(val).version == 4)
    return val


def parse_event(e):
    exact(
        e,
        "eid",
        "sid",
        "subject",
        "at",
        "op",
        "device",
        "os",
        "browser",
        "ip",
        "network",
        "region",
        "simulated",
        "failures",
        "group",
        "version",
        "valid",
    )
    for item in ("eid", "sid", "subject"):
        as_id(e[item])
    require(type(e["at"]) is str)
    at = datetime.fromisoformat(e["at"])
    require(at.tzinfo is not None and at.utcoffset().total_seconds() == 0)
    require(-60 <= (timezone.now() - at).total_seconds() <= 7 * 86400)
    require(e["device"] in DEVICE and e["os"] in OS and e["browser"] in BROWSER)
    require(e["op"] in OPS and e["group"] in ("", "A", "B"))
    for field in ("ip", "network"):
        require(isinstance(e[field], str) and re.fullmatch("[0-9a-f]{32}", e[field]))
    require(
        e["region"] is None
        or (type(e["region"]) is str and re.fullmatch("[A-Z]{2}(-[A-Z0-9]{1,3})?", e["region"]))
    )
    require(type(e["simulated"]) is bool and type(e["valid"]) is bool)
    require(not settings.PUBLIC or not e["simulated"])
    number(e["failures"], 0, 100)
    number(e["version"], 0, 2**31 - 1)
    return at


def encode(data):
    return json.dumps(
        data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def decode(raw):
    def no_duplicate(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs))
        return obj

    try:
        obj = json.loads(raw.decode("utf8"), object_pairs_hook=no_duplicate)
        require(type(obj) is dict)
        return obj
    except (RecursionError, UnicodeError) as exc:
        raise ValueError from exc


def sign(key, site, kind, when, raw, request_sig=""):
    prefix = f"ABM/1\n{site}\n{kind}\n{when}\n{request_sig}\n".encode()
    return hmac.digest(key.encode(), prefix + raw, hashlib.sha256).hex()


def headers(key, site, kind, raw):
    when = str(int(time.time()))
    return {
        "Content-Type": "application/json",
        "X-ABM-Site": site,
        "X-ABM-Time": when,
        "X-ABM-Signature": sign(key, site, kind, when, raw),
    }


def verify(request, kind):
    site = request.headers.get("X-ABM-Site", "")
    when = request.headers.get("X-ABM-Time", "")
    sig = request.headers.get("X-ABM-Signature", "")
    key = settings.SITE_KEYS.get(site)
    if (
        not key
        or not re.fullmatch(r"\d{10}", when, flags=re.ASCII)
        or abs(int(when) - time.time()) > 60
    ):
        return None
    if not re.fullmatch("[0-9a-f]{64}", sig):
        return None
    # During rotation only the console accepts the previous secret for this exact site.
    for candidate in (key, settings.PREVIOUS_KEYS.get(site)):
        if candidate and hmac.compare_digest(sig, sign(candidate, site, kind, when, request.body)):
            return candidate, site, when, sig
    return None


def parse_hour(at):
    return datetime.fromisoformat(at).hour
