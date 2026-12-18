"""Exercise the experiment screen in a real browser against a new, temporary local service."""

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright
from smoke import Lab, credentials, wait


def check(channel=None, screens=None):
    if screens:
        screens.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as home, Lab(home) as app, sync_playwright() as pw:
        app.start("all")
        admin, shop, _ = app.clients.values()
        wait(lambda: shop.get()["policy"])
        browser = pw.chromium.launch(channel=channel)
        tab = browser.new_page(viewport={"width": 1440, "height": 920}, locale="ru-RU")
        faults = []
        tab.on("pageerror", lambda e: faults.append(str(e)))
        tab.set_default_timeout(12000)

        def screen(label):
            tab.evaluate("document.fonts.ready")
            assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth"), label
            if screens:
                tab.locator(".toast").wait_for(state="hidden")
                tab.screenshot(path=screens / (label + ".png"))

        def button(name):
            return tab.get_by_role("button", name=name, exact=True)

        person = credentials()
        tab.goto(admin.url)
        tab.get_by_label("Логин", exact=True).fill("operator")
        tab.get_by_placeholder("Не меньше 15 символов").fill(person["password"])
        button("Создать кабинет").click()
        button("Эксперименты").click()
        seed = tab.get_by_label("Зерно", exact=True)
        assert seed.input_value() == "8601"
        seed.fill("-1")
        assert button("Запустить эксперимент").is_disabled()
        button("Вернуть 8601").click()
        button("Запустить эксперимент").click()
        tab.get_by_text("Протокол 2 · запуск № 1", exact=True).wait_for(timeout=180000)
        assert not faults, faults
        screen("groups")
        tab.get_by_text("Сравнить версии", exact=True).click()
        screen("compare-versions")
        tab.get_by_text("С потерями", exact=True).click()
        screen("laboratory")
        tab.set_viewport_size({"width": 390, "height": 844})
        wait(lambda: tab.locator(".rail").bounding_box()["x"] < -250)
        screen("laboratory-narrow")
        tab.set_viewport_size({"width": 1440, "height": 920})
        data = {}
        for label in ("Сводка", "Модель", "Журнал"):
            with tab.expect_download(timeout=60000) as outgoing:
                tab.get_by_role("link", name=label, exact=True).click()
            data[label] = outgoing.value.path().read_bytes()
        summary = json.loads(data["Сводка"])
        history = json.loads(data["Журнал"])
        assert summary == history["result"] and len(history["rows"]) == 8928
        assert hashlib.sha256(data["Модель"]).hexdigest() == summary["model_sha256"]
        button("Включить наблюдение").click()
        button("Отключить наблюдение").wait_for()
        site_account = credentials()
        shop.post("register", site_account)
        shop.post("scenario", {"name": "home"})
        assert shop.post("login", site_account)["decision"] == "allow"
        button("Обзор").click()
        tab.get_by_text("Разрешено", exact=True).first.click()
        comparison = tab.get_by_test_id("model-comparison")
        comparison.locator("summary").click()
        comparison.get_by_text("Исходный балл модели", exact=True).wait_for()
        assert summary["model_sha256"][:12] in comparison.inner_text()
        screen("comparison")
        tab.keyboard.press("Escape")
        button("Эксперименты").click()
        button("Отключить наблюдение").click()
        button("Включить наблюдение").wait_for()
        assert not faults, faults
        browser.close()
        print("PASS: live experiment, narrow layout, exports, inspector and model deactivation")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--channel")
    cli.add_argument("--screens", type=Path)
    opts = cli.parse_args()
    check(opts.channel, opts.screens)
