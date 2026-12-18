"""Site-local enrollment, blind feedback and durable withdrawal delivery."""

import hashlib
import re
import time
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib import auth
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .. import bridge, identity, wire
from ..identity import Problem, ensure
from ..models import Access, Delivery, PilotEntry, PilotRemoval, Profile, Rate, Setting, Trail
from .lifecycle import GATE, LABELS, LIFETIME, SOURCES, VERSION, allowed, available, configured


def token(code):
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def call(kind, **fields):
    # Retries have a fresh nonce but the same subject, event and revision.
    return bridge.call("pilot", {"kind": kind, "nonce": str(uuid4()), **fields})


def status(opened, end):
    bridge.put(GATE, {"open": opened, "end": end})


def join(request, data):
    ensure(not request.access, "Сначала выйдите из аккаунта.", 409)
    ensure(available(), "Набор закрыт. Проверьте срок и доступность кабинета.", 403)
    ensure(
        data.get("consent") is True and data.get("version") == VERSION,
        "Для участия требуется явное согласие с действующими условиями.",
        403,
    )
    identity.throttle("pilot-join:" + request.META["REMOTE_ADDR"], 12)
    username = identity.name(data.get("username"))
    password = identity.strong(data.get("password"))
    code = identity.text(data.get("code"), 64).strip()
    ensure(re.fullmatch(r"[a-zA-Z0-9_-]{32}", code), "Проверьте код приглашения.")
    ensure(not settings.PUBLIC or data.get("otp"), "Подключите приложение-аутентификатор.", 403)
    fields = identity.enroll_seed(request, username, data["otp"]) if data.get("otp") else {}
    key = token(code)
    # A timeout after a committed claim must not strand the code. A second attempt
    # with the same alias on this site obtains the same independent pseudonym.
    pseudonym = salted_hmac(
        "pilot-subject", f"{settings.ROLE}:{key}:{username}", algorithm="sha256"
    ).digest()
    subject = str(UUID(bytes=pseudonym[:16], version=4))
    with transaction.atomic():
        # Never recover a lost claim response after a local withdrawal, even before its ACK.
        ensure(
            not PilotRemoval.objects.filter(site=settings.ROLE, subject=subject).exists(),
            "Приглашение уже отозвано.",
            409,
        )
        # Check credentials, uniqueness and OTP locally before consuming the invitation.
        user = identity.create(username, password, subject=subject, **fields)
        try:
            result = call(
                "claim", token=key, subject=subject, version=VERSION, end=settings.PILOT_END
            )
            ensure(
                result != {"accepted": False},
                "Проверьте код. Возможно, он уже использован на этом сайте или истёк.",
                409,
            )
            wire.exact(result, "subject", "group", "version", "end", "retire")
            wire.require(result["subject"] == subject and result["group"] in ("A", "B"))
            wire.require(result["version"] == VERSION and result["end"] == settings.PILOT_END)
            now = int(time.time())
            wire.number(result["retire"], now + 1, now + int(LIFETIME.total_seconds()) + 60)
            ensure(result["end"] > now, "Срок участия истёк.", 403)
        except (bridge.Unavailable, ValueError, TypeError, KeyError) as exc:
            raise Problem(
                "Не удалось подтвердить приглашение. Повторите с тем же логином.", 503
            ) from exc
        profile = user.identity
        profile.group = result["group"]
        profile.participant = bridge.digest("pilot", subject)
        profile.confirmed_at = timezone.now()
        profile.extra = {
            "consent_version": VERSION,
            "pilot_end": result["end"],
            "pilot_public": settings.PUBLIC,
            "retire": result["retire"],
            "role": "member",
        }
        profile.save(update_fields=["group", "participant", "confirmed_at", "extra"])
        status(True, result["end"])
    request.session.pop("enroll", None)
    request.session.pop("scenario", None)
    return {"message": "Участие подтверждено. Войдите в учебный аккаунт.", "open": False}


def record(event):
    """Called inside the local receipt transaction. Do not recreate erased history."""
    if not event.get("group"):
        return True
    profile = Profile.objects.filter(subject=event["subject"], group=event["group"]).first()
    if not profile:
        return False
    if event["op"] in ("login", "read"):
        PilotEntry.objects.get_or_create(
            eid=event["eid"],
            defaults={
                "profile": profile,
                "at": datetime.fromisoformat(event["at"]),
                "op": event["op"],
            },
        )
    return True


def overview(profile):
    rows = PilotEntry.objects.filter(profile=profile)
    return {
        "active": True,
        "pending": rows.filter(pending=True).count(),
        "events": list(rows.order_by("-at").values("eid", "at", "op", "label", "source")[:100]),
    }


def label(request, data):
    ensure(request.access and request.user.identity.group, "Нужен аккаунт участника.", 403)
    eid = wire.as_id(data["eid"])
    ensure(data["label"] in LABELS and data["source"] in SOURCES)
    with transaction.atomic():
        identity.recheck(request)
        row = (
            PilotEntry.objects.select_for_update()
            .filter(eid=eid, profile=request.user.identity)
            .first()
        )
        ensure(row, "Событие отсутствует.", 404)
        if row.label != data["label"] or row.source != data["source"]:
            row.label, row.source = data["label"], data["source"]
            row.revision += 1
            row.attempts = 0
            row.pending = True
            row.retry = timezone.now()
            row.save()
    if row.pending:
        send_label(row)
    pending = PilotEntry.objects.filter(pk=eid, pending=True).exists()
    return {
        "message": "Отметка сохранена на сайте." if pending else "Отметка подтверждена.",
        "pending": pending,
    }


def _delay(item, records):
    records.update(
        attempts=item.attempts + 1,
        retry=timezone.now() + timedelta(seconds=min(60, 2 ** min(6, item.attempts))),
    )


def send_label(item):
    records = PilotEntry.objects.filter(pk=item.pk, revision=item.revision, pending=True)
    try:
        result = call(
            "label",
            subject=str(item.profile.subject),
            eid=str(item.eid),
            label=item.label,
            source=item.source,
            revision=item.revision,
        )
        if result.get("received") is not True:
            raise bridge.Unavailable
    except bridge.Unavailable, Profile.DoesNotExist:
        _delay(item, records)
        return False
    records.update(pending=False)
    return True


def acknowledge(item):
    try:
        result = call("withdraw", subject=str(item.subject))
        if result.get("received") is not True:
            raise bridge.Unavailable
    except bridge.Unavailable:
        _delay(item, PilotRemoval.objects.filter(pk=item.pk))
        return True
    PilotRemoval.objects.filter(pk=item.pk).delete()
    return result.get("pending") is not False


@transaction.atomic
def erase(subject):
    """Erase the account and persist the outbound request in the same commit."""
    user = (
        User.objects.select_for_update()
        .filter(identity__subject=subject, identity__group__in=("A", "B"))
        .first()
    )
    if user:
        sessions = {
            str(sid) for sid in Access.objects.filter(user=user).values_list("sid", flat=True)
        }
        alias = bridge.digest("enrollment", user.username)
        keys = []
        for saved in Session.objects.iterator(chunk_size=200):
            state = saved.get_decoded()
            enrollment = state.get("enroll") or {}
            if (
                state.get("_auth_user_id") == str(user.pk)
                or state.get("access") in sessions
                or enrollment.get("alias") == alias
                or enrollment.get("username") == user.username
            ):
                keys.append(saved.pk)
        if keys:
            Session.objects.filter(pk__in=keys).delete()
        Rate.objects.filter(
            token__in=[
                bridge.digest("frequency", prefix + suffix)
                for prefix, suffix in (
                    ("user:", user.username),
                    ("proof:", str(user.pk)),
                    ("password:", str(user.pk)),
                    ("activate:", str(user.pk)),
                    ("pilot-withdraw:", user.username),
                )
            ]
        ).delete()
        Setting.objects.filter(pk__in=["stop:" + sid for sid in sessions]).delete()
        closed = Setting.objects.select_for_update().filter(pk="closed").first()
        if closed:
            closed.data = [sid for sid in closed.data if sid not in sessions]
            closed.save()
        Trail.objects.filter(actor=str(subject)).delete()
        Delivery.objects.filter(subject=subject).delete()
        user.delete()
    item, _ = PilotRemoval.objects.get_or_create(site=settings.ROLE, subject=subject)
    return item


def withdraw(request, data):
    ensure(data.get("confirm") is True, "Подтвердите удаление учебных аккаунтов.")
    if request.access:
        profile = request.user.identity
        ensure(profile.group, "Для обычного аккаунта отзыв недоступен.", 403)
        with transaction.atomic():
            # Lock user before session, matching the protected-operation lock order.
            ensure(
                User.objects.select_for_update().filter(pk=request.user.pk).exists(),
                "Войдите снова.",
                401,
            )
            identity.recheck(request)
            auth.logout(request)
            request.access = None
            item = erase(profile.subject)
    else:
        # A stopped study no longer permits sign-in. Withdrawal must remain possible.
        identity.throttle("pilot-withdraw-ip:" + request.META["REMOTE_ADDR"], 30)
        username = identity.name(data.get("username"))
        identity.throttle("pilot-withdraw:" + username, 10)
        user = auth.authenticate(
            request, username=username, password=identity.text(data.get("password"), 128)
        )
        ensure(user and user.identity.group, "Проверьте данные учебного аккаунта.", 403)
        profile = user.identity
        if profile.otp or settings.PUBLIC:
            ensure(
                identity.verify_otp(profile, data.get("otp")),
                "Введите новый код аутентификатора.",
                403,
            )
        item = erase(profile.subject)
    pending = acknowledge(item)
    return {
        "pending": pending,
        "message": "Аккаунт удалён. Ожидается подтверждение остальных узлов."
        if pending
        else "Участие прекращено. Учебные аккаунты удалены.",
    }


def poll():
    participants = Profile.objects.filter(group__in=("A", "B"))
    if not configured() and not participants.exists():
        return
    try:
        reply = call("poll")
        wire.exact(reply, "open", "end", "remove")
        wire.require(type(reply["open"]) is bool)
        wire.number(reply["end"], 0, 253402300799)
        wire.require(type(reply["remove"]) is list and len(reply["remove"]) <= 100)
        subjects = [wire.as_id(s) for s in reply["remove"]]
        status(reply["open"], reply["end"])
        for subject in subjects:
            erase(subject)
    except bridge.Unavailable, ValueError, KeyError, TypeError:
        pass
    if not available():
        Access.objects.filter(user_id__in=participants.values("user_id"), revoked=None).update(
            revoked=timezone.now()
        )


def deliver():
    now = timezone.now()
    # Deletion never competes for a slot in the ordinary event queue.
    for item in PilotRemoval.objects.filter(retry__lte=now).order_by("created")[:10]:
        acknowledge(item)
        if PilotRemoval.objects.filter(pk=item.pk).exists():
            return
    for entry in (
        PilotEntry.objects.select_related("profile")
        .filter(pending=True, retry__lte=now)
        .order_by("retry")[:10]
    ):
        if not send_label(entry):
            break


def cleanup(now):
    participants = Profile.objects.filter(group__in=("A", "B"))
    for profile in participants.iterator():
        if (
            profile.confirmed_at is None
            or profile.confirmed_at <= now - LIFETIME
            or profile.extra.get("retire", 0) <= now.timestamp()
        ):
            erase(profile.subject)
        elif not allowed(profile):
            Access.objects.filter(user=profile.user_id, revoked=None).update(revoked=now)
