import io
import secrets

import pyotp
import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client

from sentinel import control, identity, wire
from sentinel.management.commands import provision
from sentinel.models import Trail

pytestmark = pytest.mark.django_db


class Terminal(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def registration(monkeypatch, settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    monkeypatch.setattr(provision.sys, "stdin", Terminal())
    password = secrets.token_urlsafe(27)
    original = pyotp.random_base32

    # Do not replace pyotp.random_base32 globally or log real enrolment data.
    def register(user, scope, correct=True):
        seed = original()
        monkeypatch.setattr(provision.pyotp, "random_base32", lambda: seed)
        code = pyotp.TOTP(seed).now() if correct else "invalid"
        values = iter([password, password, code])
        monkeypatch.setattr(provision, "prompt", lambda _: next(values))
        out = Terminal()
        call_command("provision", user, "--scope", scope, stdout=out)
        assert password not in out.getvalue()
        assert seed in out.getvalue()
        assert not Trail.objects.filter(note__contains=seed).exists()
        return User.objects.get(username=user.lower()), seed, code

    return register


def test_provision_is_interactive_and_atomic(registration, settings):
    with pytest.raises(CommandError, match="терминал"):
        call_command("provision", "admin", "--scope", "all", stdout=io.StringIO())
    with pytest.raises(CommandError, match="администратора"):
        registration("desk", "office")
    with pytest.raises(CommandError, match="Код"):
        registration("admin", "all", False)
    assert not User.objects.exists()
    settings.PUBLIC = True
    owner, secret, used = registration("Admin", "all")
    assert owner.is_superuser and owner.is_staff
    assert secret != owner.identity.otp and identity.unseal(owner.identity.otp) == secret
    assert not identity.verify_otp(owner.identity, used)
    with pytest.raises(CommandError, match="занят"):
        registration("admin", "all")
    for site in ("shop", "office"):
        operator, _, _ = registration("test_" + site, site)
        assert not operator.is_superuser and operator.is_staff
        assert control.sites_for(operator) == (site,)
    settings.ROLE = "shop"
    with pytest.raises(CommandError, match="узле"):
        registration("local", "all")


def test_key_rotation_keeps_sites_separate_and_signs_response_with_matching_key(settings):
    previous = secrets.token_hex(32)
    settings.PREVIOUS_KEYS = {"shop": previous}
    payload = wire.encode({"version": 0, "closed": [], "queue": 0, "lost": 0})
    c = Client(HTTP_HOST=settings.ORIGINS["console"].split("//")[1], enforce_csrf_checks=True)

    def exchange(site, key, expected=200):
        h = wire.headers(key, site, "sync", payload)
        r = c.post("/v1/sync", payload, content_type=h.pop("Content-Type"), headers=h)
        assert r.status_code == expected
        if expected == 200:
            assert r["X-ABM-Signature"] == wire.sign(
                key, site, "sync", h["X-ABM-Time"], r.content, h["X-ABM-Signature"]
            )

    exchange("shop", previous)
    exchange("shop", settings.SITE_KEYS["shop"])
    exchange("office", previous, 403)
    settings.PREVIOUS_KEYS = {}
    exchange("shop", previous, 403)
    exchange("shop", settings.SITE_KEYS["shop"])
