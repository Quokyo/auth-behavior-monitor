import assert from "node:assert/strict"
import { spawnSync } from "node:child_process"
import { once } from "node:events"
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync } from "node:fs"
import { createServer } from "node:net"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { test } from "node:test"
import { portState, python, validProfile } from "../scripts/doctor.mjs"

const source = (name) => new URL("../" + name, import.meta.url)
function scratch(t) {
  const dir = mkdtempSync(join(tmpdir(), "abm-doctor-"))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  return dir
}

test("A busy port is probed without sending traffic, then released", async (t) => {
  const server = createServer(() => assert.fail("unexpected connection"))
  t.after(() => server.close())
  server.listen(0, "127.0.0.1")
  await once(server, "listening")
  const { port } = server.address()
  assert.equal(await portState(port), "занят")
  server.close()
  await once(server, "close")
  assert.equal(await portState(port), "свободен")
  assert.equal(await portState(port), "свободен")
})

test("Missing and broken environments are distinct. A global Python is never substituted", (t) => {
  const dir = scratch(t)
  assert.match(python(dir).error, /не создана/)
  mkdirSync(join(dir, ".venv"))
  assert.match(python(dir).error, /нет интерпретатора/)
})

test("An empty project interpreter reports missing imports without pip or downloads", (t) => {
  const dir = scratch(t)
  copyFileSync(source("dev.txt"), join(dir, "dev.txt"))
  const command = process.platform === "win32" ? "python" : "python3.14"
  const venv = spawnSync(command, ["-I", "-B", "-m", "venv", "--without-pip", ".venv"], {
    cwd: dir,
    timeout: 15000,
    windowsHide: true,
  })
  assert.equal(venv.status, 0)
  const result = python(dir)
  assert.match(result.version, /^3\.14\./)
  assert.ok(result.failed.includes("django"))
  assert.ok(result.failed.includes("scikit-learn"))
})

test("The five real launch profiles link to prepare and rehearsal cleanup in this folder", () => {
  const { configurations } = JSON.parse(readFileSync(source(".vscode/launch.json"), "utf8"))
  const { tasks } = JSON.parse(readFileSync(source(".vscode/tasks.json"), "utf8"))
  for (const id of ["01", "02", "03", "04", "05"]) assert.ok(validProfile(id, configurations, tasks), id)
  const demo = configurations.find((p) => p.name.startsWith("05 "))
  demo.postDebugTask = "missing"
  assert.equal(validProfile("05", configurations, tasks), false)
  assert.ok(validProfile("02", configurations, tasks))
  configurations.find((p) => p.name.startsWith("01 ")).serverReadyAction.pattern = "wrong port"
  assert.equal(validProfile("01", configurations, tasks), false)
})

test("Incomplete checkout yields safe diagnostics without creating files", (t) => {
  const dir = scratch(t)
  mkdirSync(join(dir, "scripts"))
  for (const name of ["doctor.mjs", "studio_hash.mjs", "check_paths.mjs"])
    copyFileSync(source("scripts/" + name), join(dir, "scripts", name))
  const before = readdirSync(dir, { recursive: true })
  const result = spawnSync(process.execPath, ["scripts/doctor.mjs"], {
    cwd: dir,
    encoding: "utf8",
    windowsHide: true,
    timeout: 10000,
    env: { PATH: "", SystemRoot: process.env.SystemRoot, ABM_HOME: "hidden-value" },
  })
  assert.equal(result.status, 1)
  assert.equal(result.stderr, "")
  assert.ok(!result.stdout.includes(dir))
  assert.doesNotMatch(result.stdout, /hidden-value|ABM_HOME|Traceback/)
  assert.match(result.stdout, /npm не найдена/)
  assert.match(result.stdout, /\.vscode\/launch.json/)
  assert.match(result.stdout, /02 и 04 порты не нужны/)
  assert.deepEqual(readdirSync(dir, { recursive: true }), before)
})
