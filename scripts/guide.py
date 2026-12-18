"""Build a self-contained rehearsal from code, approved examples and the two reports.

Run python -S -m scripts.guide from the repository root. No site or user files are read.
"""

import argparse
import base64
import html
import json
import re
import subprocess
from pathlib import Path

from scripts import lesson
from sentinel import rules
from sentinel.revision import archive_revision

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "guide"
REPO = "https://github.com/Quokyo/auth-behavior-monitor"
# Each excerpt has an unambiguous source anchor. A changed anchor breaks the build.
STEPS = [
    (
        "Ввод на сайте",
        "web/client.tsx",
        'const r = await fetch("/api/" + path',
        11,
        "Кнопка вызывает API своей площадки. Браузер передаёт сеанс и признак защиты от подделки запроса. Для операций записи отправляет JSON.",
        "Кому пользователь доверяет пароль?",
        "Только своему сайту. У браузера нет ключа, которым сайт подписывает событие для анализатора.",
    ),
    (
        "Проверка пароля",
        "sentinel/gate.py",
        "def login(request, data):",
        10,
        "Сайт ограничивает частоту попыток и через Django проверяет учётные данные. Для неверного пароля можно зарегистрировать отказ. Разрешение от анализатора не заменяет проверку пароля.",
        "А если риск нулевой, а пароль неверный?",
        "Войти нельзя. За проверку личности и прав отвечает площадка.",
    ),
    (
        "Описание события",
        "sentinel/bridge.py",
        "def decide(observation,",
        13,
        "Сайт заменяет IP и подсеть метками с отдельным ключом. У события, сеанса и пользователя разные идентификаторы. Пароль, cookie и одноразовый код в событие не входят.",
        "Зачем разные идентификаторы?",
        "subject связывает действия аккаунта на сайте, sid относится к сеансу, eid отличает конкретное событие от повторной доставки.",
    ),
    (
        "Подпись запроса",
        "sentinel/wire.py",
        "def sign(key, site,",
        12,
        "Сервер подписывает тип сообщения, сайт, время и тело общим секретом площадки и анализатора. Проверку выполняет verify. В интернете поверх этого нужен HTTPS.",
        "Подпись скрывает содержимое?",
        "Нет. HMAC позволяет проверить целостность и знание общего секрета. Конфиденциальность канала обеспечивает TLS.",
    ),
    (
        "Выбор истории",
        "sentinel/collector.py",
        "def classify(site,",
        14,
        "Для правил берутся до 60 более ранних доверенных событий того же аккаунта на этом сайте за 30 дней. Час сравнивается по UTC. Модель отдельно получает историю вне текущего сеанса и контекст самого сеанса.",
        "Какая операция станет доверенной?",
        "Например, штатное разрешённое действие с баллом ниже 25 при выполнении остальных условий report. Резервный ответ не обучает профиль.",
    ),
    (
        "Оценка риска",
        "sentinel/rules.py",
        "prior = next((h for h in history",
        17,
        "Признак handoff сравнивает текущее чтение с последним доверенным действием в том же сеансе. Если вместе с сетью изменились устройство, ОС или браузер, прибавляется ещё 50 баллов. Итог ограничен сотней.",
        "Что произойдёт при замене IP в прежней сети?",
        "После одного доверенного входа при неизменных остальных условиях прибавится 5. Признак handoff останется нулевым.",
    ),
    (
        "Выбор реакции",
        "sentinel/rules.py",
        "def respond(policy,",
        10,
        "Для конкретной операции берётся ячейка матрицы. В наблюдении обычная тревога превращается в отметку. При недоступном анализаторе используется отдельный столбец.",
        "Как ведёт себя сайт без сохранённой политики?",
        "Разрешается выход. Остальные защищённые операции получают отказ, когда решение нельзя получить и нет подходящих правил.",
    ),
    (
        "Исполнение на сайте",
        "sentinel/gate.py",
        'if action == "deny":',
        13,
        "Сайт проверяет, не истекло ли подтверждение и не прекращён ли сеанс. При запрете он останавливает запрос. Для дополнительного подтверждения требуется заранее подключённый аутентификатор.",
        "Что изменит скрытие кнопки в браузере?",
        "Только отображение. Решение об исполнении принимает обработчик на сервере до вызова perform.",
    ),
    (
        "Сохранение результата",
        "sentinel/bridge.py",
        "def finish(ticket,",
        10,
        "Площадка ставит квитанцию в очередь. При сбое она повторяет доставку результата. Если очередь переполнена или срок доставки истёк, потеря учитывается отдельно.",
        "Может ли повторная доставка создать второй заказ?",
        "Очередь передаёт сообщение о результате. Операцию заказа она не вызывает. На стороне анализатора повтор различается по паре из сайта и eid.",
    ),
    (
        "Журнал дежурного",
        "sentinel/control.py",
        "def stream(request):",
        11,
        "Сервер ограничивает выборку доступными оператору сайтами. Журнал позволяет сравнить предложенное действие, фактическое исполнение и исход.",
        "Зачем разделять рекомендацию и итог?",
        "Код могли запросить, но пользователь не завершил проверку. При сбое сайт мог исполнить резервное правило вообще без оценки.",
    ),
    (
        "Точка останова",
        "scripts/lesson.py",
        "risk = rules.evaluate(event, history)",
        5,
        "Клавишей F9 поставьте точки останова на первой строке фрагмента и на yield. Запустите профиль 02 через F5. На первой точке изучите event и history. Через F11 войдите в расчёт, через Shift+F11 вернитесь. F10 выполняет строку.",
        "Как показать три результата подряд?",
        "Нажимайте F5 до каждой строки yield. Здесь risk, at_shop и at_office уже относятся к текущему примеру. До присваивания могут оставаться предыдущие значения. Ожидаемые баллы — 8, 5 и 100. В конце снимите обе точки через F9.",
    ),
]


def excerpt(item):
    title, path, anchor, count, text, question, answer = item
    lines = (ROOT / path).read_text("utf-8").splitlines()
    (index,) = [i for i, line in enumerate(lines) if line.lstrip().startswith(anchor)]
    return dict(
        title=title,
        path=path,
        line=index + 1,
        code=lines[index : index + count],
        text=text,
        question=question,
        answer=answer,
    )


# The UI selects an already evaluated example. It contains no copy of the scoring algorithm.
FIELDS = ["device", "os", "browser", "region", "hour", "failed"]
OPS = {
    "login": "Вход",
    "read": "Чтение",
    "order": "Заказ",
    "address": "Адрес",
    "document": "Документ",
    "password": "Смена пароля",
    "logout": "Выход",
}


def decisions(op, score, cached=True):
    return [
        rules.respond(rules.defaults(site) if cached else None, op, score) for site in rules.SITES
    ]


def table():
    (_, first, *_), (_, moved, *_), (_, read, *_) = lesson.walkthrough()
    changed = {**read, "region": "FR-IDF", "hour": 22, "failed": 3}
    result = {}
    for mode in ("first", "login", "read"):
        for net in range(1 if mode == "first" else 3):
            for mask in range(64 if mode != "read" else 32):
                # Before a first login we can only count failed attempts.
                if mode == "first" and mask not in (0, 32):
                    continue
                event = dict(first)
                if mode == "read":
                    event["op"] = "read"
                elif mode == "login":
                    event["sid"] = moved["sid"]
                if net:
                    event["ip"] = moved["ip"] if net == 1 else read["ip"]
                if net == 2:
                    event["network"] = read["network"]
                for i, key in enumerate(FIELDS):
                    if mask & (1 << i):
                        event["failures" if key == "failed" else key] = changed[key]
                risk = rules.evaluate(event, [] if mode == "first" else [first])
                score = risk["score"]
                pts = rules.contributions(risk["features"])
                result[f"{mode}-{net}-{mask}"] = [
                    score,
                    sum(pts.values()),
                    list(pts),
                    decisions(event["op"], score),
                    risk["baseline"] if event["op"] == "login" else None,
                    rules.band(score, rules.defaults("office")["thresholds"]),
                ]
    return result


def plain(value):
    return re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", value).replace("**", "").replace("`", "")


def rows(path):
    for line in (ROOT / "docs" / path).read_text("utf-8").splitlines():
        if line.startswith("| ") and line.endswith("|"):
            yield [plain(cell.strip()) for cell in line[1:-1].split("|")]


def measurements(path):
    data = [
        row
        for row in rows(path)
        if len(row) == 3
        and (row[0].startswith("Ложные тревоги на") or row[0].endswith(", обнаружено"))
    ]
    if len(data) < 4:
        raise ValueError(f"{path} expected four measurements")
    return data[:4]


def content():
    profiles = json.loads((ROOT / ".vscode/launch.json").read_text("utf-8"))["configurations"]
    names = [p["name"] for p in profiles]
    how = [row for row in rows("vscode.md") if row[0] in names]
    if [row[0] for row in how] != names:
        raise ValueError("docs/vscode.md does not match the debugger")
    timeline = [row for row in rows("defense.md") if re.match(r"\d+:\d+", row[0])]
    qa = (ROOT / "docs/defense.md").read_text("utf-8").split("## Что стоит суметь объяснить")[-1]
    return {
        "profiles": how,
        "schedule": timeline,
        "quiz": [[q, plain(a)] for q, a in re.findall(r"^\*\*(.+?\?)\*\* (.+)$", qa, re.M)],
        "proof": [measurements(p) for p in ("experiment.md", "experiment-v2.md")],
        "gate": [
            r
            for r in rows("experiment-v2.md")
            if len(r) == 5 and r[-1] in ("Выполнено", "Не выполнено")
        ],
        "route": [excerpt(item) for item in STEPS],
        "cases": table(),
        "titles": rules.TITLES,
        "fields": FIELDS,
        "points": rules.WEIGHTS,
        "thresholds": rules.defaults("office")["thresholds"],
        "fallback": [
            [OPS[op], decisions(op, None), decisions(op, None, False)] for op in rules.OPS
        ],
    }


def fonts():
    folder = ROOT / "node_modules/@fontsource/ibm-plex-sans"
    if not (folder / "LICENSE").is_file():
        return "", ""
    css = []
    for weight in (400, 600):
        for part, span in (
            ("latin", "U+0000-024F,U+2000-206F,U+20AC,U+2190-21FF"),
            ("cyrillic", "U+0400-045F,U+2116"),
        ):
            path = folder / f"files/ibm-plex-sans-{part}-{weight}-normal.woff2"
            data = base64.b64encode(path.read_bytes()).decode("ascii")
            css.append(
                "@font-face{font-family:Plex;font-weight:%d;unicode-range:%s;src:url(data:font/woff2;base64,%s) format('woff2')}"
                % (weight, span, data)
            )
    return "\n".join(css), html.escape((folder / "LICENSE").read_text("utf-8"))


def commit():
    if (ROOT / ".git").exists():
        try:

            def git(*args):
                return (
                    subprocess.check_output(
                        ["git", "-C", str(ROOT), "--git-dir=.git", "--work-tree=.", *args],
                        stderr=subprocess.DEVNULL,
                        timeout=4,
                    )
                    .decode()
                    .strip()
                )

            revision = git("rev-parse", "HEAD")
            paths = [item[1] for item in STEPS] + [
                "docs/defense.md",
                "docs/vscode.md",
                "docs/experiment.md",
                "docs/experiment-v2.md",
                "docs/study.md",
                "docs/study-v2.md",
                ".vscode/launch.json",
                "guide",
                "scripts/guide.py",
            ]
            if re.fullmatch(r"[a-f0-9]{40}", revision) and not git(
                "status", "--porcelain", "--", *paths
            ):
                return revision
        except OSError, UnicodeError, subprocess.SubprocessError:
            pass
    archived = archive_revision()
    return "main" if archived == "unknown" else archived


def build(destination):
    data = content()
    data["ref"] = commit()
    data["repo"] = REPO
    version = json.loads((ROOT / "package.json").read_text("utf-8"))["version"]
    if destination.parent.resolve() == ROOT / "build":
        data["base"] = "../"
    elif destination.parent.resolve() == ROOT.parent and ROOT.name == "auth-behavior-monitor":
        data["base"] = "auth-behavior-monitor/"
    else:
        data["base"] = None
    sheet, license_text = fonts()
    template = (GUIDE / "index.html").read_text("utf-8")
    fields = {
        "VERSION": html.escape(version),
        "MARK": base64.b64encode((ROOT / "web/mark.svg").read_bytes()).decode("ascii"),
        "CSS": sheet + "\n" + (GUIDE / "guide.css").read_text("utf-8"),
        "FONT_LICENSE": license_text,
        "SOURCE": json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace(
            "<", r"\u003c"
        ),
        "JS": (GUIDE / "guide.js").read_text("utf-8"),
    }
    for key, value in fields.items():
        marker = "@@" + key + "@@"
        if marker not in template:
            raise ValueError(f"Missing field {key}")
        template = template.replace(marker, value)
    return template


def main():
    parser = argparse.ArgumentParser(description="Собрать автономный практикум для защиты")
    parser.add_argument("--out", type=Path, default=ROOT / "build/Защита.html")
    args = parser.parse_args()
    file = args.out
    if file.suffix.lower() != ".html" or file.is_symlink():
        parser.error("Нужен обычный файл .html")
    page = build(file)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(page, "utf-8")
    print("Практикум готов. Откройте в браузере", file)


if __name__ == "__main__":
    main()
