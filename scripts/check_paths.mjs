/** Reject redirected write targets, including a Windows junction, before setup or Vite cleanup. */
import { lstatSync } from "node:fs"
import { resolve } from "node:path"
import { fileURLToPath } from "node:url"

function ordinary(path, directory) {
  const stat = lstatSync(path, { throwIfNoEntry: false })
  if (!stat) return
  const ok = directory ? stat.isDirectory() : stat.isFile() && stat.nlink === 1
  if (!ok || stat.isSymbolicLink())
    throw Error("Проверьте " + path + ". Нужны обычные файлы и каталоги без ссылок.")
}

export function checkPaths(action) {
  const files = [".venv/.abm-deps"]
  const dirs = [".venv"]
  if (action === "guide") {
    dirs.push("build")
    files.push("build/Защита.html")
  } else if (!["lesson", "prepare-python"].includes(action)) {
    dirs.push(".local", ".local/studio", "dist", "node_modules")
    files.push(".local/studio/web.sha256", "node_modules/.abm-deps")
  }
  for (const dir of dirs) ordinary(dir, true)
  for (const file of files) ordinary(file, false)
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    ordinary("dist", true)
  } catch (error) {
    console.error(error.message)
    process.exitCode = 1
  }
}
