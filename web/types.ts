import type { PilotConfig } from "./Participation"

export type Service = "console" | "shop" | "office"
export type Site = Exclude<Service, "console">
export type Op = "login" | "read" | "address" | "order" | "document" | "password" | "logout"
export type Action = "allow" | "notice" | "challenge" | "deny"
export type User = {
  username: string
  owner: boolean
  role: string
  subject: string
  sid: string
  otp: boolean
  study: boolean
  scenario: string
}
export type State = {
  service: Service
  remote: boolean
  setup: boolean
  origins: Record<Service, string>
  csrf: string
  user: User | null
  version: string
  scenario: string
  pilot?: PilotConfig
  policy?: number | null
}
export type Observation = {
  site: Site
  eid: string
  subject: string
  sid: string
  op: Op
  at: string
  decision: Action | "unavailable"
  actual: Action | ""
  outcome: string
  version: number
  fallback: boolean
  trusted: boolean
  label: string
  review: string
  evaluation: {
    score: number | null
    reasons: string[]
    features: Record<string, number>
    support: number
    baseline: boolean | null
    pilot_alert?: boolean | null
    engine: string
    comparison?:
      | { run: number; status: "unavailable" }
      | {
          run: number
          status: "ok"
          engine: string
          score: number
          raw: number
          threshold: number
          alert: boolean
          reasons: string[]
          digest: string
          cluster: number
        }
    region_missing: boolean
  }
  context: {
    os: string
    browser: string
    device: string
    region: string | null
    simulated: boolean
    group: string
    failures: number
  }
}
export const names = { console: "Контур входа", shop: "Модуль", office: "Бюро" }
export const operations: Record<Op, string> = {
  login: "Вход",
  read: "Просмотр",
  address: "Адрес",
  order: "Заказ",
  document: "Документ",
  password: "Смена пароля",
  logout: "Выход",
}
export const actions = {
  allow: "Разрешить",
  notice: "Сообщить",
  challenge: "Подтвердить",
  deny: "Запретить",
  unavailable: "Нет оценки",
}
export const outcomes: Record<string, string> = {
  ok: "Разрешено",
  verified: "Подтверждено",
  pending: "Ждём ответ",
  waiting: "Ждём код",
  denied: "Запрещено",
  rejected: "Неудачный вход",
  closed: "Сеанс закрыт",
  expired: "Время истекло",
  forbidden: "Нет прав",
}
export const scenarios: Record<string, string> = {
  "": "Это устройство",
  home: "Обычный вход · Москва",
  travel: "Поездка · Санкт-Петербург",
  mobile: "Телефон · Москва",
  roaming: "Смена устройства · Париж",
}
export const stamp = (d: string, timeOnly = false) =>
  new Date(d).toLocaleString("ru-RU", {
    ...(timeOnly ? {} : { day: "2-digit", month: "short" }),
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  })
export function tone(e: Observation) {
  if (e.fallback) return "amber"
  if (e.actual === "deny" || e.decision === "deny" || e.review === "confirmed") return "red"
  if (e.actual === "notice" || e.actual === "challenge" || ["notice", "challenge"].includes(e.decision))
    return "amber"
  return e.outcome === "pending" ? "slate" : "green"
}
