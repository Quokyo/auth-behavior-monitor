"""Opt-in volunteer accounts. Independent from normal site registration."""

from django.conf import settings

from ..identity import ensure
from ..models import PilotRemoval
from . import participant, registry
from .lifecycle import LIFETIME, allowed, configuration
from .registry import compatible, model_for

__all__ = ("allowed", "compatible", "configuration", "model_for")


def overview(request):
    result = {
        **configuration(),
        "active": False,
        "owner": False,
        "invitations": [],
        "events": [],
        "pending": 0,
        "canInvite": False,
        "reason": "",
    }
    if request.access:
        if settings.ROLE == "console" and request.user.is_superuser:
            result.update(registry.overview())
        elif settings.ROLE != "console" and request.user.identity.group:
            result.update(participant.overview(request.user.identity))
    return result


FIELDS = {
    "invite": set(),
    "revoke": {"invitation"},
    "join": {"username", "password", "otp", "code", "version", "consent"},
    "label": {"eid", "label", "source"},
    "withdraw": {"confirm", "username", "password", "otp"},
}


def command(request, data):
    # Reject unexpected fields, including personal details and client-selected variants.
    ensure(data["kind"] in FIELDS and set(data) <= FIELDS[data["kind"]] | {"id", "kind"})
    if settings.ROLE == "console":
        return registry.owner_command(request, data)
    handlers = {
        "join": participant.join,
        "label": participant.label,
        "withdraw": participant.withdraw,
    }
    ensure(data["kind"] in handlers, "Команда недоступна на этой площадке.", 403)
    return handlers[data["kind"]](request, data)


def cleanup(now):
    if settings.ROLE == "console":
        registry.cleanup(now)
    else:
        participant.cleanup(now)
    # Both sides independently expire the local and server records at 30 days.
    PilotRemoval.objects.filter(created__lt=now - LIFETIME).delete()
