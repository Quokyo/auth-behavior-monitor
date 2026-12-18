/** Both launch and offline checks use these exact relative names from the project root. */
import { createHash } from "node:crypto"
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs"
import { join } from "node:path"

export function hash(names) {
  const h = createHash("sha256")
  for (const n of names.sort()) h.update(n).update("\0").update(readFileSync(n)).update("\0")
  return h.digest("hex")
}

export function matches(file, hash) {
  return existsSync(file) && readFileSync(file, "utf8") === hash
}

function present(name) {
  const stat = statSync(name, { throwIfNoEntry: false })
  return stat?.isFile() && stat.size > 0
}

export function uiInstalled() {
  return ["vite", "typescript", "react", "react-dom"].every((key) =>
    present("node_modules/" + key + "/package.json"),
  )
}

export function builtFiles() {
  if (!present("dist/index.html")) return false
  const html = readFileSync("dist/index.html", "utf8")
  const links = [...html.matchAll(/(?:src|href)="\/assets\/([\w.-]+)"/g)].map((m) => m[1])
  return (
    html.includes('data-app="service"') &&
    links.some((f) => f.endsWith(".js")) &&
    links.some((f) => f.endsWith(".css")) &&
    links.every((f) => present(join("dist", f)))
  )
}

const packages = ["package.json", "package-lock.json"]
export const packageHash = () => hash([...packages])

export function webHash() {
  const sources = readdirSync("web", { recursive: true, withFileTypes: true })
    .filter((f) => f.isFile())
    .map((f) => join(f.parentPath, f.name))
  return hash([...packages, "tsconfig.json", ...sources])
}
