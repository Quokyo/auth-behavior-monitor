import { useState } from "react"
import { ProductArt } from "./Products"
import { operations, tone, outcomes, type Observation, type Service } from "./types"

type Point = { at: number; total: number; alerts: number; logins: number; denied: number }
export type Summary = { series?: Point[]; start?: number; end?: number }
const clock = (ms: number) =>
  new Date(ms).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })
const when = (ms: number) =>
  new Date(ms).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", second: "2-digit" })

export function Graph({
  data,
  window,
  change,
}: {
  data: Summary | undefined
  window: string
  change: (s: string) => void
}) {
  const series = data?.series || []
  const maximum = Math.max(4, ...series.map((p) => p.total))
  const ceiling = Math.ceil(maximum / 4) * 4
  const [focus, set] = useState<number>()
  const line = [
    ["total", "Все события"],
    ["logins", "Входы"],
    ["alerts", "Тревоги"],
    ["denied", "Запрещено"],
  ] as const
  const peak = series.reduce((max, p) => (p.total > max.total ? p : max), { at: 0, total: 0 })
  const compare = focus !== undefined && series[focus]
  return (
    <section className="watch panel">
      <div className="between">
        <h2>
          Активность{" "}
          <span className="period">
            {data?.start && data?.end ? clock(data.start) + " – " + clock(data.end) : ""}
          </span>
        </h2>
        <div className="segmented">
          {[
            ["30", "30 минут"],
            ["1440", "24 часа"],
          ].map(([value, label]) => (
            <button
              key={value}
              className={window === value ? "on" : ""}
              onClick={() => {
                set(undefined)
                change(value)
              }}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <div className="totals">
        {line.map(([key, label]) => (
          <div key={key}>
            <span>{label}</span>
            <b>{series.length ? series.reduce((n, p) => p[key] + n, 0).toLocaleString("ru-RU") : "—"}</b>
          </div>
        ))}
      </div>
      <div
        className="plot"
        onMouseLeave={() => set(undefined)}
        role="group"
        aria-label="События по времени"
      >
        {[4, 3, 2, 1, 0].map((k) => (
          <div className="guide" key={k} style={{ bottom: 25 * k + "%" }}>
            <span>{(ceiling * k) / 4}</span>
          </div>
        ))}
        {series.map((p, i) => (
          <button
            type="button"
            className={"bar " + (i === focus ? "focus" : "")}
            key={p.at}
            onFocus={() => set(i)}
            onBlur={() => set(undefined)}
            onMouseEnter={() => set(i)}
            onClick={() => set(i)}
            aria-label={clock(p.at) + " · событий " + p.total + ", тревог " + p.alerts}
          >
            <span className="column" style={{ height: (100 * p.total) / ceiling + "%" }}>
              <span style={{ height: (p.total ? (100 * p.alerts) / p.total : 0) + "%" }} />
            </span>
            {i % (window === "30" ? 5 : 4) === 0 && <small>{clock(p.at)}</small>}
          </button>
        ))}
        {!peak.total && (
          <span className="noData">{series.length ? "За этот период событий нет" : "Загрузка…"}</span>
        )}
      </div>
      <div className="between graphInfo">
        <div className="chartLegend">
          <span>
            <i />
            Без тревог
          </span>
          <span>
            <i />
            Тревоги
          </span>
        </div>
        <span>
          {compare
            ? clock(compare.at) + " · событий " + compare.total + ", тревог " + compare.alerts
            : peak.total
              ? "Пик в " + clock(peak.at) + " · " + peak.total
              : ""}
        </span>
      </div>
    </section>
  )
}

function Sequence({ rows, color }: { rows: [string, string, string][]; color?: string }) {
  return (
    <ol className={"signalLine" + (color ? " " + color : "")}>
      {rows.map(([t, action, detail], i) => (
        <li key={i}>
          <time>{t}</time>
          <i />
          <span>
            <b>{action}</b>
            <small>{detail}</small>
          </span>
        </li>
      ))}
    </ol>
  )
}

export function Trace({ event: e }: { event: Observation }) {
  const c = e.context
  return (
    <Sequence
      color={tone(e)}
      rows={[
        [
          when(+new Date(e.at)),
          operations[e.op],
          c.browser + " · " + c.os + (c.simulated ? " · имитация" : ""),
        ],
        [
          "Оценка",
          e.fallback ? "Резервное правило" : (e.evaluation.score ?? "—") + " из 100",
          e.evaluation.reasons.join(". ") || "Отклонений нет",
        ],
        ["Сайт", outcomes[e.outcome], e.version ? "Правила v" + e.version : "Нет свежих правил"],
      ]}
    />
  )
}
export function EntranceStory({ role }: { role: Service }) {
  if (role === "shop")
    return (
      <div className="productCover">
        <ProductArt sku="key" />
        <small>Type 75 · Механическая клавиатура</small>
      </div>
    )
  if (role === "office")
    return (
      <div className="paperCover">
        <div>
          <small>Бюро / Проекты</small>
          <h2>Город и свет</h2>
          <p>План выставки</p>
          <hr />
          <p>Утро. Ритм улиц до открытия магазинов.</p>
          <p>День. Светотень в общественных пространствах.</p>
          <p>Вечер. Транспорт, вывески и свет из окон.</p>
        </div>
      </div>
    )
  return (
    <div className="exampleTrace">
      <div className="between">
        <span>Пример из журнала</span>
        <code>Бюро</code>
      </div>
      <Sequence
        rows={[
          ["09:41:08", "Вход выполнен", "Windows · Edge"],
          ["09:42:17", "Запрос документа", "Сменились сеть и устройство"],
          ["09:42:17", "Доступ закрыт", "Активная защита · риск 100 из 100"],
        ]}
      />
    </div>
  )
}
