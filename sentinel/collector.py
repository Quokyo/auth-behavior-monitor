"""The console makes recommendations. A later receipt states what the site actually did."""

import time
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.csrf import csrf_exempt

from . import research, rules, wire
from .models import Event, Policy, Setting, Termination, Trail
from .pilot import registry
from .wire import as_id, exact, require


def current(site):
    latest = Policy.objects.filter(site=site).order_by("-version").first()
    if latest:
        return latest
    return Policy.objects.get_or_create(
        site=site, version=1, defaults={"rules": rules.defaults(site)}
    )[0]


def is_paused(site):
    pause = Setting.objects.filter(pk="pause:" + site).first() if not settings.PUBLIC else None
    return bool(pause and pause.data > time.time())


def sync(site, data):
    online = data.pop("sessions", [])
    count = data.pop("count", 0)
    require(type(online) is list and len(online) <= 150)
    wire.number(count, len(online), 10**7)
    for row in online:
        exact(row, "sid", "subject", "os", "browser", "started", "last", "expires")
        as_id(row["sid"])
        as_id(row["subject"])
        require(row["os"] in wire.OS and row["browser"] in wire.BROWSER)
        for k in ("started", "last", "expires"):
            wire.number(row[k], 1, 2**40)
    exact(data, "version", "closed", "queue", "lost")
    wire.number(data["version"], 0, 2**31 - 1)
    wire.number(data["queue"], 0, 100000)
    wire.number(data["lost"], 0, 2**53 - 1)
    require(type(data["closed"]) is list and len(data["closed"]) <= 100)
    ids = [as_id(s) for s in data["closed"]]
    policy = current(site)
    require(data["version"] <= policy.version)
    state, _ = Setting.objects.select_for_update().get_or_create(name="peer:" + site)
    online, count = registry.filter_sessions(site, online, count)
    state.data = {
        "version": max(state.data.get("version", 0), data["version"]),
        "queue": data["queue"],
        "lost": data["lost"],
        "sessions": online,
        "count": count,
    }
    state.save()
    pending = Termination.objects.filter(site=site, confirmed=None)
    pending.filter(sid__in=ids).update(confirmed=timezone.now())
    return {
        "version": policy.version,
        "rules": policy.rules,
        "stop": [str(x) for x in pending.order_by("created").values_list("sid", flat=True)[:100]],
    }


def classify(site, e, at):
    history = list(
        Event.objects.filter(
            site=site,
            subject=e["subject"],
            trusted=True,
            at__lt=at,
            at__gte=at - timedelta(days=30),
        )
        .order_by("-at", "-pk")
        .values_list("observation", flat=True)[:60]
    )
    prior = [{**h, "hour": wire.parse_hour(h["at"])} for h in history]
    result = rules.evaluate({**e, "hour": at.hour}, prior)
    flags = Event.objects.filter(site=site, subject=e["subject"], at__lt=at)
    selected = registry.model_for(site, e["subject"]) if e["group"] else None
    comparison = research.compare({**e, "hour": at.hour}, flags, at, selected)
    if comparison:
        result["comparison"] = comparison
    if e["group"] and e["op"] in ("login", "read") and e["valid"]:
        # A has no read detector. A missing model score also stays unknown.
        if e["group"] == "A":
            result["pilot_alert"] = result["baseline"] if e["op"] == "login" else None
        else:
            result["pilot_alert"] = (comparison or {}).get("alert")
    previous = flags.filter(reviewed="confirmed").order_by("-at").first()
    if previous and not flags.filter(at__gt=previous.at, outcome="verified", trusted=True).exists():
        result["score"] = max(60, result["score"])
        result["reasons"].append("После инцидента ещё не было подтверждения личности")
    result["support"] = len(history)
    result["engine"] = "rules"
    result["region_missing"] = not e["region"]
    return result


def recommend(e, score, p):
    op = e["op"]
    if op == "logout":
        return "allow"
    if not e["valid"]:
        return "deny"
    if e["group"] and op in ("login", "read"):
        # An arm cannot change access, feed its own alerts into trusted history or tip off raters.
        # Authentication, resource authorization, session stops and fallback are separate gates.
        return "challenge" if settings.PUBLIC and op == "login" else "allow"
    return rules.respond(p, op, score["score"])


def deleted_key(site, subject):
    return "purged:" + salted_hmac("abm-forget:" + site, subject, algorithm="sha256").hexdigest()


def ingest(site, e, late):
    at = wire.parse_event(e)
    registry.validate_event(site, e, at)
    require(not Setting.objects.filter(name=deleted_key(site, e["subject"])).exists())
    stored = Event.objects.select_for_update().filter(site=site, eid=e["eid"]).first()
    if stored:
        require(stored.observation == e)
        return stored
    if late:
        score = {
            "score": None,
            "features": {},
            "reasons": ["Нет своевременной оценки"],
            "baseline": None,
            "engine": "offline",
            "support": 0,
            "region_missing": not e["region"],
        }
        action = "unavailable"
    else:
        require((timezone.now() - at).total_seconds() <= 120)
        policy = Policy.objects.filter(site=site, version=e["version"]).first()
        require(policy is not None)
        score = classify(site, e, at)
        action = recommend(e, score, policy.rules)
        if e["op"] != "logout" and Termination.objects.filter(site=site, sid=e["sid"]).exists():
            action = "deny"
            score["reasons"].append("Запрошено завершение сеанса")
    obj, _ = Event.objects.select_for_update().get_or_create(
        site=site,
        eid=e["eid"],
        defaults=dict(
            subject=e["subject"],
            sid=e["sid"],
            op=e["op"],
            at=at,
            observation=e,
            evaluation=score,
            decision=action,
            rule=e["version"],
            fallback=late,
        ),
    )
    require(obj.observation == e)
    return obj


def assess(site, data):
    exact(data, "event")
    obj = ingest(site, data["event"], False)
    require(not obj.fallback)
    return {
        "eid": str(obj.eid),
        "action": obj.decision,
        "score": obj.evaluation["score"],
        "version": obj.rule,
    }


def report(site, data):
    exact(data, "event", "actual", "outcome", "fallback")
    action, outcome, fb = data["actual"], data["outcome"], data["fallback"]
    require(action in rules.ACTIONS and outcome in wire.OUTCOMES and type(fb) is bool)
    obj = ingest(site, data["event"], fb)
    require(
        fb
        or obj.decision == action
        or (obj.op == "password" and action == "challenge" and obj.decision in ("allow", "notice"))
    )
    if obj.outcome not in ("pending", "waiting"):
        # A retry cannot reopen a finished challenge.
        require(obj.actual == action and obj.fallback == fb and outcome in (obj.outcome, "waiting"))
        return {"received": True}
    if obj.outcome == "waiting":
        require(obj.actual == action and obj.fallback == fb)
    if outcome in ("waiting", "verified"):
        require(action == "challenge")
    require(action != "deny" or outcome in ("denied", "rejected", "forbidden", "expired"))
    obj.actual = action
    obj.outcome = outcome
    obj.fallback = fb
    obj.trusted = bool(
        not fb
        and obj.observation["valid"]
        and obj.reviewed != "confirmed"
        and obj.label != "unknown"
        and (
            outcome == "verified"
            or (outcome == "ok" and action == "allow" and obj.evaluation["score"] < 25)
        )
    )
    obj.save(update_fields=["actual", "outcome", "fallback", "trusted"])
    return {"received": True}


def forget(site, data):
    exact(data, "subject")
    subject = as_id(data["subject"])
    Setting.objects.update_or_create(name=deleted_key(site, subject), defaults={"data": {}})
    items = Event.objects.filter(site=site, subject=subject)
    sessions = list(items.values_list("sid", flat=True))
    ids = list(items.values_list("eid", flat=True))
    Termination.objects.filter(site=site, sid__in=sessions).delete()
    Trail.objects.filter(site=site, ref__in=[str(v) for v in sessions + ids] + [subject]).delete()
    items.delete()
    return {"received": True}


def label(site, data):
    exact(data, "subject", "eid", "label")
    require(data["label"] in ("regular", "unknown"))
    obj = Event.objects.select_for_update().get(
        site=site, subject=as_id(data["subject"]), eid=as_id(data["eid"])
    )
    obj.label = data["label"]
    if obj.label == "unknown":
        obj.trusted = False
    obj.save(update_fields=["label", "trusted"])
    return {"received": True}


@csrf_exempt
def service(request, kind):
    if settings.ROLE != "console" or kind not in wire.KINDS or request.method != "POST":
        return JsonResponse({"error": "not found"}, status=404)
    auth = wire.verify(request, kind)
    if not auth:
        return JsonResponse({"error": "signature"}, status=403)
    key, site, when, sig = auth
    if is_paused(site):
        return JsonResponse({"error": "local simulation"}, status=503)
    try:
        with transaction.atomic():
            message = wire.decode(request.body)
            if kind in ("forget", "label"):
                require(not registry.model_for(site, as_id(message["subject"])))
            result = {
                "pilot": registry.dispatch,
                "assess": assess,
                "report": report,
                "sync": sync,
                "label": label,
                "forget": forget,
            }[kind](site, message)
            raw = wire.encode(result)
    except ValueError, TypeError, KeyError, OverflowError, Event.DoesNotExist:
        return JsonResponse({"error": "invalid message"}, status=400)
    response = HttpResponse(raw, content_type="application/json")
    response["X-ABM-Signature"] = wire.sign(key, site, kind, when, raw, sig)
    return response
