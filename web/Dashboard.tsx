import {
  Admin,
  Audit,
  HistoryView,
  Policies,
  Profiles,
  Review,
  Sessions,
  type Control,
  type Peer,
} from "./Control"
import { Monitor, Users, SlidersHorizontal, ClipboardList, Settings2 } from "lucide-react"
import { useEffect, useRef, useState, type ReactNode, type ComponentType } from "react"
import {
  Activity,
  ArrowUpRight,
  BellRing,
  Box,
  BriefcaseBusiness,
  ChevronRight,
  Clock3,
  FileClock,
  Fingerprint,
  LayoutDashboard,
  LockKeyhole,
  Menu,
  Radar,
  Search,
  ShieldAlert,
  ShieldCheck,
  X,
} from "lucide-react"
import { Brand, Logout, Mode } from "./main"
import { Modal, useApp, useRead, Warning } from "./client"
import { actions, names, operations, outcomes, stamp, tone, type Site, type Observation } from "./types"

const pages = {
  overview: "Обзор",
  events: "События",
  alerts: "Тревоги",
  sessions: "Сеансы",
  profiles: "Профили",
  policy: "Правила",
  audit: "Аудит",
  admin: "Настройки",
}
type Page = keyof typeof pages
const nav = {
  overview: LayoutDashboard,
  events: FileClock,
  alerts: BellRing,
  sessions: Monitor,
  profiles: Users,
  policy: SlidersHorizontal,
  audit: ClipboardList,
  admin: Settings2,
}
export function SiteIcon({ site }: { site: Site }) {
  return <span className={"badgeIcon " + site}>{site === "shop" ? <Box /> : <BriefcaseBusiness />}</span>
}
export function Pill({ children, color = "slate" }: { children: ReactNode; color?: string }) {
  return <span className={"pill " + color}>{children}</span>
}
export function EventModal({
  e,
  close,
  children,
}: {
  e: Observation
  close: () => void
  children?: ReactNode
}) {
  const r = e.evaluation,
    c = e.context
  return (
    <Modal title={operations[e.op] + " · " + names[e.site]} close={close} wide>
      <div className="eventscore">
        <div className={"scoreSquare " + tone(e)}>{r.score ?? "—"}</div>
        <div>
          <div className="eyebrow">БАЛЛ РИСКА / 100</div>
          <b>{r.reasons.join(" · ") || "Признаков отклонений нет"}</b>
        </div>
      </div>
      {e.fallback && <Warning text="Решение принято по резервному правилу. Своевременной оценки нет." />}
      <dl className="kv">
        <dt>Когда</dt>
        <dd>{stamp(e.at)}</dd>
        <dt>Устройство</dt>
        <dd>
          {c.browser} · {c.os} {c.simulated ? " · имитация" : ""}
        </dd>
        <dt>Регион</dt>
        <dd>{c.region || "Неизвестен · не влияет на балл"}</dd>
        <dt>Доверенная история</dt>
        <dd>{r.support} событий</dd>
        <dt>Правило нового IP</dt>
        <dd>
          {e.op !== "login" || r.baseline === null
            ? "Не применяется"
            : r.baseline
              ? "Сработало"
              : "Нет тревоги"}
        </dd>
        <dt>Версия правил</dt>
        <dd>{e.version ? "v" + e.version : "Нет свежих правил"}</dd>
        <dt>Рекомендация</dt>
        <dd>{actions[e.decision]}</dd>
        <dt>Действие сайта</dt>
        <dd>{e.actual ? actions[e.actual] : "Ответ не получен"}</dd>
        <dt>Итог</dt>
        <dd>
          <Pill color={tone(e)}>{outcomes[e.outcome]}</Pill>
        </dd>
        <dt>Профиль</dt>
        <dd className="mono">{e.subject}</dd>
        <dt>Сеанс</dt>
        <dd className="mono">{e.sid}</dd>
        <dt>Событие</dt>
        <dd className="mono">{e.eid}</dd>
      </dl>
      {children}
    </Modal>
  )
}
export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <Radar size={31} />
      <b>{title}</b>
      {children}
    </div>
  )
}
export function EventTable({
  events,
  choose,
}: {
  events: Observation[]
  choose: (e: Observation) => void
}) {
  if (!events.length)
    return (
      <Empty title="Здесь пока нет событий">
        <p>После входа на учебный сайт результат появится автоматически.</p>
      </Empty>
    )
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            <th>Время</th>
            <th>Сайт</th>
            <th>Профиль</th>
            <th>Операция</th>
            <th>Риск</th>
            <th>Результат</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {events.map((e) => (
            <tr key={e.site + e.eid} onClick={() => choose(e)}>
              <td className="mono">
                {stamp(e.at, true)}
                <small>{new Date(e.at).toLocaleDateString("ru-RU")}</small>
              </td>
              <td>
                <span className="row">
                  <SiteIcon site={e.site} />
                  {names[e.site]}
                </span>
              </td>
              <td className="mono">{e.subject.slice(0, 8)}</td>
              <td>{operations[e.op]}</td>
              <td>
                <span className={"meter " + tone(e)}>
                  <b>{e.fallback ? "—" : e.evaluation.score}</b>
                  <i>
                    <em style={{ width: (e.fallback ? 0 : e.evaluation.score || 0) + "%" }} />
                  </i>
                </span>
              </td>
              <td>
                <Pill color={tone(e)}>{outcomes[e.outcome]}</Pill>
                {e.fallback && <small>Резерв</small>}
              </td>
              <td>
                <button className="icon" aria-label="Подробнее">
                  <ChevronRight />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
function Metric({
  icon: Icon,
  label,
  count,
  color,
}: {
  icon: ComponentType<{ size?: number }>
  label: string
  count: number
  color: string
}) {
  return (
    <section className="panel metric">
      <div className={"square " + color}>
        <Icon size={20} />
      </div>
      <div>
        <span>{label}</span>
        <b>{count.toLocaleString("ru-RU")}</b>
      </div>
    </section>
  )
}
function ActivityChart({ events }: { events: Observation[] }) {
  const now = new Date()
  now.setMinutes(0, 0, 0)
  const hours = Array.from({ length: 24 }, (_, i) => {
    const h = new Date(now.valueOf() - (23 - i) * 3600000)
    const seen = events.filter(
      (e) => new Date(e.at) >= h && new Date(e.at).valueOf() < h.valueOf() + 3600000,
    )
    return {
      h: h.getHours().toString().padStart(2, "0"),
      n: seen.length,
      w: seen.filter((e) => tone(e) === "amber" || tone(e) === "red").length,
    }
  })
  const high = Math.ceil(Math.max(4, ...hours.map((h) => h.n)) / 4) * 4
  const [focus, set] = useState<number>()
  return (
    <div className="panel chart">
      <div className="between">
        <h2>Активность</h2>
        <span className="subtle row">
          <Clock3 size={15} />
          24 часа
        </span>
      </div>
      <div className="chartLegend">
        <span>
          <i />
          События
        </span>
        <span>
          <i />
          Требуют внимания
        </span>
      </div>
      <div className="plot" onMouseLeave={() => set(undefined)}>
        {[4, 3, 2, 1, 0].map((k) => (
          <div className="guide" key={k} style={{ bottom: 25 * k + "%" }}>
            <span>{(high * k) / 4}</span>
          </div>
        ))}
        {hours.map(({ h, n, w }, i) => (
          <div className="bar" key={i} onMouseEnter={() => set(i)}>
            <div className="column" style={{ height: (100 * n) / high + "%" }}>
              <div style={{ height: (n ? (100 * w) / n : 0) + "%" }} />
            </div>
            {i % 4 === 0 && <small>{h}:00</small>}
            {focus === i && (
              <span className={"hint " + (i > 16 ? "end" : "")}>
                {h}:00 · {n} всего · {w} тревог
              </span>
            )}
          </div>
        ))}
        {!hours.some((h) => h.n > 0) && <span className="noData">За сутки нет событий</span>}
      </div>
    </div>
  )
}
function Links({ events, peers }: { events: Observation[]; peers: Peer[] }) {
  const { state } = useApp()
  return (
    <div className="panel links">
      <h2>Учебные сайты</h2>
      {peers.map((peer) => {
        const s = peer.site
        const latest = events.find((e) => e.site === s)
        return (
          <a key={s} href={state.origins[s]} target="_blank" rel="noreferrer" className="siteLink">
            <SiteIcon site={s} />
            <div>
              <b>{names[s]}</b>
              <span>{s === "shop" ? "Интернет-магазин" : "Документы команды"}</span>
              <small>
                {(peer.connected && !peer.paused ? "На связи" : "Нет связи") +
                  (latest ? " · " + stamp(latest.at, true) : "")}
              </small>
            </div>
            <ArrowUpRight size={18} />
          </a>
        )
      })}
    </div>
  )
}
export default function Dashboard() {
  const { state, online, updated } = useApp()

  const [page, go] = useState<Page>("overview")
  const [filter, select] = useState(""),
    [needle, search] = useState("")
  const [selected, choose] = useState<Observation>(),
    [mobile, toggle] = useState(false)
  const { data: info, error: infoError } = useRead<Control>("control", 3500)
  const [offsets, paginate] = useState<number[]>([])
  const [focus, show] = useState<{ id: string; site: Site }>()
  const profile = (id: string, site: Site) => show({ id, site })
  const [notice, notify] = useState<Observation>()
  const listed = page === "events" || page === "alerts"
  const { data, error } = useRead<{ events: Observation[]; next: number | null }>(
    "events?site=" +
      filter +
      (page === "alerts" ? "&scope=alerts" : "") +
      (offsets.length ? "&before=" + offsets.at(-1) : ""),
    2500,
  )
  const all = data?.events || []
  const subset = info?.sites.filter((s) => !filter || s.site === filter) || []
  const active = all.find((e) => e.eid === selected?.eid && selected.site === e.site) || selected
  const head = useRef<string | undefined>(undefined)
  useEffect(() => {
    if (!data || offsets.length || page === "alerts") return
    const n = data.events.find((e) => ["red", "amber"].includes(tone(e)) && e.review === "new")
    if (n && head.current !== undefined && head.current !== n.eid && !selected) notify(n)
    head.current = n?.eid || ""
  }, [data, page, selected, offsets])
  const events = all.filter((e) => !filter || e.site === filter)
  const warnings = events.filter((e) => ["red", "amber"].includes(tone(e)))
  const shown = (page === "alerts" ? warnings : events).filter((e) =>
    [e.subject, e.sid, e.eid, operations[e.op], names[e.site], outcomes[e.outcome]]
      .join(" ")
      .toLowerCase()
      .includes(needle.toLowerCase().trim()),
  )
  function navigate(p: Page) {
    go(p)
    paginate([])
    notify(undefined)
    head.current = undefined
    toggle(false)
    search("")
    window.scrollTo(0, 0)
  }
  const user = state.user!
  return (
    <div className="dashboard">
      {mobile && <div className="navShade" onClick={() => toggle(false)} />}
      <aside className={"rail " + (mobile ? "opened" : "")}>
        <div className="between">
          <Brand />
          <button className="icon mobile" aria-label="Закрыть меню" onClick={() => toggle(false)}>
            <X />
          </button>
        </div>
        <div className="navLabel">Мониторинг</div>
        <nav>
          {(Object.keys(pages) as Page[]).map((k) => {
            const Icon = nav[k]
            return (
              <button key={k} onClick={() => navigate(k)} className={page === k ? "chosen" : ""}>
                <Icon />
                {pages[k]}
                {k === "alerts" && warnings.length > 0 && <span>{warnings.length}</span>}
              </button>
            )
          })}
        </nav>
        <div className="railMeta">
          <ShieldCheck />
          <b>Контур входа</b>
          <span>Версия {state.version}</span>
        </div>
        <div className="account">
          <span className="avatar">{user.username[0].toUpperCase()}</span>
          <div>
            <b>{user.username}</b>
            <small>{user.owner ? "Администратор" : "Оператор"}</small>
          </div>
          <Logout />
        </div>
      </aside>
      <div className="stage">
        <header className="top">
          <button className="icon mobile" aria-label="Меню" onClick={() => toggle(true)}>
            <Menu />
          </button>
          <Mode />
          <div className="row subtle">
            <i className={"led " + (online ? "" : "off")} />
            {online ? "Обновлено в " + updated.toLocaleTimeString("ru-RU") : "Связь потеряна"}
          </div>
        </header>
        <main className="workspace stack">
          <div className="between heading">
            <div>
              <h1>{page === "overview" ? "Обзор защиты" : pages[page]}</h1>
              {(listed || page === "overview" || page === "profiles") && (
                <p>До 100 событий на странице · местное время</p>
              )}
            </div>
            {(listed || ["overview", "sessions", "profiles"].includes(page)) && (
              <select
                value={filter}
                onChange={(e) => {
                  select(e.target.value)
                  paginate([])
                  head.current = undefined
                }}
                aria-label="Выбрать сайт"
              >
                <option value="">Все сайты</option>
                {info?.sites.map((item) => (
                  <option key={item.site} value={item.site}>
                    {names[item.site]}
                  </option>
                ))}
              </select>
            )}
          </div>
          <Warning text={error || infoError} />
          {info && page === "policy" && <Policies items={info.sites} />}
          {info && page === "admin" && <Admin info={info} />}
          {info && page === "audit" && <Audit logs={info.audit} />}
          {page === "profiles" && <Profiles events={events} profile={profile} />}
          {page === "sessions" && <Sessions items={subset} profile={profile} />}
          {page === "overview" && (
            <>
              <div className="metrics">
                <Metric label="Всего событий" count={events.length} icon={Activity} color="blue" />
                <Metric
                  label="Входы"
                  count={events.filter((e) => e.op === "login").length}
                  icon={Fingerprint}
                  color="green"
                />
                <Metric label="Тревоги" count={warnings.length} icon={ShieldAlert} color="amber" />
                <Metric
                  label="Запрещено"
                  count={events.filter((e) => e.outcome === "denied").length}
                  icon={LockKeyhole}
                  color="red"
                />
              </div>
              <div className="split">
                <ActivityChart events={events} />
                <Links events={all} peers={subset} />
              </div>
            </>
          )}
          {(listed || page === "overview") && (
            <section className="panel events">
              <div className="between panelHead">
                <h2>
                  {page === "overview"
                    ? "Последние события"
                    : page === "alerts"
                      ? "Требуют внимания"
                      : "Журнал событий"}
                </h2>
                {page === "overview" ? (
                  <button className="link" onClick={() => navigate("events")}>
                    Все события
                    <ChevronRight />
                  </button>
                ) : (
                  <div className="inputIcon search">
                    <Search />
                    <input
                      placeholder="Поиск по журналу"
                      value={needle}
                      onChange={(e) => search(e.target.value)}
                    />
                  </div>
                )}
              </div>
              <EventTable events={page === "overview" ? shown.slice(0, 6) : shown} choose={choose} />
              {listed && (data?.next || offsets.length > 0) && (
                <div className="pager">
                  <button
                    className="secondary"
                    disabled={!offsets.length}
                    onClick={() => paginate(offsets.slice(0, -1))}
                  >
                    Новее
                  </button>
                  <span>Страница {offsets.length + 1}</span>
                  <button
                    className="secondary"
                    disabled={!data?.next}
                    onClick={() => {
                      if (data?.next) paginate([...offsets, data.next])
                    }}
                  >
                    Старее
                  </button>
                </div>
              )}
            </section>
          )}
        </main>
      </div>
      {active && (
        <EventModal e={active} close={() => choose(undefined)}>
          {info && <Review event={active} info={info} />}
        </EventModal>
      )}
      {focus && <HistoryView {...focus} close={() => show(undefined)} choose={choose} />}
      {notice && !active && (
        <div className="attention row">
          <ShieldAlert />
          <button
            onClick={() => {
              choose(notice)
              notify(undefined)
            }}
          >
            <div>
              <b>
                {names[notice.site]} · {operations[notice.op]}
              </b>
              <p>
                {notice.fallback ? "Резервный режим" : "Риск " + notice.evaluation.score + " из 100"} ·{" "}
                {outcomes[notice.outcome]}
              </p>
            </div>
          </button>
          <button className="icon" aria-label="Скрыть" onClick={() => notify(undefined)}>
            <X />
          </button>
        </div>
      )}
    </div>
  )
}
