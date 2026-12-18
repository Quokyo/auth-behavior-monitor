"""Rehearse the timed walkthrough in docs/defense.md against a disposable local stack."""

import argparse
import contextlib
import sqlite3
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.capacity import ROLES, ROOT, credentials, sandbox, wait
from scripts.lesson import walkthrough
from sentinel.rules import contributions, defaults

NAMES = {"shop": "Модуль", "office": "Бюро"}
ACTIONS = {
    "allow": "Разрешить",
    "notice": "Сообщить",
    "deny": "Запретить",
    "unavailable": "Нет оценки",
}
SCENARIOS = {"home": "Обычный вход · Москва", "roaming": "Смена устройства · Париж"}


class CheckError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise CheckError(message)


def button(page, title):
    return page.get_by_role("button", name=title, exact=True)


def info(page, endpoint):
    # Read the same account that performed the visible action, without changing its state.
    response = page.context.request.get(
        page.url + "api/" + endpoint, max_redirects=0, timeout=10000
    )
    try:
        require(response.status == 200, "Сеанс или данные страницы недоступны")
        return response.json()
    finally:
        response.dispose()


def submit(page, endpoint, trigger, expected=200):
    url = page.url + "api/" + endpoint
    with page.expect_response(lambda r: r.url == url and r.request.method == "POST") as pending:
        trigger()
    response = pending.value
    require(response.status == expected, f"Неверный ответ на {endpoint}, HTTP {response.status}")
    result = response.json()
    page.locator(".running").wait_for(state="hidden")
    return result


def create(page, owner=False):
    data = credentials()
    if not owner:
        button(page, "Создать учебный аккаунт").click()
    page.get_by_label("Логин", exact=True).fill(data["username"])
    page.get_by_placeholder("Не меньше 15 символов").fill(data["password"])
    submit(page, "register", button(page, "Создать кабинет" if owner else "Создать аккаунт").click)
    if owner:
        page.get_by_text("Обзор защиты", exact=True).wait_for()
        require(info(page, "state")["user"]["owner"], "Для учебной паузы нужен владелец")
    else:
        page.get_by_text("Аккаунт создан. Войдите с указанным паролем.", exact=True).wait_for()


def conditions(page, name):
    field = page.get_by_label("Условия входа", exact=True)
    submit(page, "scenario", lambda: field.select_option(label=SCENARIOS[name]))
    wait(lambda: field.input_value() == name and info(page, "state")["scenario"] == name)


def synchronized(desk, sites):
    peers = {row["site"]: row for row in info(desk, "control")["sites"]}
    for site, page in sites.items():
        peer = peers.get(site)
        if not peer or not peer["connected"] or peer["active"] != 1:
            return False
        if info(page, "state")["policy"] != 1:
            return False
        require(not peer["paused"] and peer["current"] == 1, "Нужна исходная версия правил")
        require(peer["policies"][0]["rules"] == defaults(site), "Политика не соответствует уроку")
    return True


def receipt(page, count):
    history = info(page, "account")["recent"]
    require(len(history) == count, "Неожиданное число локальных действий")
    return history[0]


def match(desk, site, user, local):
    def completed():
        events = info(desk, "events")["events"]
        rows = [e for e in events if e["site"] == site and e["eid"] == local["eid"]]
        require(len(rows) <= 1, "Дубликат события в кабинете")
        return rows[0] if rows and rows[0]["actual"] else None

    event = wait(completed, 45)
    require(
        event["subject"] == user["subject"] and event["sid"] == user["sid"] == local["sid"],
        "Сменился профиль или сеанс",
    )
    require(
        all(event[key] == local[key] for key in ("actual", "outcome", "fallback", "op")),
        "Сайт и кабинет показали разные результаты",
    )
    require(event["context"]["simulated"] and event["version"] == 1, "Проверьте сценарий и версию")
    # Event.at marks the request. Local Trail.at is set later, when the outcome becomes known.
    require(
        datetime.fromisoformat(event["at"]) <= datetime.fromisoformat(local["at"]),
        "Нарушена последовательность операции и результата",
    )
    return event


def display_time(iso):
    """The test browser uses Europe/Moscow. Keep this independent of the host timezone."""
    at = datetime.fromisoformat(iso)
    require(at.utcoffset() == timedelta(0), "Ожидалась метка времени в UTC")
    return at.astimezone(timezone(timedelta(hours=3))).strftime("%H:%M:%S")


def inspect(desk, event):
    """Match the visible row, local clock, identifiers and signed result to the API."""
    site = NAMES[event["site"]]
    action = "Вход" if event["op"] == "login" else "Просмотр"
    score = event["evaluation"]["score"]
    meter = "—" if score is None else str(score)
    status = "Запрещено" if event["outcome"] == "denied" else "Разрешено"
    row = desk.locator(".events tbody tr")
    # The first render may still be awaiting the site's receipt.
    for label in (site, action, meter, status):
        row = row.filter(has=desk.get_by_text(label, exact=True))
    if event["fallback"]:
        row.get_by_text("Резерв", exact=True).wait_for()
    row.get_by_role("button", name="Подробнее").click()
    modal = desk.get_by_role("dialog", name=action + " · " + site, exact=True)
    modal.locator(".signalLine").get_by_text(status, exact=True).wait_for()
    expected = "Резервное правило" if score is None else f"{score} из 100"
    modal.get_by_text(expected, exact=True).wait_for()
    require(
        modal.locator(".signalLine time").first.inner_text() == display_time(event["at"]),
        "В журнале показано другое время",
    )
    details = modal.locator("dl.kv").first
    fields = dict(
        zip(
            details.locator("dt").all_inner_texts(),
            details.locator("dd").all_inner_texts(),
            strict=True,
        )
    )
    require(fields["Регион"] == event["context"]["region"], "В карточке указан другой регион")
    require(
        fields["Событий в доверенной истории"] == str(event["evaluation"]["support"]),
        "Не совпала длина доверенной истории",
    )
    require(fields["Рекомендация"] == ACTIONS[event["decision"]], "Не совпала рекомендация")
    require(fields["Действие сайта"] == ACTIONS[event["actual"]], "Не совпало исполнение")
    require(
        fields["Правило нового IP"] == ("Сработало" if action == "Вход" else "Не применяется"),
        "Проверьте вывод базового правила",
    )
    if score == 100:
        modal.get_by_text("Устройство и сеть сменились внутри сеанса", exact=False).wait_for()
    modal.get_by_text("Дата и идентификаторы", exact=True).click()
    ids = modal.locator("details[open] dd.mono").all_inner_texts()
    require(ids == [event[key] for key in ("subject", "sid", "eid")], "Открыта другая запись")
    desk.keyboard.press("Escape")
    modal.wait_for(state="hidden")


def first_login(desk, site, page):
    create(page)
    conditions(page, "home")
    reply = submit(page, "login", button(page, "Войти").click)
    button(page, "Выйти").wait_for()
    user = info(page, "state")["user"]
    require(user["scenario"] == "home" and not user["study"], "Для показа нужен обычный аккаунт")
    event = match(desk, site, user, receipt(page, 1))
    risk = event["evaluation"]
    require(
        reply["fallback"] is event["fallback"] is False and event["trusted"],
        "Нет подтверждённого первого входа",
    )
    require(
        event["op"] == "login"
        and event["outcome"] == "ok"
        and event["context"]["region"] == "RU-MOW",
        "Первый вход не соответствует сценарию",
    )
    require(
        event["decision"] == event["actual"] == reply["decision"] == "allow",
        "Первый вход не разрешён",
    )
    require(
        risk["support"] == 0 and risk["score"] == 8 and risk["baseline"] is True,
        "Нужна пустая история, 8 баллов и тревога нового IP",
    )
    return user, event


def changed_session(desk, site, page, user):
    conditions(page, "roaming")
    current = info(page, "state")["user"]
    require(
        current["sid"] == user["sid"] and current["scenario"] == "roaming",
        "Условия должны измениться внутри прежнего сеанса",
    )
    if site == "shop":
        button(page, "Заказы").click()
        reply = submit(page, "resource", button(page, "Показать заказы").click)
        require(reply["decision"] == "notice" and reply["orders"] == [], "История не вернулась")
        page.get_by_text("Вы ещё ничего не заказывали", exact=True).wait_for()
    else:
        document = page.get_by_text("Первый день в команде", exact=True)
        reply = submit(page, "resource", document.click, 403)
        require(
            "document" not in reply and not page.get_by_role("dialog").count(),
            "Открылся запрещённый документ",
        )
    event = match(desk, site, user, receipt(page, 2))
    risk = event["evaluation"]
    require(
        reply["fallback"] is event["fallback"] is False and event["op"] == "read",
        "Чтение прошло по резерву или не поступило в журнал",
    )
    require(
        risk["support"] == 1 and risk["features"]["handoff"] == 1 and not risk["features"]["hour"],
        "Не совпала доверенная история или час",
    )
    require(
        event["context"]["region"] == "FR-IDF"
        and sum(contributions(risk["features"]).values()) == 141
        and risk["score"] == 100,
        "Не воспроизвелась смена устройства и региона",
    )
    decision, outcome = ("notice", "ok") if site == "shop" else ("deny", "denied")
    require(
        event["decision"] == event["actual"] == decision and event["outcome"] == outcome,
        "Фактическое решение отличается от сценария",
    )
    return event


def local_counts(home, eid):
    uri = (home / "shop.sqlite3").as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
        return db.execute(
            """
            SELECT (SELECT count(*) FROM sentinel_intent
                    WHERE status='done' AND json_extract(ticket, '$.event.eid')=?),
                   (SELECT count(*) FROM sentinel_trail WHERE verb='read' AND ref=?),
                   (SELECT count(*) FROM sentinel_delivery
                    WHERE json_extract(data, '$.body.event.eid')=?)
        """,
            (eid, eid, eid),
        ).fetchone()


def interrupted(home, desk, sites, user):
    shop = sites["shop"]
    button(desk, "Правила").click()
    desk.locator(".chooseSites button").filter(has_text="Модуль").click()
    desk.get_by_text("Модуль · правила защиты", exact=True).wait_for()
    desk.get_by_text("сайт подтвердил v1", exact=False).wait_for()
    submit(desk, "pause", button(desk, "Имитировать сбой").click)
    try:
        peers = info(desk, "control")["sites"]
        require([p["site"] for p in peers if p["paused"]] == ["shop"], "Пауза не изолирована")
        reply = submit(shop, "resource", button(shop, "Обновить заказы").click)
        require(
            reply["fallback"] is True and reply["decision"] == "allow" and reply["orders"] == [],
            "Нет разрешения по резервному правилу",
        )
        local = receipt(shop, 3)
        require(
            local_counts(home, local["eid"]) == (1, 1, 1),
            "Не найдена единственная квитанция в очереди",
        )
        require(
            all(e["eid"] != local["eid"] for e in info(desk, "events")["events"]),
            "Резервное событие появилось до восстановления связи",
        )
        button(shop, "Мой аккаунт").click()
        stamp = shop.locator(".sessionLine").get_by_text("Резервный режим", exact=False)
        stamp.wait_for()
        require(display_time(local["at"]) in stamp.inner_text(), "Не совпало время квитанции")
    finally:
        submit(desk, "pause", button(desk, "Возобновить приём").click)
    event = match(desk, "shop", user, local)
    risk = event["evaluation"]
    require(
        event["decision"] == "unavailable"
        and event["actual"] == "allow"
        and event["outcome"] == "ok"
        and event["fallback"]
        and not event["trusted"],
        "Потерян резервный исход",
    )
    require(
        risk["engine"] == "offline" and risk["score"] is None and risk["baseline"] is None,
        "Появилась оценка задним числом",
    )
    wait(lambda: local_counts(home, local["eid"]) == (1, 1, 0))
    wait(lambda: synchronized(desk, sites))
    button(desk, "События").click()
    inspect(desk, event)
    require(
        len(info(desk, "events")["events"]) == 5 and len(info(shop, "account")["recent"]) == 3,
        "Число операций не совпало после восстановления",
    )


def rehearse(context, home, base):
    origins = {key: f"http://127.0.0.1:{base + i}/" for i, key in enumerate(ROLES)}
    faults = []
    calls = []

    def restrict(route):
        if not route.request.url.startswith(tuple(origins.values())):
            faults.append("Запрос за пределы временного стенда")
            route.abort()
            return
        if route.request.url.endswith("/api/resource") and route.request.method == "POST":
            data = route.request.post_data_json
            calls.append((data["kind"], data.get("ref")))
        route.continue_()

    context.route("**/*", restrict)
    context.on("weberror", lambda _: faults.append("Ошибка страницы"))
    context.set_default_timeout(15000)
    tabs = {}
    for role, url in origins.items():
        tabs[role] = context.new_page()
        tabs[role].goto(url)
    desk = tabs.pop("console")
    create(desk, owner=True)
    wait(lambda: synchronized(desk, tabs))
    print("Три вкладки. Оба сайта подтвердили исходные правила v1.", flush=True)
    logins = {s: first_login(desk, s, p) for s, p in tabs.items()}
    require(logins["shop"][0]["subject"] != logins["office"][0]["subject"], "Профили совпали")
    button(desk, "События").click()
    for _, event in logins.values():
        inspect(desk, event)
    print("Москва. Два обычных входа по 8 баллов. Базовое правило сработало.", flush=True)
    reads = [changed_session(desk, s, p, logins[s][0]) for s, p in tabs.items()]
    for event in reads:
        inspect(desk, event)
    print(
        "Париж. Оба чтения набрали 141 до ограничения, 100 после. История открылась, документ закрыт.",
        flush=True,
    )
    interrupted(home, desk, tabs, logins["shop"][0])
    require(
        calls == [("history", None), ("open", "start"), ("history", None)],
        "Неверные команды чтения",
    )
    require(not faults, "Сбой страницы или запрос за пределы стенда")
    print(
        "Временная пауза магазина. Доставлена одна квитанция без балла и повтора чтения.",
        flush=True,
    )


def launch_browser(launch, channel):
    """Use only a browser already available on this laptop. Do not retry failed checks."""
    if channel != "auto":
        return launch(channel=channel)
    from playwright.sync_api import Error

    channels = ("msedge", "chrome") if sys.platform == "win32" else ("chrome", "msedge")
    for option in (*channels, None):
        try:
            browser = launch(channel=option)
        except Error:
            continue
        name = {"chrome": "Google Chrome", "msedge": "Microsoft Edge", None: "Chromium"}[option]
        print(f"Автоматическая репетиция в {name}. Рабочие базы не используются.", flush=True)
        return browser
    raise CheckError(
        "Не удалось открыть браузер. Нужен Chrome, Edge или заранее установленный Chromium для Playwright. Можно пройти показ вручную по docs/defense.md"
    )


def check(channel=None):
    from playwright.sync_api import sync_playwright

    require((ROOT / "dist/index.html").is_file(), "Сначала соберите интерфейс.")
    with sandbox() as (home, _, base, _), sync_playwright() as pw:
        browser = launch_browser(pw.chromium.launch, channel)
        try:
            context = browser.new_context(
                locale="ru-RU", timezone_id="Europe/Moscow", service_workers="block"
            )
            rehearse(context, home, base)
        finally:
            browser.close()
    cases = list(walkthrough())
    require(
        [row[2]["score"] for row in cases] == [8, 5, 100] and cases[-1][-2:] == ("notice", "deny"),
        "Разошлись результаты трёх шагов урока",
    )
    require(
        sum(contributions(cases[-1][2]["features"]).values()) == 116,
        "В третьем примере урока регион должен остаться прежним",
    )
    print(
        "Службы остановлены. В функции урока из профиля 02 оценки 8, 5 и 100. До ограничения 116."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Проверить показ из docs/defense.md в трёх вкладках."
    )
    parser.add_argument("--channel", choices=("auto", "chrome", "msedge", "chromium"))
    options = parser.parse_args()
    try:
        check(options.channel)
    except CheckError as error:
        parser.exit(1, f"Проверка остановлена. {error}.\n")
    except ModuleNotFoundError as error:
        parser.exit(1, f"Не найден модуль {error.name}. Установите зависимости разработки.\n")
    except Exception as error:
        # Playwright exceptions can include input values. Never print browser traces or bodies.
        line = next(
            frame.lineno
            for frame in reversed(traceback.extract_tb(error.__traceback__))
            if Path(frame.filename).name == "defense_check.py"
        )
        parser.exit(1, f"Проверка остановлена. {type(error).__name__}, строка {line}.\n")
