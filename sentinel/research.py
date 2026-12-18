"""Owner-only synthetic experiments and read-only scoring of real observations."""

import gzip
import hashlib
import secrets
import time
import zlib
from datetime import timedelta
from functools import lru_cache

from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.http import HttpResponse

from . import identity, lab, wire
from .identity import Problem, ensure
from .models import Research, Setting, Trail
from .revision import revision

LEASE_SECONDS = 600
LIMIT = 10


def owner(request, *, check_session=False):
    ensure(
        settings.ROLE == "console"
        and request.access
        and request.user.is_staff
        and request.user.is_active
        and request.user.is_superuser,
        "Эксперименты доступны администратору кабинета.",
        403,
    )
    if check_session:
        identity.recheck(request)
        ensure(
            User.objects.filter(
                pk=request.user.pk, is_staff=True, is_active=True, is_superuser=True
            ).exists(),
            "Доступ изменился",
            403,
        )


def independent_pass(result):
    return bool(
        result.get("protocol") == 2
        and result.get("recounted") is True
        and result.get("selected", {}).get("eligible") is True
        and result.get("admission", {}).get("passed") is True
    )


def summary(row):
    # The per-pair audit data lives in the export, not in every dashboard refresh.
    result = row.result
    if "admission" in result:
        result = {
            **result,
            "admission": {k: v for k, v in result["admission"].items() if k != "records"},
        }
    if "tuning" in result:
        result = {
            **result,
            "tuning": {
                key: {k: v for k, v in data.items() if k != "counts"}
                for key, data in result["tuning"].items()
            },
        }
    return {
        "id": row.pk,
        "created": row.created,
        "active": row.active,
        "seed": row.seed,
        "permission": independent_pass(result),
        "result": result,
    }


def overview(request):
    owner(request)
    rows = Research.objects.defer("artifact", "journal").order_by("-active", "-pk")[:LIMIT]
    task = Setting.objects.filter(pk="lab:lease").first()
    return {
        "runs": [summary(r) for r in rows],
        "revision": revision(),
        "running": bool(task and task.data.get("until", 0) > time.time()),
    }


def checksum(content):
    return hashlib.sha256(content).hexdigest()


def log(request, verb, row):
    Trail.objects.create(
        verb=verb,
        actor=request.user.username,
        ref=str(row.pk),
        note=f"Опыт {row.result['protocol']}, зерно {row.seed}, {row.model_digest[:12]}",
    )


def start(request, data):
    protocol = data.get("protocol")
    wire.number(protocol, 1, 2)
    seed = data.get("seed")
    wire.number(seed, 0, 2**31 - 1)
    token = secrets.token_hex(18)
    with transaction.atomic():
        owner(request, check_session=True)
        task, _ = Setting.objects.select_for_update().get_or_create(name="lab:lease")
        ensure(
            task.data.get("until", 0) <= time.time(),
            "Расчёт уже запущен. Обновите список позже.",
            409,
        )
        identity.throttle("lab:" + str(request.user.pk), 8, 300)
        task.data = {"token": token, "until": time.time() + LEASE_SECONDS}
        task.save()
    try:
        # Keep training and compression outside any transaction. Sign-ins must remain available.
        source = revision()
        run = lab.run if protocol == 1 else lab.run_v2
        result, artifact, rows = run(seed=seed, revision=source)
        model_digest = checksum(wire.encode(artifact))
        ensure(
            result.get("recounted") is True
            and result["protocol"] == protocol
            and result["seed"] == seed
            and result["model_sha256"] == model_digest,
            "Сверка эксперимента не прошла. Результат не сохранён.",
            422,
        )
        encoded = wire.encode({"result": result, "rows": rows})
        digest = checksum(encoded)
        journal = gzip.compress(encoded, compresslevel=2, mtime=0)
        with transaction.atomic():
            owner(request, check_session=True)
            task = Setting.objects.select_for_update().get(pk="lab:lease")
            ensure(
                task.data.get("token") == token and task.data.get("until", 0) > time.time(),
                "Срок расчёта истёк.",
                409,
            )
            row = Research.objects.create(
                result=result,
                seed=seed,
                artifact=artifact,
                model_digest=model_digest,
                journal=journal,
                journal_digest=digest,
            )
            log(request, "experiment", row)
        return {"message": "Расчёт и независимая сверка завершены", "run": row.pk}
    except (ValueError, TypeError, KeyError, ArithmeticError, ImportError) as exc:
        raise Problem(
            "Не удалось воспроизвести расчёт. Проверьте версию и зависимости.", 422
        ) from exc
    finally:
        Setting.objects.filter(pk="lab:lease", data__token=token).update(data={})


def require_id(number):
    wire.number(number, 1, 2**63 - 1)
    return number


def load_model(row):
    if (
        not row.model_digest
        or row.result.get("model_sha256") != row.model_digest
        or checksum(wire.encode(row.artifact)) != row.model_digest
    ):
        raise ValueError("Изменились деревья модели")
    return row.artifact


def command(request, data):
    owner(request)
    kind = data.get("kind")
    if kind == "run":
        return start(request, data)
    ensure(kind in ("observe", "disable"))
    number = require_id(data.get("run"))
    with transaction.atomic():
        owner(request, check_session=True)
        Setting.objects.select_for_update().get_or_create(name="lab:switch")
        row = Research.objects.select_for_update().defer("journal").filter(pk=number).first()
        ensure(row, "Опыт не найден.", 404)
        if kind == "observe":
            from .pilot import compatible

            ensure(
                compatible(row.model_digest),
                "Сначала завершите действующий набор участников.",
                409,
            )
            ensure(
                row.result.get("recounted") is True
                and row.result.get("model_sha256") == row.model_digest,
                "Сначала нужен проверенный расчёт.",
                409,
            )
            try:
                load_model(row)
            except ValueError as exc:
                raise Problem("Контрольная сумма модели не совпала.", 409) from exc
            Research.objects.filter(active=True).update(active=False)
            row.active = True
        else:
            ensure(row.active, "Эта модель уже отключена.", 409)
            row.active = False
        row.save(update_fields=["active"])
        log(request, "observe_model" if row.active else "disable_model", row)
    return {
        "message": "Модель наблюдает за входами и чтениями"
        if row.active
        else "Наблюдение отключено"
    }


def export(request):
    owner(request)
    value = request.GET.get("run", "")
    ensure(value.isascii() and value.isdigit() and len(value) <= 19)
    number = require_id(int(value))
    kind = request.GET.get("format")
    ensure(kind in ("summary", "log", "model"))
    row = Research.objects.filter(pk=number).first()
    ensure(row, "Опыт не найден.", 404)
    try:
        if kind == "log":
            body = gzip.decompress(bytes(row.journal))
            ensure(
                checksum(body) == row.journal_digest, "Контрольная сумма журнала не совпала.", 409
            )
        elif kind == "model":
            body = wire.encode(load_model(row))
        else:
            body = wire.encode(row.result)
    except (ValueError, EOFError, OSError, zlib.error) as exc:
        raise Problem("Архив не прошёл проверку целостности.", 409) from exc
    response = HttpResponse(body, content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="abm-{number}-{kind}.json"'
    response["X-Content-SHA256"] = checksum(body)
    return response


@lru_cache(maxsize=3)
def frozen(number, digest):
    row = Research.objects.only("artifact", "model_digest", "result").get(
        pk=number, model_digest=digest
    )
    return load_model(row)


def compare(event, earlier, at, model_id=None):
    if event["op"] not in ("login", "read") or not event["valid"]:
        return None
    selected = (
        Research.objects.filter(active=True)
        if model_id is None
        else Research.objects.filter(pk=model_id)
    )
    row = selected.values_list("pk", "model_digest").first()
    if not row:
        return None
    number, digest = row
    try:
        artifact = frozen(number, digest)
        earlier = earlier.filter(at__gte=at - timedelta(days=30))
        previous = None
        if event["op"] == "read":
            observations = earlier.filter(sid=event["sid"]).order_by("-at", "-pk")
            previous = observations.values_list("observation", flat=True).first()
            if previous and previous["op"] != "login":
                entry = (
                    observations.filter(op="login").values_list("observation", flat=True).first()
                )
                if entry:
                    previous = {**previous, "entry": entry}
        source = list(
            earlier.filter(trusted=True)
            .exclude(sid=event["sid"])
            .order_by("-at", "-pk")
            .values_list("observation", flat=True)[:60]
        )
        output = lab.predict(artifact, event, source, previous)
        return {"run": number, "digest": digest[:12], "status": "ok", **output}
    except (
        ValueError,
        ArithmeticError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        Research.DoesNotExist,
    ):
        # A damaged optional observer must never grant or deny access.
        return {"run": number, "status": "unavailable"}
