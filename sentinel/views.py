from django.conf import settings
from django.http import JsonResponse
from django.middleware.csrf import get_token

from . import control, gate, identity, pilot, research, sites, wire
from .identity import Problem, ensure


def commands(request, action, data):
    if action == "pilot":
        return pilot.command(request, data)
    if action == "register":
        return gate.register(request, data)
    if action == "login":
        return gate.login(request, data)
    if action == "enroll":
        return identity.enrollment(request, data)
    if action == "scenario":
        ensure(not settings.PUBLIC and settings.ROLE != "console", "Недоступно", 403)
        ensure(
            not request.access or not request.user.identity.group, "Для участников недоступно.", 403
        )
        ensure(data.get("name") in ("", "home", "travel", "mobile", "roaming"))
        request.session["scenario"] = data["name"]
        return {"message": "Условия демонстрации обновлены"}
    ensure(request.access, "Войдите в систему", 401)
    if action == "research":
        return research.command(request, data)
    if action == "logout":
        return gate.logout(request)
    if action == "activate":
        return identity.add_factor(request, data)
    if action in ("operator", "policy", "pause", "stop", "review"):
        return control.command(request, action, data)
    return sites.command(request, action, data)


def api(request, action):
    try:
        identity.session(request, False)
        if action == "pilot-stats" and request.method == "GET":
            from . import pilot_stats

            ensure(request.access, "Войдите в систему", 401)
            return JsonResponse(pilot_stats.overview(request))
        if action == "pilot" and request.method == "GET":
            return JsonResponse(pilot.overview(request))
        if action == "state" and request.method == "GET":
            info = identity.describe(request)
            if settings.ROLE != "console":
                from .bridge import cached

                info["policy"] = (cached() or {}).get("version")
            info["scenario"] = request.session.get("scenario", "")
            return JsonResponse(info)
        if action in ("lab", "export") and request.method == "GET":
            ensure(request.access, "Войдите в систему", 401)
            if action == "lab":
                return JsonResponse(research.overview(request))
            return research.export(request)
        if action == "account" and request.method == "GET":
            ensure(request.access, "Войдите в систему", 401)
            account = sites.base(request)
            if request.user.identity.group:
                account["recent"] = []
            return JsonResponse(account)
        if action == "events" and request.method == "GET":
            ensure(request.access, "Войдите в систему", 401)
            return JsonResponse(control.stream(request))
        if action == "control" and request.method == "GET":
            ensure(request.access, "Войдите в систему", 401)
            return JsonResponse(control.state(request))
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
