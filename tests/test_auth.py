import secrets
from uuid import uuid4

import pyotp
import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from sentinel import bridge, identity, rules
from sentinel.models import Access, Delivery, Intent, Profile

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def faster(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


def browser():
    return Client(
        HTTP_HOST=settings.ORIGINS[settings.ROLE].split("//")[1], enforce_csrf_checks=True
    )


def post(c, path, body, status=200):
    csrf = c.get("/api/state").json()["csrf"]
    r = c.post("/api/" + path, body, content_type="application/json", HTTP_X_CSRFTOKEN=csrf)
    assert r.status_code == status, r.content[:300]
    return r.json()


def credentials():
    return {"username": "alfa", "password": secrets.token_urlsafe(24), "id": str(uuid4())}


@pytest.fixture
def site(settings, monkeypatch):
    settings.ROLE = "shop"

    def handler(kind, data):
        if kind == "sync":
            return {"version": 1, "rules": rules.defaults("shop"), "stop": []}
        if kind == "assess":
            return {
                "eid": data["event"]["eid"],
                "score": 65,
                "version": 1,
                "action": "challenge" if data["event"]["valid"] else "deny",
            }

    monkeypatch.setattr(bridge, "call", handler)
    bridge.refresh()
    return browser()


def test_setup_login_and_revoked():
    c = browser()
    assert c.get("/api/state").json()["setup"]
    assert (
        c.post("/api/register", credentials(), content_type="application/json").status_code == 403
    )
    post(c, "register", dict(credentials(), password="abc"), 400)
    data = credentials()
    post(c, "register", data)
    assert not browser().get("/api/state").json()["setup"]
    post(browser(), "register", data, 409)
    assert c.get("/api/events").status_code == 200
    assert browser().get("/api/events").status_code == 401
    post(c, "logout", {})
    post(c, "login", data)
    Access.objects.all().update(revoked=timezone.now())
    assert c.get("/api/events").status_code == 401
    assert c.get("/api/state").json()["user"] is None


def test_bad_password_and_missing_factor(site):
    d = credentials()
    post(site, "register", d)
    post(site, "login", dict(d, password="wrong"), 401)
    assert Delivery.objects.get().data["body"]["outcome"] == "rejected"
    post(site, "login", d, 403)
    assert not Access.objects.exists()
    assert d["password"] not in str(list(Delivery.objects.values()))
    assert not site.get("/api/state").json()["user"]


def test_totp_binding_and_replay(site):
    d = credentials()
    key = post(site, "enroll", d)
    assert key["qr"].startswith("data:image/svg+xml;base64,")
    code = pyotp.TOTP(key["secret"]).now()
    post(site, "register", dict(d, otp=code))
    p = Profile.objects.get()
    assert p.otp != key["secret"]
    assert not identity.verify_otp(p, code)
    assert post(site, "login", d)["challenge"]
    assert not Access.objects.exists()
    assert post(site, "login", dict(d, otp=code))["challenge"]
    post(browser(), "login", dict(d, otp=code), 409)
    assert not Access.objects.exists()
    newer = pyotp.TOTP(key["secret"]).at((p.last_step + 1) * 30)
    assert post(site, "login", dict(d, otp=newer))["decision"] == "challenge"
    assert Intent.objects.get().status == "done" and Access.objects.count() == 1
    assert site.get("/api/events").status_code == 403
    post(site, "logout", {})
    assert not site.get("/api/state").json()["user"]
    post(site, "login", d, 409)


def test_different_client_or_device(site):
    d = credentials()
    post(site, "register", d)
    p = Profile.objects.get()
    p.otp = identity.seal(pyotp.random_base32())
    p.save()
    assert post(site, "login", d)["challenge"]
    post(site, "scenario", {"name": "roaming"})
    post(site, "login", d, 409)
    assert not Access.objects.exists()


def test_rate_and_permissions():
    c = browser()
    d = credentials()
    post(c, "register", d)
    u = User.objects.get()
    u.is_staff = False
    u.is_superuser = False
    u.save()
    assert c.get("/api/events").status_code == 403
    for _ in range(12):
        post(browser(), "login", dict(d, password="wrong"), 401)
    post(browser(), "login", d, 429)


def test_full_encrypted_factor_fits_profile_on_strict_databases():
    secret = pyotp.random_base32()
    encrypted = identity.seal(secret)
    assert len(encrypted) > 128
    p = identity.create("operator", credentials()["password"], otp=encrypted).identity
    p._meta.get_field("otp").clean(p.otp, p)
    p.refresh_from_db()
    assert identity.unseal(p.otp) == secret
