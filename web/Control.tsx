import { useState } from "react"
import {
  AlertTriangle,
  Ban,
  Check,
  ChevronRight,
  CirclePause,
  History,
  Monitor,
  Play,
  RotateCcw,
  Save,
  ShieldCheck,
  UserPlus,
} from "lucide-react"
import { useApp, useRead, Modal, Warning } from "./client"
import { SiteIcon, Pill, Empty, EventTable } from "./Dashboard"
import { Account, type AccountData } from "./Account"
import { Password } from "./main"
import {
  actions,
  names,
  operations,
  stamp,
  type Action,
  type Site,
  type Observation,
  type Op,
} from "./types"
import "./control.css"

type Policy = {
  mode: "active" | "observe"
  thresholds: number[]
  matrix: Record<Exclude<Op, "logout">, Action[]>
}
type Version = { version: number; rules: Policy; created: string }
type Terminal = {
  subject: string
  sid: string
  os: string
  browser: string
  started: number
  last: number
  expires: number
}
type Stop = { sid: string; created: string; confirmed: string | null }
type Log = { verb: string; at: string; site: Site | ""; ref: string; actor: string; note: string }
type Operator = { username: string; sites: Site[]; active: boolean; otp: boolean; last: string | null }
export type Peer = {
  site: Site
  current: number
  active: number
  heartbeat: string | null
  connected: boolean
  paused: boolean
  queue: number | null
  lost: number | null
  sessions: Terminal[]
  count: number
  policies: Version[]
  stops: Stop[]
}
export type Control = { sites: Peer[]; audit: Log[]; operators?: Operator[] }

const reviewNames: Record<string, string> = {
  new: "Новое",
  working: "На проверке",
  confirmed: "Инцидент подтверждён",
  cleared: "Штатное действие",
}
const verbs: Record<string, string> = {
  setup: "Первый запуск",
  experiment: "Повторён эксперимент",
  observe_model: "Включено наблюдение модели",
  disable_model: "Отключено наблюдение модели",
  login: "Вход",
  logout: "Выход",
  publish: "Изменение правил",
  stop: "Запрос завершения сеанса",
  pause: "Имитация сбоя",
  resume: "Возобновление работы",
  operator_created: "Новый оператор",
  operator_enabled: "Доступ включён",
  operator_disabled: "Доступ отключён",
  enable_totp: "Подключение TOTP",
  end_own: "Закрытие своего сеанса",
  change_password: "Смена пароля",
}
export function ServiceStatus({ item }: { item: Peer }) {
  return (
    <Pill
      color={
        item.paused
          ? "amber"
          : !item.connected
            ? "slate"
            : item.active !== item.current
              ? "amber"
              : "green"
      }
    >
      {item.paused
        ? "Пауза"
        : !item.connected
          ? "Нет связи"
          : item.current !== item.active
            ? "Применяется"
            : "На связи"}
    </Pill>
  )
}
export function Policies({ items }: { items: Peer[] }) {
  const [id, select] = useState<Site>()
  const current = items.find((i) => i.site === id) || items[0]
  if (!current) return null
  return (
    <>
      <div className="chooseSites">
        {items.map((i) => (
          <button key={i.site} className={current === i ? "picked" : ""} onClick={() => select(i.site)}>
            <SiteIcon site={i.site} />
            <div>
              <b>{names[i.site]}</b>
              <span>
                {i.policies[0].rules.mode === "active" ? "Активная защита" : "Наблюдение"} · v{i.current}
              </span>
            </div>
            <ServiceStatus item={i} />
          </button>
        ))}
      </div>
      <EditPolicy key={current.site + current.current} site={current} />
    </>
  )
}
function EditPolicy({ site: s }: { site: Peer }) {
  const { send, online, busy, state } = useApp()
  const original = s.policies[0].rules
  const [form, set] = useState(original),
    [reason, justify] = useState(""),
    [restore, back] = useState<number>()
  const t = form.thresholds
  const valid = 0 < t[0] && t[0] < t[1] && t[1] < t[2] && t[2] <= 100 && t.every(Number.isInteger)
  const changed = JSON.stringify(original) !== JSON.stringify(form)
  const disabled = busy || !online
  const selected = s.site
  function change(op: Exclude<Op, "logout">, i: number, v: Action) {
    back(undefined)
    set({
      ...form,
      matrix: { ...form.matrix, [op]: form.matrix[op].map((current, j) => (j === i ? v : current)) },
    })
  }
  function reset() {
    back(undefined)
    set(original)
    justify("")
  }
  return (
    <>
      <section className="panel pad stack">
        <div className="between">
          <div>
            <h2>{names[selected]} · правила защиты</h2>
            <p className="small">
              Опубликована v{s.current} · сайт подтвердил{" "}
              {s.active ? "v" + s.active : "пока ни одной версии"}
            </p>
          </div>
          <div className="segmented">
            {(["observe", "active"] as const).map((m) => (
              <button
                key={m}
                className={form.mode === m ? "on" : ""}
                onClick={() => {
                  back(undefined)
                  set({ ...form, mode: m })
                }}
              >
                {m === "active" ? "Активная защита" : "Наблюдение"}
              </button>
            ))}
          </div>
        </div>
        <p>
          {form.mode === "active"
            ? "Для каждого уровня риска применяется выбранное действие."
            : "Во время наблюдения все ограничения по баллу превращаются в уведомления."}{" "}
          Правила при сбое действуют в обоих режимах. Пароль, права доступа и обязательные коды проверяет
          сайт. Выход доступен всегда.
        </p>
        <div className="thresholds">
          {["Повышенный", "Высокий", "Критический"].map((label, i) => (
            <label key={label}>
              {label} от
              <input
                aria-label={label + " от"}
                type="number"
                min={1}
                max={100}
                value={t[i]}
                onChange={(e) => {
                  back(undefined)
                  set({ ...form, thresholds: t.map((n, j) => (i === j ? Number(e.target.value) : n)) })
                }}
              />
            </label>
          ))}
        </div>
        {!valid && <Warning text="Задайте три возрастающие целые границы от 1 до 100." />}
        <div className="scroll policyTable">
          <table>
            <thead>
              <tr>
                <th>Операция</th>
                {[
                  `0–${t[0] - 1}`,
                  `${t[0]}–${t[1] - 1}`,
                  `${t[1]}–${t[2] - 1}`,
                  `${t[2]}–100`,
                  "Нет оценки",
                ].map((x, i) => (
                  <th key={i}>{x}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {(Object.keys(form.matrix) as Exclude<Op, "logout">[])
                .filter((op) =>
                  selected === "shop" ? op !== "document" : op !== "order" && op !== "address",
                )
                .map((op) => (
                  <tr key={op}>
                    <td>{operations[op]}</td>
                    {form.matrix[op].map((value, i) => (
                      <td key={i}>
                        <select
                          className={"act " + value}
                          aria-label={
                            operations[op] +
                            " · " +
                            ["низкий", "повышенный", "высокий", "критический", "сбой"][i]
                          }
                          value={value}
                          onChange={(e) => change(op, i, e.target.value as Action)}
                        >
                          {(["allow", "notice", "challenge", "deny"] as Action[]).map((v) => (
                            <option key={v} value={v}>
                              {actions[v]}
                            </option>
                          ))}
                        </select>
                      </td>
                    ))}
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
        <p className="small">
          Если срок локальной копии правил истёк, сайт приостанавливает защищённые действия. При выборе
          «Подтвердить» понадобится ранее подключённое приложение-аутентификатор.
        </p>
        <label>
          Причина изменения
          <input
            value={reason}
            onChange={(e) => justify(e.target.value)}
            placeholder="Например, усилить проверку при смене сети"
            maxLength={300}
          />
        </label>
        <div className="between">
          <button className="secondary" disabled={!changed} onClick={reset}>
            <RotateCcw />
            Сбросить правки
          </button>
          <button
            className="primary"
            disabled={disabled || !valid || !changed || !reason.trim()}
            onClick={() =>
              send(
                "policy",
                {
                  site: selected,
                  base: s.current,
                  reason,
                  ...(restore ? { restore } : { rules: form }),
                },
                reset,
              )
            }
          >
            <Save />
            {restore ? "Восстановить v" + restore : "Сохранить версию"}
          </button>
        </div>
      </section>
      <div className="gridTwo">
        <section className="panel pad stack">
          <h2 className="row">
            <History size={19} />
            История правил
          </h2>
          {s.policies.slice(0, 8).map((v) => (
            <div key={v.version} className="between">
              <span>
                v{v.version} · {stamp(v.created)}
              </span>
              {v.version === s.current ? (
                <Pill color="blue">Текущая</Pill>
              ) : (
                <button
                  className="link"
                  onClick={() => {
                    back(v.version)
                    set(v.rules)
                    window.scrollTo(0, 0)
                  }}
                >
                  Загрузить v{v.version}
                </button>
              )}
            </div>
          ))}
        </section>
        <section className="panel pad stack">
          <h2>Связь с сайтом</h2>
          <dl className="kv">
            <dt>Последний ответ</dt>
            <dd>{s.heartbeat ? stamp(s.heartbeat) : "Нет данных"}</dd>
            <dt>В очереди на сайте</dt>
            <dd>{s.queue ?? "—"}</dd>
            <dt>Потеряно отчётов</dt>
            <dd>{s.lost ?? "—"}</dd>
          </dl>
          {!state.remote && state.user?.owner && (
            <>
              <p className="small">
                Учебная пауза отключает приём данных от этого сайта на 10 минут. Отчёты будут досланы
                после восстановления.
              </p>
              <button
                className={s.paused ? "primary" : "secondary"}
                disabled={disabled}
                onClick={() => send("pause", { site: selected, paused: !s.paused })}
              >
                {s.paused ? <Play /> : <CirclePause />}
                {s.paused ? "Возобновить приём" : "Имитировать сбой"}
              </button>
            </>
          )}
        </section>
      </div>
    </>
  )
}
function StopButton({ item, sid }: { item: Peer; sid: string }) {
  const { busy, send, online } = useApp()
  const [confirm, ask] = useState(false)
  const stop = item.stops.find((s) => s.sid === sid)
  if (stop)
    return (
      <Pill color={stop.confirmed ? "slate" : "amber"}>
        {stop.confirmed ? "Завершён" : "Ожидает отзыва"}
      </Pill>
    )
  if (!confirm)
    return (
      <button className="link trash" onClick={() => ask(true)}>
        <Ban />
        Завершить сеанс
      </button>
    )
  return (
    <div className="row wrap">
      <button
        className="dangerBtn"
        disabled={busy || !online}
        onClick={() => send("stop", { site: item.site, sid }, () => ask(false))}
      >
        Подтвердить отзыв
      </button>
      <button className="secondary" onClick={() => ask(false)}>
        Назад
      </button>
    </div>
  )
}
export function Review({ event, info }: { event: Observation; info: Control }) {
  const { send, online, busy, error } = useApp()
  const [status, set] = useState(event.review),
    [note, edit] = useState("")
  const peer = info.sites.find((p) => p.site === event.site)
  const entries = info.audit.filter((a) => a.ref === event.eid && a.site === event.site)
  return (
    <div className="reviewForm stack">
      <hr />
      <div className="between">
        <h2>Проверка события</h2>
        {peer &&
          (peer.sessions.some((s) => s.sid === event.sid) ||
            peer.stops.some((s) => s.sid === event.sid) ||
            event.outcome === "ok" ||
            event.outcome === "verified") && <StopButton item={peer} sid={event.sid} />}
      </div>
      <div className="between">
        <select value={status} aria-label="Статус проверки" onChange={(e) => set(e.target.value)}>
          {Object.entries(reviewNames).map(([v, n]) => (
            <option key={v} value={v}>
              {n}
            </option>
          ))}
        </select>
        <Pill color={event.review === "cleared" ? "green" : "slate"}>{reviewNames[event.review]}</Pill>
      </div>
      <textarea
        rows={2}
        placeholder="Комментарий без личных данных"
        maxLength={360}
        value={note}
        onChange={(e) => edit(e.target.value)}
      />
      {status === "confirmed" && (
        <p className="small">
          Сеанс будет исключён из доверенной истории. Чтобы закрыть доступ, используйте отдельное
          действие «Завершить сеанс».
        </p>
      )}
      <Warning text={error} />
      <button
        className="primary"
        disabled={!online || busy || (status === event.review && !note.trim())}
        onClick={() =>
          send(
            "review",
            { site: event.site, eid: event.eid, base: event.review, review: status, note },
            () => edit(""),
          )
        }
      >
        <Check />
        Сохранить результат
      </button>
      {entries.map((a, i) => (
        <div className="reviewNote" key={i}>
          <b>{reviewNames[a.verb.slice(7)]}</b>
          <small>
            {stamp(a.at)} · {a.actor}
          </small>
          <p>{a.note}</p>
        </div>
      ))}
    </div>
  )
}
const timeStamp = (n: number) => stamp(new Date(n * 1000).toISOString())
export function Sessions({
  items,
  profile,
}: {
  items: Peer[]
  profile: (id: string, site: Site) => void
}) {
  return (
    <>
      {items.map((s) => (
        <section className="panel pad stack" key={s.site}>
          <div className="between">
            <h2 className="row">
              <SiteIcon site={s.site} />
              {names[s.site]} · {s.count}
            </h2>
            <ServiceStatus item={s} />
          </div>
          <p className="small">
            {s.heartbeat ? "Снимок на " + stamp(s.heartbeat) : "Сайт пока не передавал данные"}.{" "}
            {s.count > 150 && "Показаны 150 последних сеансов."} При потере связи команда дождётся
            восстановления.
          </p>
          {!s.sessions.length && <Empty title="Нет открытых сеансов в последнем отчёте" />}
          {s.sessions.map((a) => (
            <div className="between sessionLine" key={a.sid}>
              <div className="row">
                <Monitor size={22} />
                <div>
                  <b>
                    {a.browser} · {a.os}
                  </b>
                  <p>
                    С {timeStamp(a.started)} · активность {timeStamp(a.last)}
                  </p>
                </div>
              </div>
              <button className="link" onClick={() => profile(a.subject, s.site)}>
                Профиль {a.subject.slice(0, 8)}
                <ChevronRight />
              </button>
              <StopButton item={s} sid={a.sid} />
            </div>
          ))}
          {s.stops.length > 0 && (
            <details>
              <summary>Подтверждения отзыва · {s.stops.length}</summary>
              {s.stops.slice(0, 10).map((i) => (
                <div className="between sessionLine" key={i.sid}>
                  <code>{i.sid.slice(0, 8)}</code>
                  <p>Запрос {stamp(i.created)}</p>
                  <span>{i.confirmed ? "Подтверждён " + stamp(i.confirmed) : "Ждём ответ"}</span>
                </div>
              ))}
            </details>
          )}
        </section>
      ))}
    </>
  )
}
export function Profiles({
  events,
  profile,
}: {
  events: Observation[]
  profile: (id: string, site: Site) => void
}) {
  const known = new Map<string, Observation[]>()
  for (const e of events) {
    const key = e.site + e.subject
    known.set(key, [...(known.get(key) || []), e])
  }
  return (
    <div className="panel pad stack">
      <h2>Недавно активные профили</h2>
      <p>
        Профили разделены по сайтам. Счётчики относятся к текущей выборке. Для сравнения поведения
        откройте профиль.
      </p>
      {!known.size && <Empty title="Пока нет профилей" />}
      {Array.from(known.values()).map((rows) => {
        const e = rows[0]
        return (
          <button
            key={e.site + e.subject}
            className="profileRow"
            onClick={() => profile(e.subject, e.site)}
          >
            <SiteIcon site={e.site} />
            <div>
              <b>
                {names[e.site]} · <code>{e.subject.slice(0, 8)}</code>
              </b>
              <p>Последнее действие {stamp(e.at)}</p>
            </div>
            <div>
              <b>{rows.length}</b>
              <p>Событий</p>
            </div>
            <div>
              <b>{new Set(rows.map((r) => r.sid)).size}</b>
              <p>Сеансов</p>
            </div>
            <div>
              <b>{rows.filter((r) => r.trusted).length}</b>
              <p>В истории</p>
            </div>
            <ChevronRight />
          </button>
        )
      })}
    </div>
  )
}
export function HistoryView({
  id,
  site,
  choose,
  close,
}: {
  id: string
  site: Site
  choose: (e: Observation) => void
  close: () => void
}) {
  const { data, error } = useRead<{ events: Observation[] }>("events?site=" + site + "&subject=" + id)
  const events = data?.events || []
  return (
    <Modal title={names[site] + " · " + id.slice(0, 8)} close={close} wide>
      <div className="stack">
        <Warning text={error} />
        <p>До 100 последних событий, от новых к старым.</p>
        <dl className="kv">
          <dt>ОС</dt>
          <dd>{[...new Set(events.map((e) => e.context.os))].join(", ")}</dd>
          <dt>Браузеры</dt>
          <dd>{[...new Set(events.map((e) => e.context.browser))].join(", ")}</dd>
          <dt>Регионы</dt>
          <dd>
            {[...new Set(events.map((e) => e.context.region).filter(Boolean))].join(", ") ||
              "Неизвестны"}
          </dd>
          <dt>Доверенные события</dt>
          <dd>{events.filter((e) => e.trusted).length}</dd>
        </dl>
        <div className="events">
          <EventTable
            events={events}
            choose={(e) => {
              close()
              choose(e)
            }}
          />
        </div>
      </div>
    </Modal>
  )
}
export function Audit({ logs }: { logs: Log[] }) {
  const [query, search] = useState("")
  const shown = logs.filter((l) =>
    Object.values(l).join(" ").toLowerCase().includes(query.toLowerCase()),
  )
  return (
    <section className="panel pad stack">
      <div className="between">
        <h2>Действия операторов</h2>
        <Pill>Последние 120</Pill>
      </div>
      <input
        placeholder="Поиск по автору, комментарию или идентификатору"
        value={query}
        onChange={(e) => search(e.target.value)}
      />
      {shown.map((l, i) => (
        <div className="auditItem" key={i}>
          <div>
            <b>
              {l.verb.startsWith("review_") ? reviewNames[l.verb.slice(7)] : verbs[l.verb] || l.verb}
            </b>
            <p>
              {stamp(l.at)} · {l.actor} {l.site && " · " + names[l.site]}
            </p>
          </div>
          <code>{l.ref}</code>
          <p>{l.note}</p>
        </div>
      ))}
      {!shown.length && <Empty title="Записей нет" />}
    </section>
  )
}
export function Admin({ info }: { info: Control }) {
  const { state, send, busy, online } = useApp()
  const { data, error } = useRead<AccountData>("account")
  const [add, show] = useState(false),
    [username, login] = useState(""),
    [password, pass] = useState(""),
    [scope, set] = useState("shop")
  return (
    <>
      <Warning text={error} />
      {state.user?.owner && (
        <div className="panel pad stack">
          <div className="between">
            <h2>Операторы</h2>
            {!state.remote && (
              <button className="secondary" onClick={() => show(!add)}>
                <UserPlus />
                Добавить
              </button>
            )}
          </div>
          <p>
            Оператор видит только назначенные сайты, может расследовать события, завершать сеансы и
            настраивать защиту.{" "}
            {state.remote &&
              "Для выпуска учётных записей с TOTP используйте команду provision на сервере."}
          </p>
          {add && (
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault()
                send(
                  "operator",
                  {
                    kind: "add",
                    username,
                    password,
                    sites: scope === "all" ? ["shop", "office"] : [scope],
                  },
                  () => {
                    show(false)
                    pass("")
                    login("")
                  },
                )
              }}
            >
              <div className="gridTwo">
                <label>
                  Логин
                  <input
                    required
                    minLength={3}
                    maxLength={32}
                    value={username}
                    onChange={(e) => login(e.target.value)}
                  />
                </label>
                <Password fresh value={password} onChange={pass} />
              </div>
              <label>
                Доступ
                <select value={scope} onChange={(e) => set(e.target.value)}>
                  <option value="shop">Модуль</option>
                  <option value="office">Бюро</option>
                  <option value="all">Оба сайта</option>
                </select>
              </label>
              <button className="primary" disabled={busy || !online}>
                Создать оператора
              </button>
            </form>
          )}
          {info.operators?.map((o) => (
            <div className="between" key={o.username}>
              <div>
                <b>{o.username}</b>
                <p>
                  {o.sites.map((s) => names[s]).join(", ")} · {o.otp ? "TOTP" : "Без TOTP"}
                </p>
              </div>
              <button
                className="secondary"
                disabled={busy || !online}
                onClick={() =>
                  send("operator", { kind: "toggle", username: o.username, active: !o.active })
                }
              >
                {o.active ? "Закрыть доступ" : "Открыть доступ"}
              </button>
            </div>
          ))}
        </div>
      )}
      {data && <Account data={data} />}
    </>
  )
}
