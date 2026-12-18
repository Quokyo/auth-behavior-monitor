"use strict"
const byId = (id) => document.getElementById(id)
const invoke = window.__TAURI_INTERNALS__.invoke
const LAST_URL = "abm.console.origin"
let local = true,
  running = false
function mode(isLocal) {
  local = isLocal
  byId("local").setAttribute("aria-pressed", String(local))
  byId("remote").setAttribute("aria-pressed", String(!local))
  byId("online").hidden = local
  byId("offline").hidden = !local
  byId("url").required = !local
  byId("url").disabled = local
  byId("start").textContent = local ? "Запустить стенд" : "Подключиться"
  byId("error").hidden = true
  if (!local) byId("url").focus()
}
function message(text, error = false) {
  const node = byId(error ? "error" : "activity")
  node.textContent = text
  node.hidden = !text
}
function show(data) {
  byId("version").textContent = "v" + data.version
  byId("picker").hidden = !!data.mode
  byId("session").hidden = !data.mode
  if (!data.mode) confirmLeave(false)
  if (data.mode) {
    byId("workspace-name").textContent = data.mode === "local" ? "Локальный стенд" : "Удалённый сервер"
    byId("endpoint").textContent =
      data.mode === "local"
        ? "Выберите окно или откройте адрес в браузере на этом компьютере."
        : "Проверьте адреса перед входом. Все три службы используют HTTPS."
    ;["console", "shop", "office"].forEach((id, i) => (byId(id).textContent = data.origins[i]))
  }
  if (data.error) message(data.error, true)
}
async function run(label, action) {
  if (running) return
  running = true
  message("", true)
  message(label)
  for (const node of document.querySelectorAll("button,input")) node.disabled = true
  try {
    await action()
    show(await invoke("status"))
  } catch (error) {
    message(String(error), true)
  } finally {
    running = false
    message("")
    for (const node of document.querySelectorAll("button,input")) node.disabled = false
    byId("url").disabled = local
  }
}
function confirmLeave(open) {
  byId("confirm").hidden = !open
  byId("leave").hidden = open
}
byId("local").onclick = () => mode(true)
byId("remote").onclick = () => mode(false)
byId("connect").onsubmit = (e) => {
  e.preventDefault()
  const origin = local ? null : byId("url").value.trim()
  run(local ? "Запускаем три службы…" : "Проверяем защищённое подключение…", async () => {
    await invoke("connect", { origin })
    if (!local) {
      if (byId("remember").checked) localStorage.setItem(LAST_URL, origin)
      else localStorage.removeItem(LAST_URL)
    }
  })
}
for (const button of document.querySelectorAll(".open")) {
  button.onclick = () =>
    run("Открываем окно…", () => invoke("show_workspace", { role: Number(button.dataset.role) }))
}
byId("leave").onclick = () => confirmLeave(true)
byId("cancel").onclick = () => confirmLeave(false)
byId("disconnect").onclick = () =>
  run("Закрываем рабочие окна…", async () => {
    await invoke("disconnect")
    confirmLeave(false)
  })
const saved = localStorage.getItem(LAST_URL)
byId("url").value = saved || ""
byId("remember").checked = !!saved
byId("remember").onchange = () => {
  if (!byId("remember").checked) localStorage.removeItem(LAST_URL)
}
mode(!saved)
async function update() {
  if (!running) {
    try {
      show(await invoke("status"))
    } catch {
      message("Окно подключения недоступно. Перезапустите приложение.", true)
    }
  }
}
window.addEventListener("focus", update)
update()
