"""Consent and retention boundaries shared by the console and both sites."""

import time
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from ..models import Setting

VERSION = "1"
LIFETIME = timedelta(days=30)
LABELS = ("regular", "unknown")
SOURCES = ("ordinary", "task")
GATE = "pilot:console"
LEASE = 30


def configured():
    return settings.PILOT_OPEN and time.time() < settings.PILOT_END


def available(*, require_status=False):
    if not configured():
        return False
    if settings.ROLE == "console":
        return True
    state = Setting.objects.filter(pk=GATE).first()
    # Joining still requires a successful, signed exchange, including on cold start.
    if state is None:
        return not require_status
    return (
        state.data.get("open") is True
        and state.data.get("end") == settings.PILOT_END
        and 0 <= (timezone.now() - state.updated).total_seconds() < LEASE
    )


def allowed(profile):
    """Ordinary accounts are unaffected by any study flag."""
    return not profile.group or (
        profile.confirmed_at is not None
        and time.time() < min(profile.extra.get("pilot_end", 0), profile.extra.get("retire", 0))
        and profile.extra.get("pilot_public", False) is settings.PUBLIC
        and available(require_status=True)
    )


def configuration():
    return {
        "open": available(),
        "end": settings.PILOT_END,
        "contact": settings.CONTACT,
        "version": VERSION,
        "otp": settings.PUBLIC,
        "days": LIFETIME.days,
    }
