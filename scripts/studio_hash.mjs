/** Both launch and offline checks use these exact relative names from the project root. */
import { createHash } from "node:crypto"
import { existsSync, readFileSync, readdirSync } from "node:fs"
import { join } from "node:path"

export function hash(names) {
  const h = createHash("sha256")
  for (const n of names.sort()) h.update(n).update("\0").update(readFileSync(n)).update("\0")
  return h.digest("hex")
}

export function matches(file, hash) {
  return existsSync(file) && readFileSync(file, "utf8") === hash
}

const packages = ["package.json", "package-lock.json"]
export const packageHash = () => hash([...packages])

export function webHash() {
  const sources = readdirSync("web", { recursive: true, withFileTypes: true })
    .filter((f) => f.isFile())
    .map((f) => join(f.parentPath, f.name))
  return hash([...packages, "tsconfig.json", ...sources])
}
