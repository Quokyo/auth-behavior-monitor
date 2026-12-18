import assert from "node:assert/strict"
import { spawnSync } from "node:child_process"
import {
  copyFileSync,
  existsSync,
  linkSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { test } from "node:test"

function copy(t) {
  const parent = mkdtempSync(join(tmpdir(), "abm-prepare-"))
  t.after(() => rmSync(parent, { recursive: true, force: true, maxRetries: 3 }))
  const dir = join(parent, "Тест показа")
  const other = join(parent, "Не удалять")
  mkdirSync(join(dir, "scripts"), { recursive: true })
  mkdirSync(other)
  writeFileSync(join(other, "proof"), "original")
  for (const name of [
    "scripts/studio.mjs",
    "scripts/studio_hash.mjs",
    "scripts/check_paths.mjs",
    "package.json",
    "package-lock.json",
    "dev.txt",
  ])
    copyFileSync(new URL("../" + name, import.meta.url), join(dir, name))
  const run = (args) =>
    spawnSync(process.execPath, args, {
      cwd: dir,
      encoding: "utf8",
      windowsHide: true,
      timeout: 10000,
      env: {
        PATH: "",
        SystemRoot: process.env.SystemRoot,
        PIP_NO_INDEX: "1",
        npm_config_offline: "true",
      },
    })
  return { dir, other, run }
}
function redirect(from, to) {
  symlinkSync(to, from, process.platform === "win32" ? "junction" : "dir")
}

test("Direct build guard rejects a redirected dist and accepts an ordinary folder", (t) => {
  const { dir, other, run } = copy(t)
  assert.equal(run(["scripts/check_paths.mjs"]).status, 0)
  mkdirSync(join(dir, "dist"))
  assert.equal(run(["scripts/check_paths.mjs"]).status, 0)
  rmSync(join(dir, "dist"), { recursive: true })
  redirect(join(dir, "dist"), other)
  const check = run(["scripts/check_paths.mjs"])
  assert.equal(check.status, 1)
  assert.match(check.stderr, /dist/)
  assert.equal(readFileSync(join(other, "proof"), "utf8"), "original")
})

for (const name of [".local", ".local/studio", ".venv", "node_modules", "dist", "build"]) {
  test("Reject redirected " + name + " before writing project files", (t) => {
    const { dir, other, run } = copy(t)
    if (name.includes("/")) mkdirSync(join(dir, ".local"))
    redirect(join(dir, name), other)
    const result = run(["scripts/studio.mjs", name === "build" ? "guide" : "install"])
    assert.equal(result.status, 1)
    assert.match(result.stderr, /обычн/)
    assert.equal(existsSync(join(other, "studio")), false)
    assert.equal(readFileSync(join(other, "proof"), "utf8"), "original")
  })
}

test("Installation refuses linked cache stamps", (t) => {
  const { dir, other, run } = copy(t)
  mkdirSync(join(dir, ".local", "studio"), { recursive: true })
  linkSync(join(other, "proof"), join(dir, ".local", "studio", "web.sha256"))
  const result = run(["scripts/studio.mjs", "install"])
  assert.equal(result.status, 1)
  assert.match(result.stderr, /web\.sha256/)
  assert.equal(readFileSync(join(other, "proof"), "utf8"), "original")
})
test("F5 on a fresh checkout never provisions a Python or downloads packages", (t) => {
  const { dir, run } = copy(t)
  for (const action of ["prepare", "prepare-python", "lesson", "guide", "start", "pilot", "test"]) {
    const result = run(["scripts/studio.mjs", action])
    assert.equal(result.status, 1)
    assert.match(result.stderr, /npm run setup/)
    for (const folder of [".venv", "node_modules", ".local", "dist"])
      assert.ok(!existsSync(join(dir, folder)))
  }
})

test("Python-only tasks need no UI and a stale install cannot trigger an update", (t) => {
  const { dir, run } = copy(t)
  const exe = process.platform === "win32" ? "python" : "python3.14"
  const venv = spawnSync(exe, ["-I", "-B", "-m", "venv", "--without-pip", ".venv"], {
    cwd: dir,
    timeout: 15000,
  })
  assert.equal(venv.status, 0)
  const stamp = join(dir, ".venv", ".abm-deps")
  writeFileSync(stamp, "stale")
  const old = run(["scripts/studio.mjs", "prepare-python"])
  assert.equal(old.status, 1)
  assert.match(old.stderr, /npm run setup/)
  assert.equal(readFileSync(stamp, "utf8"), "stale")
  const signed = run([
    "--input-type=module",
    "-e",
    "import {hash} from './scripts/studio_hash.mjs'; process.stdout.write(hash(['dev.txt']))",
  ])
  assert.equal(signed.status, 0)
  writeFileSync(stamp, signed.stdout)
  const only = run(["scripts/studio.mjs", "prepare-python"])
  assert.equal(only.status, 0, only.stderr)
  const ui = run(["scripts/studio.mjs", "prepare"])
  assert.equal(ui.status, 1)
  assert.match(ui.stderr, /npm run setup/)
  assert.equal(existsSync(join(dir, "node_modules")), false)
  assert.equal(existsSync(join(dir, "dist")), false)
})
