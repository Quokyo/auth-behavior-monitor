"""Exercise consent, labels, statistics and erasure in a disposable browser session."""

import argparse
import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from pilot_check import check_storage, observer, removals_delivered
from playwright.sync_api import sync_playwright
from smoke import Lab, credentials, wait


def button(tab, name):
    return tab.get_by_role("button", name=name, exact=True)


def sign_in(tab, account):
    tab.get_by_label("Логин", exact=True).fill(account["username"])
    tab.get_by_placeholder("Введите пароль").fill(account["password"])
    button(tab, "Войти").click()
    button(tab, "Выйти").wait_for()


def label(tab):
    button(tab, "Мой аккаунт").click()
    tab.get_by_text("Мои действия в исследовании", exact=True).wait_for()
    button(tab, "Отметить").click()
    assert button(tab, "Сохранить отметку").is_disabled()
    tab.get_by_label("Да, это моё действие", exact=True).check()
    tab.get_by_label("Нет, обычное посещение", exact=True).check()
    button(tab, "Сохранить отметку").click()
    button(tab, "Сохранить отметку").wait_for(state="hidden")
    button(tab, "Отметить").wait_for(state="hidden")
    button(tab, "Изменить").first.wait_for()


def rehearse(browser, lab, screens):
    admin, shop, office = lab.clients.values()
    wait(lambda: shop.get()["policy"] and office.get()["policy"])
    owner = {**credentials(), "username": "operator"}
    admin.post("register", owner)
    observer(admin)
    print("Контрольный расчёт завершён.", flush=True)
    ctx = browser.new_context(viewport={"width": 1440, "height": 920}, locale="ru-RU")
    ctx.set_default_timeout(12000)
    faults = []

    def page(url):
        tab = ctx.new_page()
        tab.on("pageerror", lambda exc: faults.append(type(exc).__name__))
        tab.goto(url)
        return tab

    def screen(tab, name):
        tab.evaluate("document.fonts.ready")
        tab.locator(".toast").wait_for(state="hidden")
        assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
        assert tab.get_by_label("Одноразовый код", exact=True).count() == 0
        if screens:
            tab.screenshot(path=screens / (name + ".png"), full_page=True)

    desk = page(admin.url)
    sign_in(desk, owner)
    button(desk, "Участники").click()
    desk.get_by_text("Пока нет подтверждённых участников", exact=True).wait_for()
    button(desk, "Создать приглашение").click()
    code = desk.get_by_label("Одноразовый код", exact=True).input_value()
    assert len(code) == 32
    button(desk, "Закрыть и скрыть код").click()
    assert code not in desk.content()
    sites = []
    for client, role in [(shop, "shop"), (office, "office")]:
        tab = page(client.url)
        sites.append(tab)
        account = {**credentials(), "username": role + "_demo"}
        button(tab, "Участвовать по приглашению").click()
        agree = tab.get_by_role("checkbox")
        assert not agree.is_checked() and button(tab, "Продолжить").is_disabled()
        if client is office:
            tab.set_viewport_size({"width": 390, "height": 844})
        screen(tab, "consent-" + role)
        agree.check()
        button(tab, "Продолжить").click()
        tab.get_by_label("Код приглашения", exact=True).fill(code)
        tab.get_by_label("Логин", exact=True).fill(account["username"])
        tab.get_by_placeholder("Не меньше 15 символов").fill(account["password"])
        button(tab, "Подтвердить участие").click()
        tab.get_by_text("Участие подтверждено. Войдите с учебным паролем.", exact=True).wait_for()
        assert tab.get_by_placeholder("Введите пароль").input_value() == ""
        sign_in(tab, account)
        label(tab)
        button(tab, "Выйти").click()
        sign_in(tab, account)
        label(tab)
        assert button(tab, "Изменить").count() == 2
        screen(tab, "participant-" + role)
        print(f"{role} — отдельный аккаунт и два входа с отметками.", flush=True)

    def totals():
        report = admin.get("pilot-stats")
        if not report["cohorts"]:
            return False
        (batch,) = report["cohorts"]
        enrolled, main = batch["enrolled"], batch["primary"]
        assert sum(group["both"] for group in enrolled.values()) == 1
        assert main["difference"]["estimate"] is None
        return sum(main[g]["actions"] for g in ("A", "B")) == 2

    wait(totals)
    desk.bring_to_front()
    button(desk, "Обзор").click()
    button(desk, "Участники").click()
    desk.get_by_text("Оба сайта подключены", exact=True).wait_for()
    desk.get_by_text("Сравнение групп", exact=True).wait_for()
    screen(desk, "pilot")
    desk.set_viewport_size({"width": 390, "height": 844})
    wait(lambda: desk.locator(".rail").bounding_box()["x"] < -250)
    screen(desk, "pilot-narrow")
    a, b = sites
    button(a, "Отозвать согласие").click()
    button(a, "Остаться").click()
    assert len(admin.get("pilot")["invitations"]) == 1
    button(a, "Отозвать согласие").click()
    button(a, "Отозвать и удалить аккаунты").click()
    button(a, "Войти").wait_for()

    def erased():
        data = admin.get("pilot")
        return not data["invitations"] and not data["pending"] and removals_delivered(lab.home)

    wait(erased, 60)
    b.reload()
    button(b, "Войти").wait_for()
    assert not admin.get("pilot-stats")["cohorts"]
    assert not admin.get("events")["events"]
    assert not faults, faults
    ctx.close()


def check(channel=None, screens=None):
    if screens:
        screens.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ABM_")}
    env.update(
        ABM_PILOT_OPEN="1",
        ABM_PILOT_END=str(int(time.time()) + 3600),
        ABM_CONTACT="study@example.test",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
    )
    with patch.dict(os.environ, env, clear=True), tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        with Lab(home) as app, sync_playwright() as pw:
            app.start("all")
            browser = pw.chromium.launch(channel=channel)
            try:
                rehearse(browser, app, screens)
            finally:
                browser.close()
        check_storage(home)
    print("Проверены согласие, условия подсчёта и удаление данных на двух сайтах и в кабинете.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--channel")
    cli.add_argument("--screens", type=Path)
    opts = cli.parse_args()
    check(opts.channel, opts.screens)
