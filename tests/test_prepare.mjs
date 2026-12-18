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
