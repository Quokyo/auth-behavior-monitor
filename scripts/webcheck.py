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
        revoking = False

        def inspect(msg):
            if msg.type != "error":
                return
            url = msg.location.get("url", "")
            # A background poll can reach the shop after revocation but before /state.
            if revoking and url == shop.url + "/api/account" and "401" in msg.text:
                return
            faults.append((url, msg.text))

        def page(client):
            tab = context.new_page()
            tab.set_default_timeout(12000)
            tab.on("pageerror", lambda e: faults.append(str(e)))
            tab.on("console", inspect)
            tab.goto(client.url)
            return tab

        def screenshot(tab, label):
            tab.evaluate("document.fonts.ready")
            assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth"), label
            if screens:
                tab.locator(".toast").wait_for(state="hidden")
                tab.screenshot(path=screens / (label + ".png"))

        def create(tab, d, button):
            tab.get_by_label("Логин", exact=True).fill(d["username"])
            tab.get_by_placeholder("Не меньше 15 символов").fill(d["password"])
            tab.get_by_role("button", name=button, exact=True).click()

        desk = page(admin)
        desk.get_by_text("Создайте кабинет").wait_for()
        assert desk.locator("html").get_attribute("data-app") == "console"
        assert desk.evaluate("getComputedStyle(document.documentElement).colorScheme") == "dark"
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
        desk.get_by_role("button", name="24 часа", exact=True).click()
        wait(lambda: desk.locator(".watch .bar").count() == 24)
        desk.get_by_role("button", name="30 минут", exact=True).click()
        wait(lambda: desk.locator(".watch .bar").count() == 30)
        screenshot(desk, "overview")
        desk.get_by_text("Разрешено", exact=True).first.click()
        desk.get_by_text("Правило нового IP").wait_for()
        screenshot(desk, "detail")
        desk.keyboard.press("Escape")
        desk.set_viewport_size({"width": 390, "height": 844})
        wait(lambda: desk.locator(".rail").bounding_box()["x"] < -250)
        screenshot(desk, "mobile")
        assert store.locator("html").get_attribute("data-app") == "shop"
        screenshot(store, "shop")
        store.get_by_role("button", name="В корзину · Наушники Wave 02").click()
        store.get_by_role("button", name="Увеличить количество").wait_for()
        store.get_by_role("button", name="Корзина", exact=False).first.click()
        store.get_by_label("Пункт выдачи", exact=True).select_option("park")
        store.get_by_role("button", name="Сделать основным").click()
        store.get_by_text("Пункт выдачи изменён").wait_for()
        screenshot(store, "cart")
        store.get_by_role("button", name="Оформить учебный заказ").click()
        store.get_by_text("К моим заказам").click()
        store.get_by_text("Показать заказы").click()
        store.get_by_text("Отменить заказ", exact=True).click()
        store.get_by_text("Подтвердить отмену").click()
        store.get_by_text("Отменён", exact=True).wait_for()
        store.get_by_role("button", name="Мой аккаунт").click()
        store.get_by_text("История доступа").wait_for()
        screenshot(store, "account")
        store.get_by_role("button", name="Каталог", exact=True).click()
        store.set_viewport_size({"width": 390, "height": 844})
        screenshot(store, "shop-narrow")
        team = page(office)
        team.get_by_text("Создать учебный аккаунт").click()
        create(team, credentials(), "Создать аккаунт")
        team.get_by_text("Аккаунт создан. Войдите с указанным паролем.").wait_for()
        team.get_by_role("button", name="Войти", exact=True).click()
        team.get_by_text("Первый день в команде", exact=True).wait_for()
        screenshot(team, "office")
        team.get_by_text("Новая заметка", exact=True).click()
        team.get_by_label("Название", exact=True).fill("Отчёт Орион")
        team.get_by_label("Содержание", exact=True).fill("Учебный текст 590")
        team.get_by_role("button", name="Сохранить", exact=True).click()
        team.get_by_text("Отчёт Орион", exact=True).click()
        team.get_by_text("Учебный текст 590").wait_for()
        with team.expect_download() as downloaded:
            team.get_by_text("Скачать .txt", exact=True).click()
        assert "Учебный текст 590" in downloaded.value.path().read_text("utf8")
        team.keyboard.press("Escape")
        team.set_viewport_size({"width": 390, "height": 844})
        screenshot(team, "office-narrow")
        team.get_by_role("button", name="Выйти", exact=True).click()
        team.get_by_role("button", name="Войти", exact=True).wait_for()
        desk.set_viewport_size({"width": 1440, "height": 920})
        desk.get_by_role("button", name="Все события", exact=True).click()
        desk.get_by_role("cell", name="Документ", exact=True).first.wait_for()
        desk.get_by_role("cell", name="Заказ", exact=True).first.wait_for()
        assert "Учебный текст 590" not in desk.locator("body").inner_text()
        screenshot(desk, "journal")
        desk.get_by_role("cell", name="Заказ", exact=True).first.click()
        desk.get_by_label("Статус проверки").select_option("working")
        desk.get_by_placeholder("Комментарий без личных данных").fill("Проверка учебного заказа")
        desk.get_by_text("Сохранить результат", exact=True).click()
        desk.get_by_text("Проверка учебного заказа", exact=True).wait_for()
        desk.keyboard.press("Escape")
        desk.get_by_role("button", name="Правила", exact=True).click()
        desk.get_by_role("button", name="Активная защита", exact=True).click()
        desk.get_by_label("Вход · сбой").select_option("notice")
        desk.get_by_label("Причина изменения").fill("Учебная проверка версии")
        desk.get_by_role("button", name="Сохранить версию", exact=True).click()
        desk.get_by_text("сайт подтвердил v2", exact=False).wait_for(timeout=25000)
        screenshot(desk, "policy")
        desk.get_by_role("button", name="Имитировать сбой").click()
        desk.get_by_role("button", name="Возобновить приём").click()
        desk.get_by_role("button", name="Профили", exact=True).click()
        desk.get_by_role("button", name="Модуль", exact=False).first.click()
        desk.get_by_text("Доверенные события").wait_for()
        desk.keyboard.press("Escape")
        desk.get_by_role("button", name="Сеансы", exact=True).click()
        screenshot(desk, "sessions")
        desk.get_by_text("Завершить сеанс", exact=True).first.click()
        revoking = True
        desk.get_by_text("Подтвердить отзыв", exact=True).click()
        store.get_by_role("button", name="Войти", exact=True).wait_for(timeout=25000)
        assert context.request.get(shop.url + "/api/account").status == 401
        desk.get_by_role("button", name="Аудит", exact=True).click()
        desk.get_by_text("Учебная проверка версии").wait_for()
        desk.get_by_role("button", name="Настройки", exact=True).click()
        desk.get_by_text("Мои сеансы", exact=True).wait_for()
        assert not faults, faults[:4]
        browser.close()
        print(
            "PASS: browser setup, login, purchase, cancellation, document, download, event inspector, mobile width, settings and session revocation"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--channel")
    args = parser.parse_args()
    check(args.screens, args.channel)
