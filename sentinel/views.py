from django.conf import settings
from django.http import JsonResponse
from django.middleware.csrf import get_token

from . import gate, identity, sites, wire
from .identity import Problem, ensure
from .models import Event


def sites_for(user):
    ensure(settings.ROLE == "console" and user.is_staff, "Доступ закрыт", 403)
    from .rules import SITES

    if user.is_superuser:
        return SITES
    return tuple(s for s in SITES if s in user.identity.extra.get("sites", []))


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
        "context": {
            k: e.observation[k]
            for k in ("os", "browser", "device", "region", "simulated", "group", "failures")
        },
    }


def commands(request, action, data):
    if action == "register":
        return gate.register(request, data)
    if action == "login":
        return gate.login(request, data)
    if action == "enroll":
        return identity.enrollment(request, data)
    if action == "scenario":
        ensure(not settings.PUBLIC and settings.ROLE != "console", "Недоступно", 403)
        ensure(data.get("name") in ("", "home", "travel", "mobile", "roaming"))
        request.session["scenario"] = data["name"]
        return {"message": "Условия демонстрации обновлены"}
    ensure(request.access, "Войдите в систему", 401)
    if action == "logout":
        return gate.logout(request)
    if action == "activate":
        return identity.add_factor(request, data)
    return sites.command(request, action, data)


def api(request, action):
    try:
        identity.session(request, False)
        if action == "state" and request.method == "GET":
            info = identity.describe(request)
            if settings.ROLE != "console":
                from .bridge import cached

                info["policy"] = (cached() or {}).get("version")
            info["scenario"] = request.session.get("scenario", "")
            return JsonResponse(info)
        if action == "account" and request.method == "GET":
            ensure(request.access, "Войдите в систему", 401)
            return JsonResponse(sites.base(request))
        if action == "events" and request.method == "GET":
            ensure(request.access, "Войдите в систему", 401)
            allowed = sites_for(request.user)
            events = Event.objects.filter(site__in=allowed).order_by("-at")[:100]
            return JsonResponse({"events": [brief(e) for e in events]})
        ensure(request.method == "POST", "Метод недоступен", 405)
        data = wire.decode(request.body)
        result = commands(request, action, data)
        return JsonResponse(
            {**result, "csrf": get_token(request)}, status=result.pop("status", 200)
        )
    except Problem as exc:
        return JsonResponse({**exc.payload, "csrf": get_token(request)}, status=exc.status)
    except ValueError, TypeError, KeyError, OverflowError:
        return JsonResponse({"error": "Проверьте формат и значения полей."}, status=400)
