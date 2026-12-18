"""Exercise the actual production UI on localhost, with a disposable profile."""

import argparse
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright
from smoke import Lab, credentials, wait


def check(screens=None, channel=None):
    if screens:
        screens.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as home, Lab(home) as lab, sync_playwright() as pw:
        lab.start("all")
        admin, shop, office = lab.clients.values()
        wait(lambda: shop.get()["policy"] and office.get()["policy"])
        browser = pw.chromium.launch(channel=channel)
        context = browser.new_context(viewport={"width": 1440, "height": 920}, locale="ru-RU")
        faults = []

        def page(client):
            tab = context.new_page()
            tab.set_default_timeout(12000)
            tab.on("pageerror", lambda e: faults.append(str(e)))
            tab.on("console", lambda msg: faults.append(msg.text) if msg.type == "error" else None)
            tab.goto(client.url)
            return tab

        def screenshot(tab, label):
            tab.evaluate("document.fonts.ready")
            assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth"), label
            if screens:
                tab.screenshot(path=screens / (label + ".png"))

        def create(tab, d, button):
            tab.get_by_label("Логин", exact=True).fill(d["username"])
            tab.get_by_placeholder("Не меньше 15 символов").fill(d["password"])
            tab.get_by_role("button", name=button, exact=True).click()

        desk = page(admin)
        desk.get_by_text("Создайте кабинет").wait_for()
        screenshot(desk, "setup")
        create(desk, credentials(), "Создать кабинет")
        desk.get_by_text("Обзор защиты").wait_for()
        screenshot(desk, "initial")
        store = page(shop)
        store.get_by_text("Создать учебный аккаунт").click()
        create(store, credentials(), "Создать аккаунт")
        store.get_by_text("Аккаунт создан. Войдите с указанным паролем.").wait_for()
        store.get_by_role("button", name="Войти", exact=True).click()
        store.get_by_role("button", name="Выйти", exact=True).wait_for()
        desk.get_by_text("Разрешено", exact=True).first.wait_for()
        screenshot(desk, "overview")
        desk.get_by_text("Разрешено", exact=True).first.click()
        desk.get_by_text("Правило нового IP").wait_for()
        screenshot(desk, "detail")
        desk.keyboard.press("Escape")
        desk.set_viewport_size({"width": 390, "height": 844})
        wait(lambda: desk.locator(".rail").bounding_box()["x"] < -250)
        screenshot(desk, "mobile")
        store.get_by_role("button", name="Выйти", exact=True).click()
        store.get_by_role("button", name="Войти", exact=True).wait_for()
        assert not faults, faults[:4]
        browser.close()
        print("PASS: browser setup, login, dashboard, event inspector, mobile width and logout")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--channel")
    args = parser.parse_args()
    check(args.screens, args.channel)
