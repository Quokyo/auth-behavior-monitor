import base64
import io
import re
import time
from datetime import timedelta

import pyotp
import qrcode
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.contrib import auth
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.middleware.csrf import get_token
from django.utils import timezone
from django.utils.crypto import salted_hmac
from qrcode.image.svg import SvgPathImage

from . import bridge
from .models import Access, Profile, Rate, Setting, Trail


class Problem(Exception):
    def __init__(self, message, status=400, **data):
        self.status = status
        self.payload = {"error": message, **data}
        super().__init__(message)


def ensure(ok, message="Проверьте поля формы", status=400):
    if not ok:
        raise Problem(message, status)


def text(value, size=120, minimum=1):
    ensure(isinstance(value, str) and minimum <= len(value) <= size and "\x00" not in value)
    return value


def name(value):
    user = text(value, 32, 3).lower()
    ensure(
        re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", user),
        "Логин — от 3 до 32 символов латиницей, без пробелов",
    )
    return user


def strong(value):
    value = text(value, 128)
    try:
        validate_password(value)
    except ValidationError as exc:
        raise Problem(
            "Выберите непопулярный пароль длиной от 15 до 128 символов с буквами."
        ) from exc
    return value


def crypt():
    raw = salted_hmac("abm.otp", settings.ROLE, algorithm="sha256").digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def seal(secret):
    return crypt().encrypt(secret.encode()).decode()


def unseal(blob):
    try:
        return crypt().decrypt(blob.encode()).decode()
    except InvalidToken as exc:
        raise Problem(
            "Не удалось проверить второй фактор. Обратитесь к администратору.", 403
        ) from exc


def match(secret, code, after=-1):
    if not isinstance(code, str) or not re.fullmatch("[0-9]{6}", code):
        return None
    otp = pyotp.TOTP(secret)
    step = int(time.time()) // 30
    for tick in (step, step - 1, step + 1):
        if tick > after and pyotp.utils.strings_equal(otp.at(tick * 30), code):
            return tick
    return None


def verify_otp(profile, code):
    if not profile.otp:
        return False
    tick = match(unseal(profile.otp), code, profile.last_step)
    if tick is None:
        return False
    changed = Profile.objects.filter(pk=profile.pk, last_step__lt=tick, otp=profile.otp).update(
        last_step=tick
    )
    if changed:
        profile.last_step = tick
    return bool(changed)


def setup_allowed():
    return not settings.PUBLIC and settings.ROLE == "console" and not User.objects.exists()


def throttle(value, limit, seconds=300):
    token = bridge.digest("frequency", value)
    now = timezone.now()
    with transaction.atomic():
        item, _ = Rate.objects.select_for_update().get_or_create(token=token)
        if item.window < now - timedelta(seconds=seconds):
            item.window = now
            item.count = 0
        ensure(item.count < limit, "Много попыток. Попробуйте позже.", 429)
        item.count += 1
        item.save()
        return item.count


def enrollment(request, data):
    if request.user.is_authenticated:
        p = request.user.identity
        ensure(
            not p.otp and request.user.check_password(text(data.get("password"), 128)),
            "Проверьте пароль и состояние второго фактора",
            403,
        )
        username = request.user.username
    else:
        ensure(settings.ROLE != "console" or setup_allowed(), "Регистрация закрыта", 403)
        if settings.PUBLIC:
            from .pilot.lifecycle import available

            ensure(available(), "Набор участников закрыт.", 403)
        username = name(data.get("username"))
    throttle("enroll:" + request.META["REMOTE_ADDR"], 20)
    secret = pyotp.random_base32()
    request.session["enroll"] = {
        "alias": bridge.digest("enrollment", username),
        "seed": seal(secret),
        "until": time.time() + 600,
    }
    uri = pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name="ABM " + settings.ROLE)
    img = qrcode.make(uri, image_factory=SvgPathImage, box_size=6, border=4)
    buf = io.BytesIO()
    img.save(buf)
    return {
        "qr": "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode(),
        "secret": secret,
    }


def enroll_seed(request, username, code):
    item = request.session.get("enroll") or {}
    ensure(
        item.get("alias") == bridge.digest("enrollment", username)
        and item.get("until", 0) >= time.time(),
        "Запросите новый QR-код",
    )
    tick = match(unseal(item["seed"]), code)
    ensure(tick is not None, "Код не подошёл. Сверьте время на устройстве.")
    return {"otp": item["seed"], "last_step": tick}


def create(username, password, *, owner=False, **fields):
    try:
        with transaction.atomic():
            if owner:
                ensure(setup_allowed(), "Оператор уже создан", 409)
                Setting.objects.create(name="initialized")
            user = User.objects.create_user(
                username=username, password=password, is_superuser=owner, is_staff=owner
            )
            Profile.objects.create(user=user, **fields)
            return user
    except IntegrityError as exc:
        raise Problem("Не удалось создать аккаунт. Проверьте логин или приглашение.", 409) from exc


def attach(request, user, sid, fp):
    expires = timezone.now() + timedelta(seconds=settings.SESSION_COOKIE_AGE)
    with transaction.atomic():
        ensure(
            not Setting.objects.filter(pk="stop:" + str(sid)).exists(), "Сеанс уже завершён", 403
        )
        item = Access.objects.create(
            user=user, sid=sid, expires=expires, device=fp["browser"] + " · " + fp["os"], context=fp
        )
        auth.login(request, user)
        request.session["access"] = str(item.sid)
        request.session.pop("enroll", None)
        request.access = item
    return item


def session(request, required=True):
    request.access = None
    if request.user.is_authenticated:
        from .pilot.lifecycle import allowed

        sid = request.session.get("access")
        now = timezone.now()
        if settings.ROLE != "console" and not allowed(request.user.identity):
            Access.objects.filter(user=request.user, revoked=None).update(revoked=now)
        active = Access.objects.filter(user=request.user, sid=sid, revoked=None, expires__gt=now)
        obj = active.first()
        if obj:
            request.access = obj
            if obj.last_seen < now - timedelta(seconds=60):
                active.update(last_seen=now)
            return obj
        auth.logout(request)
    if required:
        raise Problem("Войдите снова. Сеанс завершён или истёк.", 401)
    return None


def recheck(request):
    from .pilot.lifecycle import allowed

    ensure(settings.ROLE == "console" or allowed(request.user.identity), "Участие завершено.", 403)
    ensure(
        Access.objects.select_for_update()
        .filter(user=request.user, sid=request.access.sid, revoked=None, expires__gt=timezone.now())
        .exists(),
        "Сеанс завершён",
        401,
    )


def describe(request):
    from .pilot.lifecycle import configuration

    info = {
        "pilot": configuration(),
        "service": settings.ROLE,
        "remote": settings.PUBLIC,
        "origins": settings.ORIGINS,
        "csrf": get_token(request),
        "setup": setup_allowed(),
        "user": None,
        "version": settings.VERSION,
    }
    if request.access:
        user = request.user
        p = user.identity
        info["user"] = {
            "username": user.username,
            "subject": str(p.subject),
            "sid": str(request.access.sid),
            "owner": user.is_superuser,
            "otp": bool(p.otp),
            "role": p.extra.get("role", "member"),
            "study": bool(p.group),
            "scenario": request.session.get("scenario", ""),
        }
    return info


def add_factor(request, data):
    throttle("activate:" + str(request.user.pk), 10)
    p = request.user.identity
    ensure(
        not p.otp and request.user.check_password(text(data.get("password"), 128)),
        "Неверный пароль или фактор уже включён",
        403,
    )
    fields = enroll_seed(request, request.user.username, data.get("otp"))
    with transaction.atomic():
        recheck(request)
        ensure(Profile.objects.filter(pk=p.pk, otp="").update(**fields), "Фактор уже включён", 409)
        Access.objects.filter(user=request.user, revoked=None).exclude(
            sid=request.access.sid
        ).update(revoked=timezone.now())
        request.session.pop("enroll", None)
        Trail.objects.create(verb="enable_totp", actor=str(p.subject))
    return {"message": "Одноразовые коды включены. Другие сеансы завершены."}
