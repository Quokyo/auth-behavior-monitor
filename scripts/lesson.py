"""A debugger walkthrough of the same rules that the live console evaluates."""

from sentinel import rules

ACTION = {
    "allow": "разрешить",
    "notice": "отметить",
    "challenge": "запросить код",
    "deny": "отказать",
}


def walkthrough():
    # Только признаки. Нет настоящего адреса, логина, пароля или файлов аккаунта.
    home = dict(
        op="login",
        hour=10,
        sid="первый сеанс",
        ip="адрес 1",
        network="сеть 1",
        browser="Edge",
        os="Windows",
        device="desktop",
        region="RU-MOW",
    )
    moved = {**home, "sid": "второй сеанс", "ip": "адрес 2"}
    reading = {
        **home,
        "op": "read",
        "device": "phone",
        "browser": "Safari",
        "os": "iOS",
        "network": "сеть 2",
        "ip": "адрес 3",
    }
    cases = [
        ("Первый вход", home, []),
        ("Другой IP в той же сети", moved, [home]),
        ("В том же сеансе сменились сеть и устройство", reading, [home]),
    ]
    shop = rules.defaults("shop")
    office = rules.defaults("office")
    for title, event, history in cases:
        # Поставьте точку останова на следующей строке. F11 открывает сам расчёт.
        risk = rules.evaluate(event, history)
        score = risk["score"]
        at_shop = rules.respond(shop, event["op"], score)
        at_office = rules.respond(office, event["op"], score)
        yield title, event, risk, at_shop, at_office


def main():
    for title, event, risk, shop, office in walkthrough():
        print(f"\n{title}")
        points = rules.contributions(risk["features"])
        print(
            "  Признаки:",
            ", ".join(f"{rules.TITLES[k]} (+{v})" for k, v in points.items()) or "нет",
        )
        if len(points) > 1:
            print(
                "  Сумма до ограничения:",
                " + ".join(map(str, points.values())),
                "=",
                sum(points.values()),
            )
        print("  Балл:", risk["score"], "из 100. Это шкала правил, не вероятность.")
        print(
            "  Правило IP:",
            "не применяется"
            if event["op"] != "login"
            else "тревога"
            if risk["baseline"]
            else "нет тревоги",
        )
        print("  Магазин:", ACTION[shop], "· Бюро:", ACTION[office])
    print("\nЕсли анализатор не ответил, отдельно проверяется пятая колонка правил.")
    for site, title in (("shop", "Магазин"), ("office", "Бюро")):
        print(f"  {title}, вход:", ACTION[rules.respond(rules.defaults(site), "login", None)])
    print("Справка и вопросы к защите находятся в docs/defense.md.")


if __name__ == "__main__":
    main()
