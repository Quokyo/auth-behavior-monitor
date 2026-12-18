"""Operator scope, policy publication, status and incident workflow."""

import time
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncHour, TruncMinute
from django.utils import timezone

from . import bridge, collector, identity, rules, wire
from .identity import Problem, ensure, text
from .models import Access, Event, Policy, Setting, Termination, Trail


def sites_for(user):
    ensure(settings.ROLE == "console" and user.is_staff and user.is_active, "Доступ закрыт", 403)
    if user.is_superuser:
        return rules.SITES
    return tuple(s for s in rules.SITES if s in user.identity.extra.get("sites", []))


def brief(e):
    return {
        "site": e.site,
        "eid": str(e.eid),
        "subject": str(e.subject),
        "sid": str(e.sid),
        "op": e.op,
        "at": e.at,
        "decision": e.decision,
        "actual": e.actual,
        "outcome": e.outcome,
        "version": e.rule,
        "fallback": e.fallback,
        "review": e.reviewed,
        "evaluation": e.evaluation,
        "trusted": e.trusted,
        "label": e.label,
        "context": {
            k: e.observation[k]
            for k in ("os", "browser", "device", "region", "simulated", "group", "failures")
        },
    }


ATTENTION = (
    Q(fallback=True) | ~Q(decision="allow") | Q(actual="challenge") | Q(reviewed="confirmed")
)


def trends(items, window):
    ensure(window in ("30", "1440"), "Неизвестный период")
    span = 60 if window == "30" else 3600
    count = 30 if window == "30" else 24
    now = timezone.now()
    start = int(now.timestamp()) // span * span - (count - 1) * span
    buckets = [
        {"at": (start + i * span) * 1000, "total": 0, "alerts": 0, "logins": 0, "denied": 0}
        for i in range(count)
    ]
    group = TruncHour if span == 3600 else TruncMinute
    rows = (
        items.filter(at__gte=datetime.fromtimestamp(start, UTC), at__lte=now)
        .annotate(slot=group("at"))
        .values("slot")
        .annotate(
            total=Count("pk"),
            alerts=Count("pk", filter=ATTENTION),
            logins=Count("pk", filter=Q(op="login")),
            denied=Count("pk", filter=Q(outcome="denied")),
        )
    )
    for row in rows:
        index = (int(row["slot"].timestamp()) - start) // span
        for key in ("total", "alerts", "logins", "denied"):
            buckets[index][key] = row[key]
    return {"series": buckets, "start": start * 1000, "end": int(now.timestamp()) * 1000}


def stream(request):
    allowed = sites_for(request.user)
    site = request.GET.get("site")
    items = Event.objects.filter(site__in=allowed)
    if site:
        ensure(site in allowed, "У вас нет прав на этот сайт", 403)
        items = items.filter(site=site)
    window = request.GET.get("window")
    overview = trends(items, window) if window else {}
    scope = request.GET.get("scope", "")
    if scope == "alerts":
        items = items.filter(ATTENTION)
    subject = request.GET.get("subject")
    if subject:
        items = items.filter(subject=wire.as_id(subject))
    before = request.GET.get("before")
    if before:
        items = items.filter(pk__lt=int(before))
    rows = list(items.order_by("-id")[:101])
    return {
        **overview,
        "events": [brief(e) for e in rows[:100]],
        "next": rows[99].pk if len(rows) > 100 else None,
    }


def status(site):
    published = collector.current(site)
    versions = Policy.objects.filter(site=site).order_by("-version")
    heartbeat = Setting.objects.filter(pk="peer:" + site).first()
    peer = heartbeat.data if heartbeat else {}
    replies = Termination.objects.filter(site=site).order_by("-created")
    return {
        "site": site,
        "current": published.version,
        "active": peer.get("version", 0),
        "heartbeat": heartbeat.updated if heartbeat else None,
        "connected": bool(heartbeat and heartbeat.updated > timezone.now() - timedelta(seconds=18)),
        "queue": peer.get("queue"),
        "lost": peer.get("lost"),
        "sessions": peer.get("sessions", []),
        "count": peer.get("count", 0),
        "policies": list(versions.values("version", "created", "rules")[:30]),
        "paused": collector.is_paused(site),
        "stops": list(replies.values("sid", "created", "confirmed")[:100]),
    }


def state(request):
    user = request.user
    allowed = sites_for(user)
    audit = Trail.objects.all()
    if not user.is_superuser:
        audit = audit.filter(Q(site__in=allowed) | Q(actor=user.username, site=""))
    data = {
        "sites": [status(s) for s in allowed],
        "audit": list(
            audit.order_by("-at").values("at", "verb", "actor", "ref", "site", "note")[:120]
        ),
    }
    if user.is_superuser:
        operators = User.objects.select_related("identity").filter(
            is_staff=True, is_superuser=False
        )
        data["operators"] = [
            {
                "username": o.username,
                "sites": o.identity.extra.get("sites", []),
                "active": o.is_active,
                "otp": bool(o.identity.otp),
                "last": o.last_login,
            }
            for o in operators
        ]
    return data


def log(request, verb, site="", ref="", note=""):
    Trail.objects.create(actor=request.user.username, verb=verb, site=site, ref=ref, note=note)


def operators(request, data):
    ensure(request.user.is_superuser, "Только администратор", 403)
    name = identity.name(data["username"])
    if data["kind"] == "add":
        sites = data["sites"]
        ensure(type(sites) is list and sites and set(sites) <= set(rules.SITES))
        ensure(
            not settings.PUBLIC, "На сервере настройте второй фактор через команду provision", 403
        )
        user = identity.create(name, identity.strong(data["password"]), extra={"sites": sites})
        user.is_staff = True
        user.save(update_fields=["is_staff"])
        log(request, "operator_created", ref=name, note=", ".join(sites))
        return {"message": "Оператор создан"}
    ensure(data["kind"] == "toggle" and type(data["active"]) is bool)
    obj = (
        User.objects.select_for_update()
        .filter(username=name, is_staff=True, is_superuser=False)
        .first()
    )
    ensure(obj, "Оператор не найден", 404)
    obj.is_active = data["active"]
    obj.save(update_fields=["is_active"])
    if not obj.is_active:
        Access.objects.filter(user=obj, revoked=None).update(revoked=timezone.now())
    log(request, "operator_enabled" if obj.is_active else "operator_disabled", ref=name)
    return {"message": "Доступ обновлён"}


def publish(request, site, data):
    base = collector.current(site)
    ensure(data["base"] == base.version, "Настройки уже изменились. Обновите страницу.", 409)
    reason = text(data["reason"], 300).strip()
    ensure(reason, "Укажите причину изменения")
    if "restore" in data:
        prior = Policy.objects.filter(site=site, version=data["restore"]).first()
        ensure(prior, "Версия не найдена", 404)
        chosen = prior.rules
        reason = f"Восстановление v{prior.version}. " + reason
    else:
        chosen = rules.validate(data["rules"])
    ensure(chosen != base.rules, "В правилах нет изменений")
    try:
        version = Policy.objects.create(site=site, version=base.version + 1, rules=chosen)
    except IntegrityError as exc:
        raise Problem("Другая версия уже сохранена. Обновите страницу.", 409) from exc
    log(request, "publish", site, str(version.version), reason)
    return {"message": f"Версия {version.version} сохранена. Ожидаем подтверждение сайта."}


def command(request, action, data):
    allowed = sites_for(request.user)
    with transaction.atomic():
        identity.recheck(request)
        if action == "operator":
            return operators(request, data)
        site = data.get("site")
        ensure(site in allowed, "У вас нет прав на этот сайт", 403)
        if action == "policy":
            return publish(request, site, data)
        if action == "pause":
            ensure(
                not settings.PUBLIC and request.user.is_superuser, "Только автономный стенд", 403
            )
            ensure(type(data["paused"]) is bool)
            bridge.put("pause:" + site, time.time() + 600 if data["paused"] else 0)
            log(request, "pause" if data["paused"] else "resume", site)
            return {
                "message": "Учебная пауза до 10 минут"
                if data["paused"]
                else "Приём событий возобновлён"
            }
        if action == "stop":
            sid = wire.as_id(data["sid"])
            snapshot = bridge.read("peer:" + site, {}).get("sessions", [])
            ensure(
                any(s["sid"] == sid for s in snapshot)
                or Event.objects.filter(site=site, sid=sid).exists(),
                "Сеанс не найден",
                404,
            )
            _, created = Termination.objects.get_or_create(site=site, sid=sid)
            if created:
                log(request, "stop", site, sid)
            return {
                "message": "Запрос передан в очередь сайта"
                if created
                else "Завершение уже запрошено"
            }
        if action == "review":
            value = data["review"]
            ensure(value in ("new", "working", "cleared", "confirmed"))
            note = text(data.get("note", ""), 360, 0).strip()
            event = (
                Event.objects.select_for_update()
                .filter(site=site, eid=wire.as_id(data["eid"]))
                .first()
            )
            ensure(event, "Событие не найдено", 404)
            ensure(event.reviewed == data["base"], "Статус изменился. Обновите журнал.", 409)
            event.reviewed = value
            if value == "confirmed":
                Event.objects.filter(site=site, sid=event.sid).update(trusted=False)
                event.trusted = False
            elif (
                value == "cleared"
                and event.outcome in ("ok", "verified")
                and not event.fallback
                and event.label != "unknown"
            ):
                event.trusted = True
            event.save(update_fields=["reviewed", "trusted"])
            log(request, "review_" + value, site, str(event.eid), note)
            return {"message": "Результат проверки записан"}
    raise Problem("Команда не найдена", 404)
