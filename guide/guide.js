"use strict"
const $ = (selector) => document.querySelector(selector)
const $$ = (selector) => Array.from(document.querySelectorAll(selector))
const book = JSON.parse($("#data").textContent)
const tag = (name, text = "", cls = "") => {
  const item = document.createElement(name)
  if (text !== "") item.textContent = text
  if (cls) item.className = cls
  return item
}
const pad = (n) => String(n).padStart(2, "0")
const fileUrl = (path) => book.repo + "/blob/" + book.ref + "/" + path
const project =
  location.protocol === "file:" && !location.host && book.base ? new URL(book.base, location.href) : null
function vscode(path) {
  return "vscode://file" + project.pathname + path
}
$("#revision").textContent = book.ref === "main" ? "" : "· " + book.ref.slice(0, 7)
$("#history-link").href = fileUrl("docs/changes.md")
$("#about").onclick = () => $("#info").showModal()
if (!$("#fonts pre").textContent.trim()) $("#fonts").hidden = true
if (project) $("#editor-folder").href = vscode("")
else $("#editor-folder").hidden = true
function navigate() {
  const current = $$("main>section").find((s) => "#" + s.id === location.hash) || $("#risk")
  for (const section of $$("main>section")) section.hidden = section !== current
  for (const a of $$("nav a")) {
    if (a.hash === "#" + current.id) a.setAttribute("aria-current", "page")
    else a.removeAttribute("aria-current")
  }
  window.scrollTo(0, 0)
  const title = current.querySelector("h1")
  title.tabIndex = -1
  if (location.hash) title.focus({ preventScroll: true })
  document.title = title.textContent + " · Контур входа"
}
window.addEventListener("hashchange", navigate)

const presets = ["first-0-0", "login-1-0", "read-2-7", "read-2-15"]
const meaning = {
  allow: "Разрешить",
  notice: "Пропустить и отметить",
  challenge: "Запросить код",
  deny: "Отказать",
}
const fieldTitles = [
  "Тип устройства",
  "Операционная система",
  "Браузер",
  "Регион",
  "Время",
  "Ошибки при входе",
]
const values = [
  ["Компьютер", "Телефон"],
  ["Windows", "iOS"],
  ["Edge", "Safari"],
  ["Москва", "Париж"],
  ["10:00 UTC", "22:00 UTC"],
  ["Нет", "Три попытки"],
]
const op = $("#op"),
  net = $("#net"),
  offline = $("#down")
const fields = book.fields.map((key, i) => {
  const label = tag("label")
  const input = tag("input")
  input.type = "checkbox"
  input.id = key
  const name = tag("span", fieldTitles[i])
  const value = tag("span", "", "choice")
  label.append(input, name, value)
  $("#fields").append(label)
  return [input, value]
})
const svgNS = "http://www.w3.org/2000/svg"
function drawScale(score) {
  const svg = $("#scale")
  svg.replaceChildren()
  function draw(kind, attrs, text = "") {
    const item = document.createElementNS(svgNS, kind)
    for (const [name, value] of Object.entries(attrs)) item.setAttribute(name, value)
    if (text !== "") item.textContent = text
    svg.append(item)
  }
  const nums = [0, ...book.thresholds, 100]
  const x = (n) => 8 + 3.84 * n
  for (let i = 0; i < 4; i++)
    draw("rect", {
      x: x(nums[i]),
      y: 9,
      width: x(nums[i + 1]) - x(nums[i]) - 2,
      height: 7,
      fill: ["#71dac0", "#9ebef8", "#ffc56e", "#ff8c77"][i],
    })
  nums.forEach((n) =>
    draw(
      "text",
      {
        x: x(n),
        y: 37,
        fill: "#c2cde1",
        "text-anchor": n === 0 ? "start" : n === 100 ? "end" : "middle",
        "font-size": 13,
      },
      n,
    ),
  )
  if (score !== null)
    draw("circle", { cx: x(score), cy: 12.5, r: 6, fill: "#172137", stroke: "#fff", "stroke-width": 3 })
}
function choose(index) {
  const [mode, n, mask] = presets[index].split("-")
  op.value = mode
  net.value = n
  offline.checked = false
  fields.forEach(([box], i) => {
    box.checked = Boolean(Number(mask) & (1 << i))
  })
  update()
}
function update() {
  const fresh = op.value === "first"
  const read = op.value === "read"
  const down = offline.checked
  net.disabled = fresh || down
  let mask = 0
  if (fresh) net.value = "0"
  const isNet = Number(net.value)
  fields.forEach(([box, value], i) => {
    const absent = (fresh && i !== 5) || (read && i === 5)
    box.disabled = absent || down
    if (absent) box.checked = false
    if (box.checked) mask |= 1 << i
    value.textContent = absent
      ? read
        ? "Только при входе"
        : "Нет истории"
      : values[i][Number(box.checked)]
  })
  const key = op.value + "-" + isNet + "-" + mask
  const [score, raw, reasons, actions, baseline, band] = book.cases[key]
  const policy = down ? book.fallback[read ? 1 : 0][1] : actions
  $$("#risk .presets button").forEach((btn, i) =>
    btn.setAttribute("aria-pressed", String(key === presets[i] && !down)),
  )
  $("#reference").textContent = down
    ? "У площадки есть сохранённые правила. Сайт не получил своевременную оценку."
    : fresh
      ? "Профиля ещё нет. Первый вход сравнить не с чем."
      : "В истории один доверенный вход в 10:00 UTC из Москвы с компьютера Windows и браузера Edge."
  $("#score").replaceChildren(
    tag("strong", down ? "—" : score),
    tag("span", down ? "Без оценки" : "/ 100"),
  )
  $("#level").textContent = down ? "Резерв" : ["Низкий", "Повышенный", "Высокий", "Критический"][band]
  $("#level").className = down ? "" : "band" + band
  drawScale(down ? null : score)
  const formula = reasons.map((k) => book.points[k]).join(" + ")
  $("#sum").textContent = down
    ? "Пятый столбец матрицы решений"
    : reasons.length < 2
      ? reasons.length
        ? "Сработал один признак"
        : "Изменений не обнаружено"
      : formula + " = " + raw + (raw > 100 ? " → 100" : "")
  const list = $("#points")
  list.replaceChildren()
  if (!down)
    reasons.forEach((k) => list.append(tag("dt", book.titles[k]), tag("dd", "+" + book.points[k])))
  const decisions = $("#decision")
  decisions.replaceChildren()
  for (const [i, action] of policy.entries()) {
    const row = tag("div")
    const who = tag("span", i ? "Бюро" : "Модуль")
    who.append(tag("small", i ? "Активная защита" : "Наблюдение"))
    row.append(who, tag("strong", meaning[action], action))
    decisions.append(row)
  }
  $("#reason").textContent = down
    ? "Сайт применит резервное правило и отправит квитанцию. Если потерялся уже готовый ответ, исходная рекомендация может сохраниться в кабинете."
    : (raw > 100 ? "Сумма ограничена сотней. " : "") +
      (baseline === null
        ? "Базовое правило IP оценивает только вход и не проверяет чтение."
        : baseline
          ? "Одно правило нового IP подняло бы тревогу."
          : "IP остался прежним, поэтому базовое правило молчит.") +
      " Баллы не выражают вероятность."
}
$$("#risk .presets button").forEach((button, i) => (button.onclick = () => choose(i)))
$("#factors").onchange = update
choose(2)

function table(head, rows) {
  const wrap = tag("div", "", "table-wrap")
  const table = tag("table")
  const tr = table.createTHead().insertRow()
  head.forEach((label) => tr.append(tag("th", label)))
  const body = table.createTBody()
  rows.forEach((row) => {
    const tr = body.insertRow()
    row.forEach((v, i) => {
      const cell = tag(i ? "td" : "th", v)
      if (i === 0) cell.scope = "row"
      else cell.setAttribute("data-heading", head[i])
      if (v === "Не выполнено") cell.className = "fail"
      if (v === "Выполнено") cell.className = "pass"
      tr.append(cell)
    })
  })
  wrap.append(table)
  return wrap
}
$("#reserves").append(
  table(
    ["Операция", "Модуль", "Бюро", "Нет правил"],
    book.fallback.map(([op, p, absent]) => [op, ...p.map((x) => meaning[x]), meaning[absent[0]]]),
  ),
)
$("#reserve").onclick = () => $("#fallback").showModal()
function showStep(index) {
  $$("#sequence button").forEach((b, i) => b.setAttribute("aria-pressed", String(i === index)))
  const s = book.route[index]
  $("#step-title").textContent = s.title
  $("#step-text").textContent = s.text
  const target = s.path + ":" + s.line
  $("#filename").textContent = target
  $("#source").href = fileUrl(s.path) + "#L" + s.line + "-L" + (s.line + s.code.length - 1)
  if (project) $("#edit").href = vscode(target + ":1")
  else $("#edit").hidden = true
  $("#jump").textContent = "Быстрый переход в открытом проекте — Ctrl+P или ⌘P, затем " + target
  $("#code").replaceChildren(
    ...s.code.map((line, i) => {
      const row = tag("span", "", "code-row")
      const n = tag("span", s.line + i, "line-no")
      n.setAttribute("aria-hidden", "true")
      row.append(n, document.createTextNode(line || " "))
      return row
    }),
  )
  $("#code").scrollLeft = 0
  $("#question").open = false
  $("#question summary").textContent = s.question
  $("#question p").textContent = s.answer
  $("#copy").textContent = "Скопировать путь"
}
book.route.forEach((s, i) => {
  const b = tag("button")
  b.append(tag("span", i === 10 ? "F5" : pad(i + 1)), document.createTextNode(s.title))
  b.onclick = () => {
    showStep(i)
    if (matchMedia("(max-width: 760px)").matches) $("#excerpt").scrollIntoView()
  }
  $("#sequence").append(b)
})
$("#copy").onclick = async () => {
  const target = $("#filename").textContent
  try {
    await navigator.clipboard.writeText(target)
    $("#copy").textContent = "Путь скопирован"
  } catch {
    const range = document.createRange()
    range.selectNodeContents($("#filename"))
    const selected = window.getSelection()
    selected.removeAllRanges()
    selected.addRange(range)
    $("#copy").textContent = "Нажмите Ctrl+C или ⌘C"
  }
}
$("#lesson-go").onclick = () => showStep(10)
showStep(0)

book.profiles.forEach(([name, detail]) => $("#profiles").append(tag("dt", name), tag("dd", detail)))
const length = (label) => {
  const [m, s] = label.split(":").map(Number)
  return m * 60 + s
}
const stops = book.schedule.map(([time]) => length(time.split("–")[1]))
const total = stops.at(-1)
const fmt = (n) => Math.floor(n / 60) + ":" + pad(n % 60)
$("#target").textContent = "из " + fmt(total)
book.schedule.forEach(([time, action, words]) => {
  const row = tag("article", "", "stage")
  const info = tag("div")
  info.append(tag("h3", action), tag("p", words))
  row.append(tag("span", time), info)
  $("#stages").append(row)
})
let timer = null,
  elapsed = 0,
  start = 0
function tick() {
  const sec = Math.min(
    total,
    Math.floor((elapsed + (timer !== null ? performance.now() - start : 0)) / 1000),
  )
  $("#clock").textContent = fmt(sec)
  const active = stops.findIndex((end) => sec < end)
  $$(".stage").forEach((row, i) => row.classList.toggle("current", active === i))
  if (sec === total) {
    clearInterval(timer)
    timer = null
    elapsed = total * 1000
    $("#toggle").textContent = "Ещё раз"
  }
}
function reset() {
  if (timer !== null) clearInterval(timer)
  timer = null
  elapsed = 0
  $("#toggle").textContent = "Начать"
  tick()
}
$("#reset").onclick = reset
$("#toggle").onclick = () => {
  if (timer === null) {
    if (elapsed >= total * 1000) elapsed = 0
    start = performance.now()
    timer = setInterval(tick, 250)
    $("#toggle").textContent = "Пауза"
  } else {
    elapsed += performance.now() - start
    clearInterval(timer)
    timer = null
    $("#toggle").textContent = "Продолжить"
  }
  tick()
}
reset()
function results(i) {
  $$("#experiments button").forEach((btn, j) => btn.setAttribute("aria-pressed", String(i === j)))
  $("#validation").hidden = i !== 0
  $("#admission").hidden = i !== 1
  const protocol = $("#protocol")
  const suffix = i ? "-v2" : ""
  protocol.href = fileUrl("docs/study" + suffix + ".md")
  protocol.textContent = "Открыть протокол " + (i + 1) + " на GitHub ↗"
  const title = i ? "8 928 событий · 144 пары · зерно 8601" : "7 440 событий · 120 пар · зерно 224"
  const text = i
    ? "Вариант B заметил 388 из 432 смен пользователя и выдал 118 ложных тревог на 576 обычных чтений. У A проверки чтения нет."
    : "На обычных входах у B меньше ложных тревог. При чужих учётных данных B обнаружил 270 эпизодов из 360, A — 321 из 360."
  $("#findings").replaceChildren(
    tag("h2", title),
    table(["Итоговое испытание", "A · Новый IP", i ? "B · Два леса" : "B · Один лес"], book.proof[i]),
    tag("p", text),
  )
  const link = tag("a", "Открыть отчёт в репозитории ↗")
  link.target = "_blank"
  link.rel = "noreferrer"
  link.href = fileUrl("docs/experiment" + suffix + ".md")
  $("#findings").append(link)
}
$$("#experiments button").forEach((button, i) => (button.onclick = () => results(i)))
results(1)
$("#bounds").append(table(["Проверка допуска", "Оценка", "Граница", "Условие", "Результат"], book.gate))
const pool = [...book.quiz, ...book.route.map((item) => [item.question, item.answer])]
pool.forEach(([q, a], i) => {
  const detail = tag("details")
  detail.append(tag("summary", q), tag("p", a))
  if (i >= book.quiz.length) {
    const btn = tag("a", "Показать место в коде →")
    btn.href = "#trace"
    btn.onclick = () => showStep(i - book.quiz.length)
    detail.append(btn)
  }
  $("#questions").append(detail)
})
let draw = []
$("#next-question").onclick = () => {
  const items = $$("#questions details")
  if (!draw.length) draw = items.slice()
  const selected = draw.splice(Math.floor(Math.random() * draw.length), 1)[0]
  items.forEach((item) => {
    item.open = false
    item.classList.toggle("chosen", item === selected)
  })
  selected.querySelector("summary").focus({ preventScroll: true })
  selected.scrollIntoView({ block: "center" })
}
function sheetPage(title, number) {
  const page = tag("article", "", "leaf")
  const top = tag("div", "", "page-line")
  top.append(tag("strong", "Контур входа     /     ВКР № 224"), tag("span", number + " / 2"))
  page.append(top, tag("h1", title))
  $("#paper").append(page)
  return page
}
function note(page, title, value) {
  page.append(tag("h3", title), tag("p", value))
}
const first = sheetPage("План показа на 6 минут 40 секунд", 1)
first.append(
  tag(
    "p",
    "Выберите профиль 01. Войдите как владелец, проверьте исходные правила и подготовьте два свежих учебных аккаунта вне пилота. Не проецируйте пароли и QR-коды.",
  ),
)
first.append(tag("p", "9740   Кабинет     /     9741   Модуль     /     9742   Бюро", "page-ports"))
for (const [time, action, words] of book.schedule) {
  const row = tag("div", "", "paper-step")
  const body = tag("div")
  body.append(tag("strong", action), tag("p", words))
  row.append(tag("span", time), body)
  first.append(row)
}
const loc = book.route.at(-1)
note(
  first,
  "Как разобрать оценку в отладчике",
  loc.path +
    ":" +
    loc.line +
    "  ·  " +
    loc.code[0].trim() +
    "  ·  F11 войти, Shift+F11 выйти, F5 продолжить до yield. Здесь видны risk, at_shop и at_office. Оценки 8, 5, 100. До ограничения 116 в уроке и 141 при смене региона на Париж (+25).",
)
const second = sheetPage("Откуда берутся решения и цифры", 2)
note(
  second,
  "Как проходит запрос",
  "gate.login → gate.protected → bridge.decide → wire.sign → collector.classify → rules.evaluate → collector.recommend → rules.respond. На сайте gate.protected исполняет решение, затем bridge.finish → collector.report. Кабинет отдельно читает журнал через control.stream.",
)
note(
  second,
  "Что произойдёт при сбое",
  "При недоступности анализатора на входе магазин продолжит штатную проверку, бюро потребует код. У смены пароля в бюро резервное действие — отказ. Без политики доступен только выход. Отказ узла сайтов эта схема не компенсирует.",
)
second.append(
  tag("h3", "Протокол 1   /   7 440 событий   /   порог 65   /   зерно 224"),
  table(["На новых аккаунтах", "A · Новый IP", "B · Один лес"], book.proof[0]),
)
second.append(
  tag("h3", "Протокол 2   /   8 928 событий   /   вход 15, чтение 70   /   зерно 8601"),
  table(["На новых аккаунтах", "A · Новый IP", "B · Два леса"], book.proof[1]),
)
second.append(
  tag("h3", "Протокол 2   /   Проверка допуска на отдельной выборке"),
  table(["Показатель", "Оценка", "Граница", "Условие", "Решение"], book.gate),
)
note(
  second,
  "Какой вывод можно сделать",
  "В протоколе 1 у B обнаружено 75% эпизодов с чужими данными при ориентире 80%. В протоколе 2 нарушены оба условия по ложным тревогам. Модель оставлена для наблюдения. Данные синтетические. Эффективность на добровольцах неизвестна.",
)
second.append(
  tag(
    "p",
    "github.com/Quokyo/auth-behavior-monitor    ·    docs/changes.md    ·    " + book.ref.slice(0, 12),
    "page-ports",
  ),
)
$("#print").onclick = () => window.print()
navigate()
