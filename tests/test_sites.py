import secrets
from uuid import uuid4

import pyotp
import pytest
from django.test import Client

from sentinel import bridge, identity, rules
from sentinel.models import Access, Delivery, Document, Profile, Purchase

pytestmark = pytest.mark.django_db


@pytest.fixture
def web(settings, monkeypatch):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

    def create(site="shop", username="first", password=None):
        settings.ROLE = site
        c = Client(HTTP_HOST=settings.ORIGINS[site].split("//")[1], enforce_csrf_checks=True)

        def post(path="resource", expected=200, **body):
            csrf = c.get("/api/state").json()["csrf"]
            r = c.post(
                "/api/" + path,
                {"id": str(uuid4()), **body},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            assert r.status_code == expected, (path, r.content[:120])
            return r.json()

        password = password or secrets.token_urlsafe(24)
        if not Profile.objects.filter(user__username=username).exists():
            post("register", username=username, password=password)
        post("login", username=username, password=password)
        return c, post, password

    def handler(kind, data):
        if kind == "sync":
            return {"version": 1, "rules": rules.defaults(settings.ROLE), "stop": []}
        return {"eid": data["event"]["eid"], "score": 0, "version": 1, "action": "allow"}

    monkeypatch.setattr(bridge, "call", handler)

    def start(site="shop", *args, **kwargs):
        settings.ROLE = site
        bridge.refresh()
        return create(site, *args, **kwargs)

    return start


def test_purchase_integrity(web):
    c, post, _ = web()
    post(kind="cart", sku="wave", qty=2)
    post(kind="cart", sku="wave", qty=-1, expected=400)
    post(kind="checkout", location="park", cart={"wave": 2}, total=1, expected=409)
    data = dict(id=str(uuid4()), kind="checkout", location="park", cart={"wave": 2}, total=29800)
    order = post(**data)["order"]
    post(**data, expected=409)
    assert Purchase.objects.count() == 1
    assert c.get("/api/account").json()["cart"] == {}
    assert order["total"] == 29800 and post(kind="history")["orders"] == [order]
    _, second, _ = web("shop", "other")
    assert not second(kind="history")["orders"]
    second(kind="cancel", number=order["number"], expected=409)
    post(kind="cancel", number=order["number"])
    assert Purchase.objects.get().cancelled
    assert order["number"] not in str(list(Delivery.objects.values()))


def test_editor_member_and_document_access(web):
    _, owner, _ = web("office")
    c, member, _ = web("office", "junior")
    member(kind="open", ref="budget", expected=403)
    assert "Смета" in owner(kind="open", ref="budget")["document"]["title"]
    data = dict(kind="save", title="Черновик", body=secrets.token_urlsafe(), shared=False)
    ref = owner(**data)["ref"]
    assert owner(kind="open", ref=ref)["document"]["body"] == data["body"]
    member(kind="open", ref=ref, expected=403)
    member(**dict(data, shared=True), expected=403)
    owner(**dict(data, shared=True), ref=ref, version=1)
    assert member(kind="open", ref=ref)["document"]["version"] == 2
    member(kind="remove", ref=ref, version=2, expected=403)
    owner(kind="remove", ref=ref, version=1, expected=409)
    owner(kind="remove", ref=ref, version=2)
    assert not Document.objects.exists()
    assert data["body"] not in str(list(Delivery.objects.values()))
    assert "выставку" not in str(c.get("/api/account").json())
    member(kind="history", expected=404)


def test_step_up_and_replay(web, monkeypatch):
    c, post, password = web()
    _, other, _ = web(password=password)
    p = Profile.objects.get()
    key = pyotp.random_base32()
    p.otp = identity.seal(key)
    p.save()

    def challenge(kind, data):
        return {"eid": data["event"]["eid"], "version": 1, "action": "challenge", "score": 60}

    monkeypatch.setattr(bridge, "call", challenge)
    post(kind="cart", sku="key", qty=1)
    data = dict(id=str(uuid4()), kind="checkout", location="park", cart={"key": 1}, total=8990)
    assert post(**data)["challenge"]
    assert not Purchase.objects.exists()
    code = pyotp.TOTP(key).now()
    post(**dict(data, location="central"), otp=code, expected=409)
    other(**data, otp=code, expected=409)
    assert not Purchase.objects.exists()
    assert post(**data, otp=code)["order"]["total"] == 8990
    assert Purchase.objects.count() == 1
    post(**data, otp=code, expected=409)
    assert post(kind="history", otp=code)["challenge"]
    assert not c.get("/api/account").json()["cart"]


def test_security_state_and_session_verification(web):
    c, post, pw = web()
    c2, _, _ = web(password=pw)
    assert Access.objects.filter(revoked=None).count() == 2
    post("close", sid=c2.get("/api/state").json()["user"]["sid"])
    assert c2.get("/api/account").status_code == 401
    c3, _, _ = web(password=pw)
    post("password", password=pw, new=secrets.token_urlsafe(24))
    assert c.get("/api/account").status_code == 200
    assert c3.get("/api/account").status_code == 401
    assert Access.objects.filter(revoked=None).count() == 1
