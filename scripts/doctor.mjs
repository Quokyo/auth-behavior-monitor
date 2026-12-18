/** Offline F5 preflight. Never run tasks, package managers or the project itself. */
import { spawnSync } from "node:child_process"
import { accessSync, constants, existsSync, readFileSync, realpathSync, statSync } from "node:fs"
import { createServer } from "node:net"
import { delimiter, dirname, join, resolve } from "node:path"
import { fileURLToPath } from "node:url"
import { checkPaths } from "./check_paths.mjs"
import { builtFiles, hash, matches, packageHash, uiInstalled, webHash } from "./studio_hash.mjs"

const windows = process.platform === "win32"
const workspace = "${workspaceFolder}"
const posixPython = workspace + "/.venv/bin/python"
const windowsPython = workspace + "\\.venv\\Scripts\\python.exe"
const all = ["01", "02", "03", "04", "05"]
const modules = {
  django: "django",
  waitress: "waitress",
  pyotp: "pyotp",
  qrcode: "qrcode.image.svg",
  cryptography: "cryptography.fernet",
  numpy: "numpy",
  scipy: "scipy",
  "scikit-learn": "sklearn.ensemble",
}

function attempt(fn, fallback = false) {
  try {
    return fn()
  } catch {
    return fallback
  }
}
const read = (file) => attempt(() => readFileSync(file, "utf8"), "")
const json = (file) => attempt(() => JSON.parse(read(file)), null)
const present = (file) =>
  attempt(() => {
    const stat = statSync(file)
    return stat.isFile() && stat.size > 0
  })

// npm --version can create logs and use per-user configuration. Inspect its local installation only.
function npm() {
  for (const dir of (process.env.PATH ?? "").split(delimiter).filter(Boolean)) {
    const file = join(dir, windows ? "npm.cmd" : "npm")
    if (!present(file) || !attempt(() => accessSync(file, constants.X_OK) === undefined)) continue
    const base = dirname(attempt(() => realpathSync(file), file))
    const manifest = windows
      ? join(base, "node_modules/npm/package.json")
      : join(base, "../package.json")
    const pkg = json(manifest)
    return pkg?.name === "npm" && /^\d+\.\d+\.\d+$/.test(pkg.version) ? pkg.version : "найден"
  }
}

const probe = `
import importlib, importlib.metadata, json, os, sys
versions = {}
local = sys.prefix != sys.base_prefix and os.path.samefile(sys.prefix, ".venv")
if local and sys.version_info[:2] == (3, 14):
    for package, module in json.loads(sys.argv[1]).items():
        try:
            importlib.import_module(module)
            versions[package] = importlib.metadata.version(package)
        except Exception:
            pass
print(json.dumps([local, ".".join(map(str, sys.version_info[:3])), versions]))
`

export function python(root) {
  if (!existsSync(join(root, ".venv"))) return { error: "Среда .venv ещё не создана." }
  const exe = join(root, ".venv", windows ? "Scripts/python.exe" : "bin/python")
  if (!present(exe)) return { error: "В .venv нет интерпретатора Python 3.14." }
  const result = spawnSync(exe, ["-I", "-B", "-c", probe, JSON.stringify(modules)], {
    cwd: root,
    encoding: "utf8",
    windowsHide: true,
    timeout: 30000,
    env: { SystemRoot: process.env.SystemRoot, OPENBLAS_NUM_THREADS: "1", OMP_NUM_THREADS: "1" },
  })
  const data = attempt(() => JSON.parse(result.stdout))
  const [local, version, found] = Array.isArray(data) ? data : []
  if (
    result.status !== 0 ||
    local !== true ||
    typeof version !== "string" ||
    !/^\d+\.\d+\.\d+$/.test(version) ||
    !found
  )
    return { error: "Среда .venv не ответила или повреждена. Проверьте проектный Python." }
  if (!version.startsWith("3.14.")) return { error: `В .venv Python ${version}. Нужен Python 3.14.` }
  const pins = new Map(
    [...read(join(root, "dev.txt")).matchAll(/^([\w-]+)==([\d.]+)/gm)].map(([, k, v]) => [k, v]),
  )
  const failed = Object.keys(modules).filter((key) => !found[key] || pins.get(key) !== found[key])
  return { version, failed }
}

function built() {
  return builtFiles() && matches(".local/studio/web.sha256", webHash())
}

const same = (x, y) => JSON.stringify(x) === JSON.stringify(y)

export function validProfile(id, profiles, tasks) {
  const found = profiles.filter((p) => p.name?.startsWith(id + " "))
  if (found.length !== 1) return false
  const [p] = found
  const task = (label) =>
    tasks.find((t) => t.label === label && t.type === "process" && t.options?.cwd === workspace)
  const before = task(p.preLaunchTask)
  const after = task(p.postDebugTask)
  const module = { "02": "lesson", "04": "experiment" }[id] ?? "studio"
  const home = id === "05" ? ".local/rehearsal" : ".local/studio/data"
  const base = id === "01" ? 9740 : id === "05" ? 9840 : null
  return (
    p.type === "debugpy" &&
    p.request === "launch" &&
    p.cwd === workspace &&
    p.python === posixPython &&
    p.windows?.python === windowsPython &&
    p.env?.ABM_PUBLIC === "0" &&
    p.env.ABM_HOME === workspace + "/" + home &&
    p.module === "scripts." + module &&
    present(new URL("./" + module + ".py", import.meta.url)) &&
    p.subProcess === (id === "03") &&
    p.console === (id === "03" ? "integratedTerminal" : "internalConsole") &&
    same(p.args ?? [], { "04": ["--seed", "224", "--brief"], "05": ["--pilot-demo"] }[id] ?? []) &&
    before?.command === "node" &&
    same(before.args, [
      "scripts/studio.mjs",
      ["02", "04"].includes(id) ? "prepare-python" : "prepare",
    ]) &&
    (id !== "05" ||
      (after?.command === posixPython &&
        after.windows?.command === windowsPython &&
        same(after.args, ["-m", "scripts.studio", "--finish-demo"]))) &&
    (base
      ? p.serverReadyAction?.action === "openExternally" &&
        p.serverReadyAction.uriFormat === "%s" &&
        p.serverReadyAction.pattern === `Кабинет готов (http://127\\.0\\.0\\.1:${base})`
      : !p.serverReadyAction)
  )
}

// Probe by binding to loopback. Never send requests or stop the existing listener.
export function portState(port) {
  return new Promise((done) => {
    const server = createServer((client) => client.destroy())
    server.once("error", (e) => done(e.code === "EADDRINUSE" ? "занят" : "недоступен"))
    server.listen({ host: "127.0.0.1", port, exclusive: true }, () =>
      server.close(() => done("свободен")),
    )
  })
}

async function main() {
  const blocked = new Set()
  const sites = ["01", "03", "05"]
  function check(ok, text, ids = all) {
    if (!ok) ids.forEach((id) => blocked.add(id))
    console.log(ok ? "[OK]" : "[!]", text)
  }

  console.log("Проверка перед показом · без сети и установки пакетов")
  const node = process.versions.node
  const manager = npm()
  check(node.startsWith("24."), `Node.js ${node}${node.startsWith("24.") ? "" : ". Нужна версия 24."}`)
  check(manager, manager ? "npm " + manager : "Команда npm не найдена.", sites)
  const pythonPath = attempt(() => {
    checkPaths("prepare-python")
    return true
  })
  const paths = attempt(() => {
    checkPaths("prepare")
    return true
  })
  if (!paths)
    check(false, "Проверьте папки проекта и метки. Нужны обычные каталоги и файлы без ссылок.", sites)
  const py = pythonPath ? python(process.cwd()) : { error: "Проверьте путь .venv и метку пакетов." }
  const fresh = pythonPath && attempt(() => matches(".venv/.abm-deps", hash(["dev.txt"])))
  check(
    !py.error && fresh,
    py.error ??
      `.venv · Python ${py.version} · ${fresh ? "отметка установки актуальна" : "нужна подготовка по dev.txt"}`,
  )
  if (!py.error) {
    const failed = py.failed
    const affected = [...sites]
    if (failed.some((key) => ["numpy", "scipy", "scikit-learn"].includes(key))) affected.push("04")
    check(
      !failed.length,
      failed.length
        ? "Проверьте установку и версии пакетов " + failed.join(", ")
        : `Загрузились все ${Object.keys(modules).length} обязательных пакетов Python.`,
      affected,
    )
  }
  const deps = paths && attempt(() => matches("node_modules/.abm-deps", packageHash()) && uiInstalled())
  check(
    deps,
    deps ? "node_modules соответствует файлам проекта." : "Нужно подготовить зависимости интерфейса.",
    sites,
  )
  const web = paths && attempt(built)
  check(
    web,
    web
      ? "Интерфейс в dist собран, файлы страницы на месте."
      : "Сборка интерфейса устарела или неполна.",
    sites,
  )
  if (py.error && existsSync(".venv"))
    console.log("Восстановите Python 3.14 в .venv по инструкции docs/vscode.md.")
  else if (py.error || !fresh || !deps || py.failed?.length)
    console.log("До показа при доступе к сети выполните npm run setup.")
  else if (!web) console.log("Выполните node scripts/studio.mjs prepare для пересборки.")

  const tasks = json(".vscode/tasks.json")?.tasks
  const profiles = json(".vscode/launch.json")?.configurations
  const prepared =
    Array.isArray(tasks) &&
    ["prepare", "prepare-python"].every((mode) =>
      tasks.some((t) => t?.command === "node" && same(t.args, ["scripts/studio.mjs", mode])),
    ) &&
    present("scripts/studio.mjs") &&
    present("scripts/studio_hash.mjs") &&
    present("scripts/check_paths.mjs")
  check(
    prepared,
    ".vscode/tasks.json · " + (prepared ? "задача подготовки найдена" : "проверьте задачу подготовки"),
  )
  const bad = all.filter((id) => !attempt(() => validProfile(id, profiles, tasks)))
  check(
    !bad.length,
    ".vscode/launch.json · " +
      (bad.length ? "проверьте профили " + bad.join(", ") : "все 5 профилей связаны с задачами"),
    bad,
  )
  for (const [base, ids] of [
    [9740, ["01", "03"]],
    [9840, ["05"]],
  ]) {
    const states = await Promise.all([0, 1, 2].map((n) => portState(base + n)))
    const busy = states.flatMap((s, i) => (s === "свободен" ? [] : [`${base + i} ${s}`]))
    check(
      !busy.length,
      `${ids.join(", ")} · ${busy.length ? busy.join(", ") : `порты ${base}–${base + 2} свободны`}`,
      ids,
    )
    if (busy.length)
      console.log("Если этот профиль уже запущен, завершите отладку перед повторным запуском.")
  }
  console.log(
    "Для 02 и 04 порты не нужны. Для F5 проверьте в VS Code расширения Python и Python Debugger.",
  )
  const ready = all.filter((id) => !blocked.has(id))
  console.log(
    ready.length
      ? "Готовы по локальной проверке " + ready.join(", ")
      : "Сначала устраните замечания выше.",
  )
  process.exitCode = blocked.size ? 1 : 0
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    process.chdir(fileURLToPath(new URL("../", import.meta.url)))
    await main()
  } catch {
    console.error("Не удалось завершить проверку. Проверьте доступ к файлам проекта.")
    process.exitCode = 1
  }
}
