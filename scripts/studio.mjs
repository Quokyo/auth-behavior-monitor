/** Prepare an isolated Python environment and the same web build used by both clients. */
import { spawnSync } from "node:child_process"
import { existsSync, mkdirSync, writeFileSync } from "node:fs"
import { homedir } from "node:os"
import { join } from "node:path"
import { fileURLToPath } from "node:url"
import { checkPaths } from "./check_paths.mjs"
import { builtFiles, hash, matches, packageHash, uiInstalled, webHash } from "./studio_hash.mjs"

const root = fileURLToPath(new URL("../", import.meta.url))
const windows = process.platform === "win32"
const python = join(root, ".venv", windows ? "Scripts/python.exe" : "bin/python")
const cache = join(root, ".local", "studio")
const action = process.argv[2] || "prepare"
process.chdir(root)
const env = { ...process.env, PYTHONUTF8: "1", PYTHONNOUSERSITE: "1" }
for (const name in env) if (name.startsWith("ABM_")) delete env[name]
delete env.PYTHONPATH
delete env.PYTHONHOME
delete env.VIRTUAL_ENV
const installing = action === "install"
if (!installing) {
  env.PIP_NO_INDEX = "1"
  env.npm_config_offline = "true"
  env.npm_config_update_notifier = "false"
}
function needsSetup(reason) {
  throw Error(reason + " До показа выполните npm run setup с доступом к сети.")
}
function run(exe, args) {
  const child = spawnSync(exe, args, { stdio: "inherit", env })
  if (child.error) throw child.error
  if (child.status !== 0) process.exit(child.status || 1)
}
function npm(...args) {
  // All arguments are fixed literals below. No paths or user input go through cmd.exe.
  if (windows) run("cmd.exe", ["/d", "/s", "/c", "npm " + args.join(" ")])
  else run("npm", args)
}
function has314([binary, ...options]) {
  const r = spawnSync(
    binary,
    [...options, "-c", "import sys; sys.exit(sys.version_info[:2] != (3, 14))"],
    {
      stdio: "ignore",
      env,
      timeout: 10000,
    },
  )
  return r.status === 0
}
function preparePython() {
  if (!existsSync(python)) {
    if (existsSync(".venv"))
      throw Error("Папка .venv уже есть, но интерпретатор не найден. Проверьте окружение.")
    if (!installing) needsSetup("Отсутствует .venv.")
    const candidates = windows
      ? [["py", "-3.14"], ["python3.14"], ["python"]]
      : [["python3.14"], [join(homedir(), ".local", "bin", "python3.14")], ["python3"], ["python"]]
    const selected = candidates.find(has314)
    if (!selected)
      throw Error(
        "Нужен Python 3.14. Установите его по инструкции docs/vscode.md и перезапустите редактор.",
      )
    run(selected[0], [...selected.slice(1), "-m", "venv", ".venv"])
  }
  if (!has314([python]))
    throw Error("В .venv нужен именно Python 3.14. Проверьте версию в выбранном окружении.")
  const stamp = join(root, ".venv", ".abm-deps")
  const digest = hash(["dev.txt"])
  if (!installing && !matches(stamp, digest)) needsSetup("Изменились зависимости Python.")
  if (installing) {
    run(python, ["-m", "pip", "install", "--disable-pip-version-check", "-r", "dev.txt"])
    run(python, ["-m", "pip", "check"])
    writeFileSync(stamp, digest)
  }
}
function build() {
  const modules = join(root, "node_modules", ".abm-deps")
  const packages = packageHash()
  if (!installing && (!matches(modules, packages) || !uiInstalled()))
    needsSetup("Изменились или отсутствуют зависимости интерфейса.")
  if (installing) {
    npm("ci", "--ignore-scripts", "--no-audit", "--no-fund")
    writeFileSync(modules, packages)
  }
  mkdirSync(cache, { recursive: true, mode: 0o700 })
  const stamp = join(cache, "web.sha256")
  const digest = webHash()
  if (installing || !matches(stamp, digest) || !builtFiles()) {
    npm("run", "build")
    writeFileSync(stamp, digest)
  }
}
try {
  if (Number(process.versions.node.split(".")[0]) !== 24)
    throw Error("Для проекта выбрана версия Node.js 24.")
  if (
    ![
      "install",
      "prepare",
      "prepare-python",
      "start",
      "test",
      "lesson",
      "pilot",
      "guide",
      "rehearse",
    ].includes(action)
  )
    throw Error("Неизвестный режим")
  checkPaths(action)
  preparePython()
  if (action === "prepare-python") console.log("Среда Python готова.")
  else if (action === "lesson") run(python, ["-m", "scripts.lesson"])
  else if (action === "guide") run(python, ["-S", "-m", "scripts.guide"])
  else {
    build()
    if (action === "test") {
      run(python, ["-m", "pytest", "-q"])
      run(python, ["scripts/smoke.py"])
      run(python, ["scripts/resilience.py"])
      run(python, ["scripts/integration_check.py"])
      run(python, ["scripts/research_check.py", "--protocol", "2"])
      run(python, ["scripts/pilot_check.py"])
    } else if (action === "start") run(python, ["-m", "scripts.studio"])
    else if (action === "rehearse") run(python, ["scripts/defense_check.py", "--channel", "auto"])
    else if (action === "pilot") run(python, ["-m", "scripts.studio", "--pilot-demo"])
    else console.log("Окружение готово. В VS Code выберите «01 · Запустить три службы» и нажмите F5.")
  }
} catch (error) {
  console.error(error.message)
  process.exitCode = 1
}
