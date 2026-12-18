/** Prepare an isolated Python environment and the same web build used by both clients. */
import { spawnSync } from "node:child_process"
import { createHash } from "node:crypto"
import { existsSync, mkdirSync, readFileSync, writeFileSync, readdirSync } from "node:fs"
import { homedir } from "node:os"
import { join } from "node:path"
import { fileURLToPath } from "node:url"

const root = fileURLToPath(new URL("../", import.meta.url))
const windows = process.platform === "win32"
const python = join(root, ".venv", windows ? "Scripts/python.exe" : "bin/python")
const cache = join(root, ".local", "studio")
const action = process.argv[2] || "prepare"
process.chdir(root)
mkdirSync(cache, { recursive: true, mode: 0o700 })
const env = { ...process.env, PYTHONUTF8: "1", PYTHONNOUSERSITE: "1" }
for (const name in env) if (name.startsWith("ABM_")) delete env[name]
delete env.PYTHONPATH
delete env.PYTHONHOME
delete env.VIRTUAL_ENV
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
  if (action === "install" || !matches(stamp, digest)) {
    run(python, ["-m", "pip", "install", "--disable-pip-version-check", "-r", "dev.txt"])
    run(python, ["-m", "pip", "check"])
    writeFileSync(stamp, digest)
  }
}
function hash(names) {
  const h = createHash("sha256")
  for (const n of names.sort()) h.update(n).update("\0").update(readFileSync(n)).update("\0")
  return h.digest("hex")
}
function matches(file, hash) {
  return existsSync(file) && readFileSync(file, "utf8") === hash
}
function build() {
  const modules = join(root, "node_modules", ".abm-deps")
  const inputs = ["package.json", "package-lock.json"]
  const packages = hash(inputs)
  if (
    action === "install" ||
    !matches(modules, packages) ||
    !existsSync("node_modules/vite/package.json")
  ) {
    npm("ci", "--no-audit", "--no-fund")
    writeFileSync(modules, packages)
  }
  const sources = readdirSync("web", { recursive: true, withFileTypes: true })
    .filter((f) => f.isFile())
    .map((f) => join(f.parentPath, f.name))
  const stamp = join(cache, "web.sha256")
  const digest = hash([...inputs, "tsconfig.json", ...sources])
  if (action === "install" || !matches(stamp, digest) || !existsSync("dist/index.html")) {
    npm("run", "build")
    writeFileSync(stamp, digest)
  }
}
try {
  if (Number(process.versions.node.split(".")[0]) !== 24)
    throw Error("Для проекта выбрана версия Node.js 24.")
  if (!["install", "prepare", "start", "test", "lesson", "pilot"].includes(action))
    throw Error("Неизвестный режим")
  preparePython()
  if (action === "lesson") run(python, ["-m", "scripts.lesson"])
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
    else if (action === "pilot") run(python, ["-m", "scripts.studio", "--pilot-demo"])
    else console.log("Окружение готово. В VS Code выберите «01 · Запустить три службы» и нажмите F5.")
  }
} catch (error) {
  console.error(error.message)
  process.exitCode = 1
}
