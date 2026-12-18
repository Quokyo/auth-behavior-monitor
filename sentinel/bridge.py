"""Site half of the protocol. Retrying telemetry never retries a protected command."""

import hashlib
import hmac
import ipaddress
import re
import time
import uuid
from datetime import timedelta
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from urllib.parse import urlsplit

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils import timezone

from . import regions, rules, wire
from .models import Access, Delivery, Setting, Trail
from .wire import require

MAX_QUEUE = 2000
CACHE_SECONDS = 900


class Unavailable(Exception):
    pass


def deadline(kind):
    # A local evaluation competes with the two sites on the same laptop.
    return 3.0 if kind == "assess" and not settings.PUBLIC else 1.5


def call(kind, data, timeout=None):
    if timeout is None:
        timeout = deadline(kind)
    url = urlsplit(settings.ORIGINS["console"])
    site = settings.ROLE
    key = settings.SITE_KEYS[site]
    payload = wire.encode(data)
    headers = wire.headers(key, site, kind, payload)
    connection = (HTTPSConnection if settings.PUBLIC else HTTPConnection)(
        url.hostname, url.port, timeout=timeout
    )
    start = time.monotonic()
    try:
        connection.request("POST", "/v1/" + kind, payload, headers)
        response = connection.getresponse()
        raw = response.read(65537)
        if response.status != 200 or len(raw) > 65536 or time.monotonic() - start > timeout:
            raise Unavailable()
        expected = wire.sign(
            key, site, kind, headers["X-ABM-Time"], raw, headers["X-ABM-Signature"]
        )
        sig = response.getheader("X-ABM-Signature", "")
        if not re.fullmatch("[0-9a-f]{64}", sig) or not hmac.compare_digest(sig, expected):
            raise Unavailable()
        return wire.decode(raw)
    except (HTTPException, OSError, ValueError) as exc:
        raise Unavailable() from exc
    finally:
        connection.close()


def check_policy(d):
    wire.exact(d, "version", "rules")
    wire.number(d["version"], 1, 2**31 - 1)
    rules.validate(d["rules"])
    return d


def cached(expire=True):
    try:
        data = Setting.objects.get(pk="policy").data
        return check_policy(
            signing.loads(
                data["signed"],
                salt="policy:" + settings.ROLE,
                max_age=CACHE_SECONDS if expire else None,
            )
        )
    except (
        Setting.DoesNotExist,
        signing.BadSignature,
        TypeError,
        KeyError,
        ValueError,
        AttributeError,
    ):
        return None


def read(name, default):
    obj = Setting.objects.filter(pk=name).first()
    return obj.data if obj else default


def put(name, data):
    Setting.objects.update_or_create(name=name, defaults={"data": data})


def refresh():
    from .pilot.participant import poll

    active = (
        Access.objects.filter(revoked=None, expires__gt=timezone.now())
        .select_related("user__identity")
        .order_by("-last_seen")
    )
    users = [
        {
            "sid": str(a.sid),
            "subject": str(a.user.identity.subject),
            "os": a.context["os"],
            "browser": a.context["browser"],
            "started": int(a.started.timestamp()),
            "last": int(a.last_seen.timestamp()),
            "expires": int(a.expires.timestamp()),
        }
        for a in active[:150]
    ]
    old = cached(False)
    reply = call(
        "sync",
        {
            "version": old["version"] if old else 0,
            "closed": read("closed", []),
            "sessions": users,
            "count": max(len(users), active.count()),
            "queue": Delivery.objects.count(),
            "lost": read("lost", 0),
        },
    )
    try:
        wire.exact(reply, "version", "rules", "stop")
        stop = reply.pop("stop")
        require(type(stop) is list and len(stop) <= 100)
        ids = [wire.as_id(s) for s in stop]
        policy = check_policy(reply)
        if old:
            require(policy["version"] > old["version"] or policy == old)
    except (ValueError, TypeError, KeyError) as exc:
        raise Unavailable from exc
    with transaction.atomic():
        put("policy", {"signed": signing.dumps(policy, salt="policy:" + settings.ROLE)})
        if ids:
            Access.objects.filter(sid__in=ids, revoked=None).update(revoked=timezone.now())
            for sid in ids:
                put("stop:" + sid, {})
        put("closed", ids)
    poll()
    return policy


def digest(purpose, value):
    raw = (purpose + ":" + value).encode()
    return hmac.digest(settings.SECRET_KEY.encode(), raw, hashlib.sha256).hex()[:32]


def fingerprint(request, scenario="", *, ordinary_login=False):
    ua = request.headers.get("User-Agent", "")[:512]
    platform = next(
        (
            v
            for k, v in (
                ("iPhone", "iOS"),
                ("iPad", "iOS"),
                ("Android", "Android"),
                ("Macintosh", "macOS"),
                ("Windows", "Windows"),
                ("Linux", "Linux"),
            )
            if k in ua
        ),
        "unknown",
    )
    device = (
        "tablet"
        if "iPad" in ua or ("Android" in ua and "Mobile" not in ua)
        else (
            "phone"
            if platform in ("Android", "iOS")
            else ("unknown" if platform == "unknown" else "desktop")
        )
    )
    browser = next(
        (
            v
            for k, v in (
                ("Edg", "Edge"),
                ("OPR/", "Opera"),
                ("YaBrowser", "Yandex"),
                ("Firefox", "Firefox"),
                ("FxiOS", "Firefox"),
                ("Chrome", "Chrome"),
                ("CriOS", "Chrome"),
                ("Safari", "Safari"),
            )
            if k in ua
        ),
        "unknown",
    )
    ip = request.META.get("REMOTE_ADDR") or "127.0.0.1"
    region = None
    simulated = False
    if not settings.PUBLIC and scenario in ("home", "travel", "mobile", "roaming"):
        simulated = True
        ip, device, platform, browser, region = {
            "home": ("192.0.2.7", "desktop", "Windows", "Edge", "RU-MOW"),
            "travel": ("198.51.100.8", "desktop", "Windows", "Edge", "RU-SPE"),
            "mobile": ("198.51.100.24", "phone", "Android", "Chrome", "RU-MOW"),
            "roaming": ("203.0.113.17", "phone", "iOS", "Safari", "FR-IDF"),
        }[scenario]
    try:
        if not isinstance(ip, str):
            raise ValueError
        addr = ipaddress.ip_address(ip)
    except ValueError:
        raise ValueError("Неверный формат адреса запроса.") from None
    if ordinary_login and not simulated and settings.ROLE in rules.SITES and settings.REGIONS:
        region = settings.REGIONS.lookup(addr)
    net = ipaddress.ip_network((addr, regions.MAX_BITS[addr.version]), strict=False)
    return {
        "os": platform,
        "device": device,
        "browser": browser,
        "region": region,
        "simulated": simulated,
        "ip": digest("ip", str(addr)),
        "network": digest("net", str(net)),
    }


def decide(observation, subject, sid, op, valid=True, failures=0, group=""):
    policy = cached()
    event = {
        **observation,
        "subject": str(subject),
        "sid": str(sid),
        "eid": str(uuid.uuid4()),
        "at": timezone.now().isoformat(),
        "op": op,
        "group": group,
        "valid": valid,
        "failures": min(100, failures),
        "version": policy["version"] if policy else 0,
    }
    # Consent v1 excludes this data source. Guard the wire boundary as well.
    if group:
        event["region"] = None
    try:
        if policy is None:
            raise Unavailable
        reply = call("assess", {"event": event})
        wire.exact(reply, "eid", "action", "score", "version")
        require(reply["eid"] == event["eid"] and reply["action"] in rules.ACTIONS)
        wire.number(reply["score"], 0, 100)
        require(type(reply["version"]) is int and reply["version"] == event["version"])
        action = reply["action"]
        if not valid:
            require(action == "deny")
        if op == "logout":
            require(action == "allow")
        if settings.PUBLIC and group and op == "login":
            require(action in ("challenge", "deny"))
        return {"event": event, "actual": action, "fallback": False}
    except Unavailable, ValueError, KeyError, TypeError:
        action = rules.respond(policy["rules"] if policy else None, op, None) if valid else "deny"
        # A site's reserve policy must never bypass the public pilot's second factor.
        if settings.PUBLIC and group and op == "login" and action in ("allow", "notice"):
            action = "challenge"
        return {"event": event, "actual": action, "fallback": True}


def enqueue(kind, data, subject):
    with transaction.atomic():
        if kind == "forget":
            Delivery.objects.filter(subject=subject).delete()
        elif Delivery.objects.count() >= MAX_QUEUE:
            lost, _ = Setting.objects.select_for_update().get_or_create(
                name="lost", defaults={"data": 0}
            )
            lost.data += 1
            lost.save()
            return
        return Delivery.objects.create(subject=subject, data={"kind": kind, "body": data})


def prompt_receipt(item):
    try:
        if call("report", item.data["body"], timeout=0.8) == {"received": True}:
            Delivery.objects.filter(pk=item.pk).delete()
    except Unavailable:
        pass


def finish(ticket, outcome):
    from .pilot.participant import record

    event = ticket["event"]
    with transaction.atomic():
        if not record(event):
            return
        item = enqueue("report", {**ticket, "outcome": outcome}, event["subject"])
        if item and not ticket["fallback"]:
            transaction.on_commit(lambda: prompt_receipt(item), robust=True)
        Trail.objects.create(
            actor=event["subject"],
            verb=event["op"],
            site=settings.ROLE,
            ref=event["eid"],
            note="|".join(
                [
                    ticket["actual"],
                    outcome,
                    "reserve" if ticket["fallback"] else "online",
                    event["sid"],
                ]
            ),
        )


def drain(limit=30):
    from .pilot.participant import deliver

    deliver()
    for obj in Delivery.objects.filter(retry__lte=timezone.now()).order_by("created")[:limit]:
        kind = obj.data["kind"]
        try:
            if kind != "forget" and obj.created < timezone.now() - timedelta(days=6):
                with transaction.atomic():
                    put("lost", read("lost", 0) + 1)
                    obj.delete()
                continue
            response = call(kind, obj.data["body"])
            if response != {"received": True}:
                raise Unavailable
            obj.delete()
        except Unavailable:
            Delivery.objects.filter(pk=obj.pk).update(
                attempts=obj.attempts + 1,
                retry=timezone.now() + timedelta(seconds=min(60, 2 ** min(6, obj.attempts))),
            )
            break
