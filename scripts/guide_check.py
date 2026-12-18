"""Exercise the actual standalone HTML without making external requests."""

import argparse
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import guide  # noqa: E402


def verify(channel=None):
    info = guide.content()
    errors = []
    requests = []
    with tempfile.TemporaryDirectory() as work, sync_playwright() as pw:
        # Simulate the documented layout relative to the project, without opening VS Code.
        target = Path(work) / "Защита.html"
        target.write_text(guide.build(guide.ROOT / "build" / target.name), "utf-8")
        browser = pw.chromium.launch(channel=channel)
        try:
            page = browser.new_page(
                offline=True, locale="ru-RU", viewport={"width": 1366, "height": 850}
            )
            page.on("pageerror", lambda e: errors.append(type(e).__name__))
            page.on("request", lambda r: requests.append(r.url.split(":", 1)[0]))
            page.set_default_timeout(5000)
            page.goto(target.as_uri())
            page.evaluate("document.fonts.ready")
            el = page.locator
            assert "116 → 100" in el("#sum").inner_text()
            for index, (score, alerts) in enumerate(((8, 0), (5, 0), (100, 1), (100, 1))):
                el("#risk .presets button").nth(index).click()
                assert int(el("#score strong").inner_text()) == score
                assert el("#decision .deny").count() == el("#decision .notice").count() == alerts
            assert "141 → 100" in el("#sum").inner_text()
            assert "10:00 UTC" in el("#reference").inner_text()
            el("#down").check()
            assert "не получил своевременную оценку" in el("#reference").inner_text()
            assert "Без оценки" in el("#score").inner_text() and not el("#points dt").count()
            assert el("#decision .challenge").count() == 1
            el("#reserve").click()
            assert el("#fallback tbody tr").count() == 7
            page.keyboard.press("Escape")
            el("#down").uncheck()
            # Select every valid combination through the controls and inspect rendered values.
            reports = page.evaluate(
                """
            keys => {
              const get = id => document.querySelector(id)
              const boxes = Array.from(document.querySelectorAll('#fields input'))
              return keys.map(key => {
                const [mode, net, mask] = key.split('-')
                get('#op').value = mode
                get('#net').value = net
                boxes.forEach((box,i) => { box.checked = Boolean(Number(mask) & (1 << i)) })
                get('#op').dispatchEvent(new Event('change', { bubbles:true }))
                return [
                  Number(get('#score strong').textContent),
                  Array.from(document.querySelectorAll('#points dd')).reduce((n,t) => n + Number(t.textContent),0),
                  Array.from(document.querySelectorAll('#decision strong'),x => x.className),
                ]
              })
            }""",
                list(info["cases"]),
            )
            for rendered, expected in zip(reports, info["cases"].values(), strict=True):
                assert rendered == [expected[0], expected[1], expected[3]]
            el("#lesson-go").click()
            el("#trace").wait_for(state="visible")
            assert "scripts/lesson.py" in el("#filename").inner_text()
            for index, step in enumerate(info["route"]):
                el("#sequence button").nth(index).click()
                line = step["line"]
                assert el("#edit").get_attribute("href").endswith(f"/{step['path']}:{line}:1")
                assert (
                    el("#source")
                    .get_attribute("href")
                    .endswith(f"/{step['path']}#L{line}-L{line + len(step['code']) - 1}")
                )
                assert el(".code-row").count() == len(step["code"])
            el('nav a[href="#results"]').click()
            # Repeat the transition so the original link and gate cannot leak into protocol 1.
            for i in (0, 1, 0, 1):
                choice = el("#experiments button").nth(i)
                choice.click()
                assert choice.get_attribute("aria-pressed") == "true"
                assert el("#experiments [aria-pressed=true]").count() == 1
                suffix = "-v2" if i else ""
                for selector, name in (("#protocol", "study"), ("#findings a", "experiment")):
                    assert el(selector).get_attribute("href").endswith(f"/docs/{name}{suffix}.md")
                assert f"протокол {i + 1}" in el("#protocol").inner_text()
                assert ("8 928" if i else "7 440") in el("#findings h2").inner_text()
                actual = el("#findings tbody tr").evaluate_all(
                    "rows => rows.map(r => Array.from(r.cells, c => c.textContent))"
                )
                assert actual == info["proof"][i]
                assert el("#admission").is_visible() == (i == 1)
                assert el("#validation").is_visible() == (i == 0)
                shown = el("#results").inner_text()
                if i:
                    assert "16,78%" in shown and "23,44%" in shown and "Порог 65" not in shown
                    assert el("#admission .fail:visible").count() == 2
                else:
                    assert "Порог 65" in shown and "235 из 288" in shown
                    assert "16,78%" not in shown and "23,44%" not in shown
            el('nav a[href="#quiz"]').click()
            el("#next-question").click()
            el("#questions .chosen summary").click()
            assert el("#questions details[open] p").is_visible()
            el('nav a[href="#talk"]').click()
            el("#toggle").click()
            assert el("#toggle").inner_text() == "Пауза"
            el("#toggle").click()
            assert el("#toggle").inner_text() == "Продолжить"
            el("#reset").click()
            assert el("#clock").inner_text() == "0:00"
            for width in (320, 390, 768, 1280):
                page.set_viewport_size({"width": width, "height": 820})
                for name in ("risk", "trace", "start", "talk", "results", "quiz"):
                    el(f'nav a[href="#{name}"]').click()
                    el(f"#{name} h1").wait_for(state="visible")
                    assert page.evaluate("document.documentElement.scrollWidth") <= width, (
                        name,
                        width,
                    )
            page.emulate_media(media="print")
            assert el(".leaf:visible").count() == 2 and not el("#layout").is_visible()
            route = el(".leaf").nth(1).inner_text()
            assert "gate.login → gate.protected → bridge.decide" in route
            assert "Протокол 2" in route and "порог 65" in route
            assert not errors and requests == ["file"], (errors, requests)
        finally:
            browser.close()
    print(
        "Практикум без сети, 290 примеров, 11 фрагментов, 6 разделов и 4 ширины экрана проверены."
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--channel", choices=("chrome", "msedge", "chromium"))
    verify(cli.parse_args().channel)
