"""A proof authorizes at most one exact operation on one site and session."""

import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib import auth
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac

from . import bridge, wire
from .identity import (
    Problem,
    attach,
    create,
    enroll_seed,
    ensure,
    name,
    recheck,
    strong,
    text,
    throttle,
    verify_otp,
)
from .models import Access, Intent, Profile, Rate, Setting, Trail
from .pilot.lifecycle import allowed


def register(request, data):
    ensure(not request.access, "Сначала выйдите из аккаунта", 409)
    throttle("new:" + request.META["REMOTE_ADDR"], 12)
    owner = settings.ROLE == "console"
    username = name(data.get("username"))
    password = strong(data.get("password"))
    ensure(not settings.PUBLIC, "Регистрация закрыта", 403)
    fields = enroll_seed(request, username, data["otp"]) if data.get("otp") else {}
    if settings.ROLE == "office":
        fields["extra"] = {
            "role": "member" if Profile.objects.filter(group="").exists() else "editor"
        }
    user = create(username, password, owner=owner, **fields)
    request.session.pop("enroll", None)
    if owner:
        attach(request, user, uuid.uuid4(), bridge.fingerprint(request))
        Trail.objects.create(verb="setup", actor=username)
    return {"message": "Аккаунт создан", "open": owner}


def get_fp(request, *, ordinary_login=False):
    return bridge.fingerprint(
        request, request.session.get("scenario", ""), ordinary_login=ordinary_login
    )


def login(request, data):
    ensure(not request.access, "Уже выполнен вход", 409)
    username = name(data.get("username"))
    password = text(data.get("password"), 128)
    throttle("ip:" + request.META["REMOTE_ADDR"], 90)
    attempts = throttle("user:" + username, 12)
    user = auth.authenticate(request, username=username, password=password)
    if not user:
        if settings.ROLE != "console":
            p = Profile.objects.filter(user__username=username).first()
            if p and not allowed(p):
                raise Problem("Проверьте логин и пароль", 401)
            if p or not settings.PUBLIC:
                subject = (
                    p.subject if p else uuid.UUID(bridge.digest("unknown", username), version=4)
                )
                ticket = bridge.decide(
                    bridge.fingerprint(request) if p and p.group else get_fp(request),
                    subject,
                    uuid.uuid4(),
                    "login",
                    valid=False,
                    failures=attempts,
                    group=p.group if p else "",
                )
                bridge.finish(ticket, "rejected")
        raise Problem("Проверьте логин и пароль", 401)
    if settings.ROLE == "console":
        ensure(user.is_staff, "Доступ закрыт", 403)
        if settings.PUBLIC or user.identity.otp:
            if not verify_otp(user.identity, data.get("otp")):
                raise Problem("Введите новый код аутентификатора", 401, second=True)
        attach(request, user, uuid.uuid4(), get_fp(request))
        Trail.objects.create(verb="login", actor=username)
        result = {"message": "Вход выполнен"}
    else:
        ensure(allowed(user.identity), "Приём данных завершён. Вы можете отозвать согласие.", 403)
        if user.identity.group:
            request.session.pop("scenario", None)

        def start(ticket, profile):
            attach(request, user, ticket["event"]["sid"], get_fp(request))
            return {"message": "Вход выполнен"}

        result = protected(request, data, "login", start, user, attempts - 1)
    if request.access:
        Rate.objects.filter(token=bridge.digest("frequency", "user:" + username)).delete()
    return result


def locked_user(user):
    locked = User.objects.select_for_update().filter(pk=user.pk).first()
    ensure(
        locked and locked.is_active and locked.password == user.password,
        "Учётные данные изменились",
        403,
    )
    profile = Profile.objects.select_for_update().get(user=locked)
    ensure(allowed(profile), "Участие завершено.", 403)
    return profile


def protected(request, data, op, perform, user=None, failures=0):
    """Only call after validating input and ordinary authorization."""
    user = user or request.user
    p = user.identity
    uid = wire.as_id(data.get("id"))
    if data.get("otp"):
        throttle("proof:" + str(user.pk), 15)
    client = request.session.setdefault("client", secrets.token_hex(16))
    # Resolve a region only after the password check, never for a study participant.
    study = p.group or p.participant or p.confirmed_at or p.extra.get("consent_version")
    fingerprint = get_fp(request, ordinary_login=op == "login" and not study)
    body = {k: v for k, v in data.items() if k != "otp"}
    raw = wire.encode(
        [
            client,
            request.path,
            op,
            body,
            user.password,
            fingerprint,
            str(request.access.sid) if request.access else "",
        ]
    )
    tag = salted_hmac("abm.intent", raw, algorithm="sha256").hexdigest()
    existing = Intent.objects.filter(pk=uid, user=user).first()
    if not existing:
        sid = request.access.sid if request.access else uuid.uuid4()
        ticket = bridge.decide(fingerprint, p.subject, sid, op, failures=failures, group=p.group)
    with transaction.atomic():
        profile = locked_user(user)
        if request.access:
            recheck(request)
        if existing:
            intent = Intent.objects.select_for_update().get(pk=uid, user=user)
        else:
            intent, _ = Intent.objects.select_for_update().get_or_create(
                key=uid,
                defaults={
                    "binding": tag,
                    "user": user,
                    "ticket": ticket,
                    "expires": timezone.now() + timedelta(seconds=150),
                },
            )
        ensure(
            intent.user_id == user.pk and secrets.compare_digest(intent.binding, tag),
            "Команда или условия изменились. Повторите действие заново.",
            409,
        )
        ensure(intent.status == "open", "Операция уже обработана", 409)
        ticket = intent.ticket
        action = ticket["actual"]
        sid = ticket["event"]["sid"]
        if intent.expires <= timezone.now() or Setting.objects.filter(pk="stop:" + sid).exists():
            return reject(intent, "expired", "Подтверждение больше не действует")
        if action == "deny":
            return reject(intent, "denied", "Операция временно запрещена правилами защиты")
        if op == "password" and profile.otp and action != "challenge":
            ticket["actual"] = action = "challenge"
            intent.ticket = ticket
            intent.save(update_fields=["ticket"])
        if action == "challenge":
            if not profile.otp:
                return reject(
                    intent, "denied", "Для операции нужен заранее подключённый аутентификатор"
                )
            if not verify_otp(profile, data.get("otp")):
                if not existing:
                    bridge.finish(ticket, "waiting")
                if data.get("otp"):
                    intent.tries += 1
                    intent.save(update_fields=["tries"])
                if intent.tries >= 4:
                    return reject(intent, "denied", "Лимит попыток исчерпан")
                msg = (
                    "Введите код из приложения-аутентификатора"
                    if not data.get("otp")
                    else "Нужен новый действующий код"
                )
                return reply(ticket, {"challenge": True, "message": msg})
        try:
            with transaction.atomic():
                result = perform(ticket, profile)
        except Problem as exc:
            reject(intent, "forbidden", exc.payload["error"])
            return {**exc.payload, "status": exc.status}
        intent.status = "done"
        intent.save(update_fields=["status"])
        bridge.finish(ticket, "verified" if action == "challenge" else "ok")
        return reply(ticket, result if profile.group else {**result, "decision": action})


def reply(ticket, result):
    if ticket["event"].get("group"):
        return result
    return {**result, "fallback": ticket["fallback"]}


def reject(intent, outcome, message):
    intent.status = "denied"
    intent.save(update_fields=["status"])
    bridge.finish(intent.ticket, outcome)
    return reply(intent.ticket, {"error": message, "status": 403})


def logout(request):
    sid = request.access.sid
    p = request.user.identity
    fp = get_fp(request)
    Access.objects.filter(pk=sid).update(revoked=timezone.now())
    auth.logout(request)
    request.access = None
    if settings.ROLE != "console":
        bridge.finish(bridge.decide(fp, p.subject, sid, "logout", group=p.group), "closed")
    else:
        Trail.objects.create(verb="logout", actor=p.user.username)
    return {"message": "Сеанс завершён"}
