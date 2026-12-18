"""Console half of the volunteer protocol. No accounts, passwords or invitation codes."""

import re
import secrets
from datetime import datetime, timedelta
from datetime import timezone as tz
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .. import identity, research, wire
from ..identity import ensure
from ..models import (
    Event,
    PilotEnrollment,
    PilotInvitation,
    PilotLabel,
    PilotRemoval,
    Research,
    Setting,
    Termination,
    Trail,
)
from ..wire import require
from .lifecycle import LABELS, LIFETIME, SOURCES, VERSION, configured


def model_for(site, subject):
    """Resolve the observer pinned at recruitment, never an application's active default."""
    return (
        PilotEnrollment.objects.filter(site=site, subject=subject)
        .values_list("invitation__research_id", flat=True)
        .first()
        or 0
    )


def compatible(digest):
    """Held invitations and existing participants belong to one frozen cohort."""
    return (
        not PilotInvitation.objects.filter(
            Q(retire_at__gt=timezone.now()) | Q(expires__gt=timezone.now())
        )
        .exclude(research__model_digest=digest)
        .exists()
    )


def observer():
    if not configured():
        return None, "Набор закрыт или срок участия истёк."
    row = Research.objects.filter(active=True, seed=8601).defer("journal").first()
    if not (
        row
        and row.result.get("protocol") == 2
        and row.result.get("seed") == 8601
        and row.result.get("recounted") is True
        and row.result.get("model_sha256") == row.model_digest
    ):
        return None, "Включите наблюдение для проверенного опыта 2 с зерном 8601."
    try:
        research.load_model(row)
    except ValueError, TypeError:
        return None, "Контрольная сумма модели не совпала."
    if not compatible(row.model_digest):
        return None, "Верните наблюдатель, закреплённый за текущим набором."
    return row, ""


def overview():
    row, reason = observer()
    invitations = []
    items = PilotInvitation.objects.prefetch_related("enrollments").order_by("-created")[:200]
    now = timezone.now()
    for item in items:
        sites = sorted(r.site for r in item.enrollments.all())
        status = (
            "used"
            if len(sites) == 2
            else ("expired" if now >= item.expires else "started" if sites else "unused")
        )
        invitations.append(
            {
                "id": item.pk,
                "created": item.created,
                "expires": item.expires,
                "status": status,
                "sites": sites,
            }
        )
    return {
        "owner": True,
        "canInvite": row is not None,
        "reason": reason,
        "invitations": invitations,
        "pending": PilotRemoval.objects.count(),
    }


def digest(token):
    return salted_hmac("pilot-invitation", token, algorithm="sha256").hexdigest()


@transaction.atomic
def owner_command(request, data):
    from .participant import token

    research.owner(request, check_session=True)
    identity.throttle("pilot-owner:" + str(request.user.pk), 100)
    if data["kind"] == "revoke":
        code = wire.as_id(data["invitation"])
        item = PilotInvitation.objects.select_for_update().filter(pk=code).first()
        ensure(item, "Приглашение уже отозвано.", 404)
        remove(item)
        return {"message": "Приглашение отозвано.", "pending": PilotRemoval.objects.exists()}
    ensure(data["kind"] == "invite")
    # Serialize with model activation and with other owners issuing invitations.
    Setting.objects.select_for_update().get_or_create(name="lab:switch")
    row, reason = observer()
    ensure(row, reason, 409)
    invitation_id = wire.as_id(data.get("id", str(uuid4())))
    ensure(
        not PilotInvitation.objects.filter(pk=invitation_id).exists(),
        "Для этого запроса код уже показан.",
        409,
    )
    code = secrets.token_urlsafe(24)
    end = datetime.fromtimestamp(settings.PILOT_END, tz.utc)
    item = PilotInvitation.objects.create(
        pk=invitation_id,
        digest=digest(token(code)),
        group=secrets.choice("AB"),
        research=row,
        study_end=settings.PILOT_END,
        public=settings.PUBLIC,
        expires=min(end, timezone.now() + timedelta(hours=48)),
    )
    return {
        "id": item.pk,
        "code": code,
        "expires": item.expires,
        "message": "Сохраните код сейчас. Повторно он не отображается.",
    }


def claim(site, data):
    wire.exact(data, "token", "subject", "version", "end")
    require(configured() and data["version"] == VERSION and data["end"] == settings.PILOT_END)
    require(type(data["token"]) is str and re.fullmatch("[0-9a-f]{64}", data["token"]))
    subject = wire.as_id(data["subject"])
    item = PilotInvitation.objects.select_for_update().filter(digest=digest(data["token"])).first()
    now = timezone.now()
    if not (
        item
        and item.expires > now
        and item.study_end == settings.PILOT_END
        and item.public == settings.PUBLIC
    ):
        return {"accepted": False}
    row, _ = observer()
    require(row is not None and row.model_digest == item.research.model_digest)
    bound = item.enrollments.filter(site=site).first()
    if bound:
        # A lost response can be recovered only for the same site-local subject.
        if str(bound.subject) != subject:
            return {"accepted": False}
    else:
        require(not item.enrollments.filter(subject=subject).exists())
        require(not PilotEnrollment.objects.filter(site=site, subject=subject).exists())
        if item.retire_at is None:
            item.retire_at = now + LIFETIME
            item.save(update_fields=["retire_at"])
        PilotEnrollment.objects.create(
            invitation=item, site=site, subject=subject, confirmed_at=now, version=VERSION
        )
    return {
        "subject": subject,
        "group": item.group,
        "end": item.study_end,
        "retire": int(item.retire_at.timestamp()),
        "version": VERSION,
    }


def validate_event(site, event, at):
    """Check inside the ingest transaction so a concurrent withdrawal wins safely."""
    membership = PilotEnrollment.objects.filter(site=site, subject=event["subject"])
    if not event["group"]:
        require(not membership.exists())
        return
    invitation = locked_invitation(membership)
    require(
        configured()
        and invitation is not None
        and invitation.public == settings.PUBLIC
        and invitation.group == event["group"]
        and event["simulated"] is False
        and event["region"] is None
        and invitation.retire_at > timezone.now()
        and membership.filter(confirmed_at__lte=at + timedelta(seconds=60)).exists()
        and at.timestamp() <= min(invitation.study_end, settings.PILOT_END)
    )


def locked_invitation(membership):
    return (
        PilotInvitation.objects.select_for_update()
        .filter(pk__in=membership.values("invitation_id"))
        .first()
    )


def mark(site, data):
    wire.exact(data, "subject", "eid", "label", "source", "revision")
    subject = wire.as_id(data["subject"])
    eid = wire.as_id(data["eid"])
    require(data["label"] in LABELS and data["source"] in SOURCES)
    wire.number(data["revision"], 1, 2**31 - 1)
    item = locked_invitation(PilotEnrollment.objects.filter(site=site, subject=subject))
    require(item and item.retire_at > timezone.now())
    event = Event.objects.select_for_update().get(
        site=site, subject=subject, eid=eid, op__in=("login", "read")
    )
    previous = PilotLabel.objects.select_for_update().filter(event=event).first()
    if previous and previous.revision >= data["revision"]:
        if previous.revision == data["revision"]:
            require(event.label == data["label"] and previous.source == data["source"])
        return
    PilotLabel.objects.update_or_create(
        event=event, defaults={"source": data["source"], "revision": data["revision"]}
    )
    event.label = data["label"]
    if event.label == "unknown":
        event.trusted = False
    event.save(update_fields=["label", "trusted"])


def remove(item):
    """Called with the invitation locked. Removing both bindings prevents replay."""
    from ..collector import forget

    for binding in item.enrollments.all():
        site, subject = binding.site, str(binding.subject)
        PilotRemoval.objects.get_or_create(site=site, subject=subject)
        peer = Setting.objects.select_for_update().filter(pk="peer:" + site).first()
        if peer:
            rows = peer.data.get("sessions", [])
            sids = [r["sid"] for r in rows if r["subject"] == subject]
            peer.data["sessions"] = [r for r in rows if r["subject"] != subject]
            peer.data["count"] = max(0, peer.data.get("count", 0) - len(sids))
            peer.save(update_fields=["data"])
            Termination.objects.filter(site=site, sid__in=sids).delete()
            Trail.objects.filter(site=site, ref__in=sids).delete()
        forget(site, {"subject": subject})
    item.delete()


def withdraw(site, subject):
    item = locked_invitation(PilotEnrollment.objects.filter(site=site, subject=subject))
    pending = bool(item and item.enrollments.exclude(site=site).exists())
    if item:
        remove(item)
    # A site only sends this after erasing the corresponding local account.
    PilotRemoval.objects.filter(site=site, subject=subject).delete()
    return pending


def filter_sessions(site, sessions, count):
    """Discard a stale snapshot that raced a deletion without storing raw identities."""
    from ..collector import deleted_key

    if not sessions:
        return sessions, count
    names = {deleted_key(site, row["subject"]): row["subject"] for row in sessions}
    removed = {names[n] for n in Setting.objects.filter(pk__in=names).values_list("pk", flat=True)}
    visible = [row for row in sessions if row["subject"] not in removed]
    return visible, count - (len(sessions) - len(visible))


def dispatch(site, data):
    """All messages arrive after authentication by the existing signed service endpoint."""
    kind = data.pop("kind")
    nonce = wire.as_id(data.pop("nonce"))
    _, created = Setting.objects.get_or_create(name=f"pilot:nonce:{site}:{nonce}")
    require(created)
    if kind == "claim":
        return claim(site, data)
    if kind == "poll":
        wire.exact(data)
        subjects = (
            PilotRemoval.objects.filter(site=site)
            .order_by("created")
            .values_list("subject", flat=True)[:100]
        )
        return {
            "open": configured(),
            "end": settings.PILOT_END,
            "remove": [str(s) for s in subjects],
        }
    if kind == "withdraw":
        wire.exact(data, "subject")
        return {"received": True, "pending": withdraw(site, wire.as_id(data["subject"]))}
    elif kind == "label":
        mark(site, data)
    else:
        raise ValueError
    return {"received": True}


def cleanup(now):
    stale = PilotInvitation.objects.filter(
        Q(retire_at__lte=now) | Q(retire_at=None, created__lt=now - LIFETIME)
    )
    for key in list(stale.values_list("pk", flat=True)):
        with transaction.atomic():
            item = stale.select_for_update().filter(pk=key).first()
            if item:
                remove(item)
    Setting.objects.filter(
        name__startswith="pilot:nonce:", updated__lt=now - timedelta(minutes=3)
    ).delete()
