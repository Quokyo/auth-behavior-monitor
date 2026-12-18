"""Resource authorization belongs to the site, including when analysis is offline."""

from django.conf import settings
from django.contrib import auth
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import gate, wire
from .fixtures import CATALOG, MANUALS, PICKUPS
from .identity import Problem, ensure, recheck, strong, text, throttle, verify_otp
from .models import Access, Document, Purchase, Trail


def sessions(user):
    return [
        {
            "sid": str(x.sid),
            "device": x.device,
            "started": x.started,
            "last": x.last_seen,
            "expires": x.expires,
        }
        for x in Access.objects.filter(
            user=user, revoked=None, expires__gt=timezone.now()
        ).order_by("-last_seen")
    ]


def recent(p):
    history = Trail.objects.filter(actor=str(p.subject)).order_by("-at")
    result = []
    seen = set()
    for item in history[:160]:
        if item.ref in seen or "|" not in item.note:
            continue
        seen.add(item.ref)
        actual, outcome, mode, sid = item.note.split("|")
        result.append(
            {
                "op": item.verb,
                "eid": item.ref,
                "sid": sid,
                "at": item.at,
                "actual": actual,
                "outcome": outcome,
                "fallback": mode == "reserve",
            }
        )
        if len(result) == 40:
            break
    return result


def base(request):
    p = request.user.identity
    data = {"sessions": sessions(request.user), "recent": recent(p)}
    if settings.ROLE == "shop":
        data.update(
            catalog=[
                {
                    "sku": k,
                    "name": v[0],
                    "type": v[1],
                    "price": v[2],
                    "color": v[3],
                    "description": v[4],
                }
                for k, v in CATALOG.items()
            ],
            cart=p.extra.get("cart", {}),
            location=p.extra.get("location", "central"),
            places=PICKUPS,
        )
    if settings.ROLE == "office":
        role = p.extra.get("role", "member")
        docs = [
            {
                "ref": k,
                "title": v[0],
                "folder": v[1],
                "locked": v[2] == "editor" and role != "editor",
                "personal": False,
                "shared": True,
                "version": 1,
                "updated": None,
            }
            for k, v in MANUALS.items()
        ]
        for obj in (
            Document.objects.filter(Q(author=request.user) | Q(shared=True))
            .defer("body")
            .order_by("-updated")[:200]
        ):
            docs.append(
                {
                    "ref": str(obj.ref),
                    "title": obj.title,
                    "folder": "Общие" if obj.shared else "Личные",
                    "locked": False,
                    "personal": obj.author_id == request.user.pk,
                    "shared": obj.shared,
                    "version": obj.version,
                    "updated": obj.updated,
                }
            )
        data.update(documents=docs)
    return data


def close_session(request, data):
    sid = wire.as_id(data["sid"])
    ensure(sid != str(request.access.sid), "Для текущего сеанса используйте выход")
    with transaction.atomic():
        recheck(request)
        affected = Access.objects.filter(user=request.user, sid=sid, revoked=None).update(
            revoked=timezone.now()
        )
        ensure(affected, "Сеанс не найден", 404)
        Trail.objects.create(verb="end_own", actor=str(request.user.identity.subject), ref=sid)
    return {"message": "Сеанс завершён"}


def change_password(request, data):
    user = request.user
    throttle("password:" + str(user.pk), 10)
    old = text(data["password"], 128)
    new = strong(data["new"])
    ensure(user.check_password(old), "Неверный действующий пароль", 403)
    ensure(old != new, "Новый пароль должен отличаться от текущего")

    def change(ticket, p):
        user.set_password(new)
        user.save(update_fields=["password"])
        auth.update_session_auth_hash(request, user)
        Access.objects.filter(user=user, revoked=None).exclude(sid=request.access.sid).update(
            revoked=timezone.now()
        )
        Trail.objects.create(verb="change_password", actor=str(p.subject))
        return {"message": "Пароль изменён. Другие сеансы завершены."}

    if settings.ROLE == "console":
        with transaction.atomic():
            recheck(request)
            p = gate.locked_user(user)
            if p.otp and not verify_otp(p, data.get("otp")):
                return {"challenge": True, "message": "Введите новый код для изменения пароля"}
            return change(None, p)
    return gate.protected(request, data, "password", change)


def cart(request, data):
    sku = text(data["sku"], 16)
    qty = data["qty"]
    ensure(sku in CATALOG and type(qty) is int and 0 <= qty <= 9)
    with transaction.atomic():
        p = gate.locked_user(request.user)
        recheck(request)
        lines = p.extra.setdefault("cart", {})
        if qty:
            lines[sku] = qty
        else:
            lines.pop(sku, None)
        p.save(update_fields=["extra"])
        return {"cart": lines}


def summary(o):
    return {
        "number": str(o.number),
        "total": o.total,
        "items": o.items,
        "at": o.at,
        "location": o.location,
        "cancelled": o.cancelled,
    }


def shop(request, data):
    kind = data.get("kind")
    if kind == "cart":
        return cart(request, data)

    def perform(ticket, p):
        if kind == "history":
            orders = Purchase.objects.filter(buyer=request.user).order_by("-at")[:100]
            return {"orders": [summary(o) for o in orders]}
        if kind == "cancel":
            changed = Purchase.objects.filter(
                buyer=request.user, number=wire.as_id(data["number"]), cancelled=False
            ).update(cancelled=True)
            ensure(changed, "Заказ уже отменён или не найден", 409)
            return {"message": "Заказ отменён"}
        loc = text(data["location"], 24)
        ensure(loc in PICKUPS, "Укажите учебный пункт выдачи")
        if kind == "address":
            p.extra["location"] = loc
            p.save(update_fields=["extra"])
            return {"message": "Пункт выдачи изменён"}
        lines = p.extra.get("cart")
        ensure(lines and lines == data.get("cart"), "Корзина изменилась. Проверьте заказ.", 409)
        items = [
            {"sku": k, "name": CATALOG[k][0], "price": CATALOG[k][2], "qty": v}
            for k, v in lines.items()
        ]
        total = sum(i["price"] * i["qty"] for i in items)
        ensure(data.get("total") == total, "Сумма изменилась. Проверьте заказ.", 409)
        order = Purchase.objects.create(
            buyer=request.user, total=total, items=items, location=PICKUPS[loc]
        )
        p.extra["cart"] = {}
        p.save(update_fields=["extra"])
        return {"message": "Учебный заказ оформлен", "order": summary(order)}

    op = {"history": "read", "address": "address", "checkout": "order", "cancel": "order"}.get(kind)
    ensure(op, "Команда не найдена", 404)
    return gate.protected(request, data, op, perform)


def authorized_doc(user, role, ref, editing=False):
    if ref in MANUALS:
        record = MANUALS[ref]
        ensure(
            not editing and (role == "editor" or record[2] == "member"),
            "Документ только для редакторов",
            403,
        )
        return {
            "ref": ref,
            "title": record[0],
            "body": record[3],
            "shared": True,
            "personal": False,
            "version": 1,
        }
    obj = Document.objects.filter(ref=wire.as_id(ref)).first()
    ensure(
        obj and (obj.author_id == user.pk or (obj.shared and not editing)),
        "Документ недоступен",
        403,
    )
    return {
        "ref": ref,
        "title": obj.title,
        "body": obj.body,
        "shared": obj.shared,
        "personal": obj.author_id == user.pk,
        "version": obj.version,
    }


def office(request, data):
    kind = data.get("kind")
    ensure(kind in ("open", "save", "remove"), "Команда не найдена", 404)
    ref = text(data["ref"], 40) if data.get("ref") else ""
    role = request.user.identity.extra.get("role")
    if kind == "save":
        title = text(data["title"], 96).strip()
        body = text(data["body"], 8000).strip()
        shared = data["shared"]
        ensure(title and body and type(shared) is bool, "Нужны заголовок и текст")
        ensure(not shared or role == "editor", "Публикация доступна только редактору", 403)
    else:
        ensure(ref)
    if ref:
        authorized_doc(request.user, role, ref, kind != "open")

    def perform(ticket, p):
        role = p.extra.get("role")
        if kind == "open":
            return {"document": authorized_doc(request.user, role, ref)}
        if ref:
            obj = Document.objects.select_for_update().filter(ref=ref, author=request.user).first()
            ensure(
                obj and obj.version == data.get("version"),
                "Версия изменилась. Откройте заметку заново.",
                409,
            )
            if kind == "remove":
                obj.delete()
                return {"message": "Заметка удалена"}
            obj.version += 1
        else:
            ensure(
                Document.objects.filter(author=request.user).count() < 50,
                "Лимит в 50 заметок достигнут",
                409,
            )
            obj = Document(author=request.user)
        ensure(not shared or role == "editor", "Публикация недоступна", 403)
        obj.title = title
        obj.body = body
        obj.shared = shared
        obj.save()
        return {"message": "Заметка сохранена", "ref": str(obj.ref)}

    return gate.protected(request, data, "read" if kind == "open" else "document", perform)


def command(request, action, data):
    if action == "close":
        return close_session(request, data)
    if action == "password":
        return change_password(request, data)
    if action == "resource" and settings.ROLE in ("shop", "office"):
        return (shop if settings.ROLE == "shop" else office)(request, data)
    raise Problem("Команда не найдена", 404)
