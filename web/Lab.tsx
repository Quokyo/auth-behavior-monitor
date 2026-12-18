import { useEffect, useState } from "react"
import { Download, Eye, EyeOff, Play, Printer } from "lucide-react"
import { useApp, useRead, Warning } from "./client"
import { stamp } from "./types"
import "./lab.css"

type Protocol = 1 | 2
type Fraction = { rate: number | null; total: number }
type Ordinary = Fraction & { false: number }
type Incident = Fraction & { detected: number; missed: number; median_s: number | null }
type Stats = { login: Ordinary; read: Ordinary; credentials: Incident; session: Incident }
type Metric = keyof Stats
type Pair = { A: Stats; B: Stats }
type Split = { accounts: number; pairs: number; events: number; start: string; end: string }
type Base = {
  revision: string
  versions: { python: string; scikit_learn: string; numpy: string; scipy: string }
  recounted: boolean
  input_sha256: string
  model_sha256: string
  rows_sha256: string
  splits: Record<string, Split>
  parameters: { window_s: number; min_detection: number; max_false_rate: number }
  clusters: {
    count: number
    profiles: number
    noise: number
    test_events: { cold: number; noise: number; assigned: number }
  }
  ab: Pair
  delta: { estimate: number; low: number; high: number; pairs: number; resamples: number }
}
type First = Base & {
  protocol: 1
  selected: { engine: string; threshold: number; eligible: boolean }
  candidates: { engine: string; threshold: number; validation: Stats; test: Stats }[]
  replay: Pair
  static: Pair
  login_only: Stats
}
type Limits = { login: number; read: number }
type Analysis = { thresholds: Limits; passed: boolean; stats: Stats }
type Bound = { bound: number; limit: number; passed: boolean; variable: boolean }
type Second = Base & {
  protocol: 2
  selected: { engine: string; thresholds: Limits; eligible: boolean }
  tuning: { B: Analysis; grouped: Analysis }
  admission: {
    stats: Stats
    passed: boolean
    pairs: number
    resamples: number
    bounds: Record<Metric, Bound>
  }
  replay: Pair & { frozen: Stats; grouped: Stats; shared: Stats }
  stress: {
    coverage: { events: { seen: number; total: number } }
    lost_visits: number
    lost_events_in_remaining: number
    observed: Pair
    overall: Pair
  }
  reference_sha256: string
}
type Result = First | Second
type Run = {
  id: number
  seed: number
  created: string
  result: Result
  active: boolean
  permission: boolean
}
type LabData = { runs: Run[]; revision: string; running: boolean }

const metrics: Metric[] = ["login", "read", "credentials", "session"]
const labels: Record<Metric, string> = {
  login: "Ложные тревоги при входе",
  read: "Ложные тревоги при чтении",
  credentials: "Обнаружение чужих учётных данных",
  session: "Обнаружение смены пользователя",
}
const engines: Record<string, string> = {
  rf: "Случайный лес",
  rf_dbscan: "Случайный лес с DBSCAN",
  if: "Isolation Forest",
  if_dbscan: "Isolation Forest с DBSCAN",
}
const stages: Record<string, string> = {
  train: "Обучение",
  validation: "Валидация",
  tuning: "Подбор порогов",
  admission: "Допуск",
  test: "Испытание",
}
const defaults = { 1: "224", 2: "8601" }
const count = (n: number) => n.toLocaleString("ru-RU")
const percent = (rate: number | null) =>
  rate === null ? "—" : (rate * 100).toLocaleString("ru-RU", { maximumFractionDigits: 2 }) + "%"
const points = (d: number) =>
  (d * 100)
    .toLocaleString("ru-RU", {
      signDisplay: "exceptZero",
      maximumFractionDigits: 2,
      minimumFractionDigits: 2,
    })
    .replace("-", "−")
const seconds = (value: number | null) => (value === null ? "—" : count(value) + " с")
const ordinary = (k: Metric) => k === "login" || k === "read"

function Ratio({ value }: { value: Ordinary | Incident }) {
  const num = "false" in value ? value.false : value.detected
  return (
    <span className="labRatio">
      <strong>{percent(value.rate)}</strong>
      <small>
        {count(num)} из {count(value.total)}
      </small>
    </span>
  )
}

function Thresholds({ result: r }: { result: Result }) {
  if (r.protocol === 1)
    return (
      <>
        {engines[r.selected.engine]} · порог {r.selected.threshold}
      </>
    )
  return (
    <>
      Два леса · вход от {r.selected.thresholds.login}, чтение от {r.selected.thresholds.read} баллов
    </>
  )
}

function ComparisonLine({ a, b }: { a: number | null; b: number | null }) {
  const x = (n: number) => `${n * 100}%`
  return (
    <svg className="labPlot" aria-hidden="true" width="100%" height="24">
      {[0, 0.25, 0.5, 0.75, 1].map((n) => (
        <line key={n} x1={x(n)} x2={x(n)} y1={0} y2={24} stroke="var(--line)" />
      ))}
      {a !== null && b !== null && (
        <line x1={x(a)} x2={x(b)} y1={12} y2={12} stroke="var(--muted)" strokeWidth="2" />
      )}
      {a !== null && (
        <rect x={x(a)} y={7} transform="translate(-5)" width={10} height={10} fill="var(--sub)" />
      )}
      {b !== null && (
        <circle cx={x(b)} cy={12} r={6} fill="var(--accent)" stroke="var(--card)" strokeWidth="2" />
      )}
    </svg>
  )
}

type Comparison = { name: string; left: string; right: string; a: Stats; b: Stats; note: string }
function comparisons(r: Result): Comparison[] {
  const primary = {
    name: "Группы A/B",
    left: "A · Новый IP",
    right: "B · Модель",
    a: r.ab.A,
    b: r.ab.B,
    note: `В каждой группе ${count(r.delta.pairs)} аккаунтов. Правило A проверяет только входы. Модель B также оценивает чтения.`,
  }
  if (r.protocol === 2)
    return [
      primary,
      {
        name: "Сравнить версии",
        left: "Первая модель",
        right: "Каскад",
        a: r.replay.frozen,
        b: r.replay.B,
        note: "Обе модели получили одни и те же события второго испытания. Для первой использован сохранённый случайный лес с порогом 65.",
      },
      {
        name: "С потерями",
        left: "Полный поток",
        right: "С потерями",
        a: r.replay.B,
        b: r.stress.overall.B,
        note: "Каскад в обоих повторах. В знаменателе все исходные действия и эпизоды. Потерянные данные могут снизить число зарегистрированных тревог.",
      },
    ]
  return [
    primary,
    {
      name: "Общий поток",
      left: "A · Новый IP",
      right: "B · Модель",
      a: r.replay.A,
      b: r.replay.B,
      note: "Оба метода получили все события итоговой выборки. Правило нового IP не проверяет чтения.",
    },
    {
      name: "История",
      left: "Без пополнения",
      right: "С обновлением",
      a: r.static.B,
      b: r.replay.B,
      note: "Модель и порог одинаковые. Во втором повторе профиль пополняется после визита подтверждёнными действиями.",
    },
  ]
}

function ComparisonChart({ result: r }: { result: Result }) {
  const [index, setIndex] = useState(0)
  const options = comparisons(r)
  const { a, b, left, right, note } = options[index]
  const delta = r.delta
  const difference = a.login.rate === null || b.login.rate === null ? null : b.login.rate - a.login.rate
  return (
    <section className="panel labComparison">
      <div className="labBar">
        <h2>Итоговое испытание</h2>
        <div role="group" aria-label="Способ сравнения" className="segmented labModes">
          {options.map((option, i) => (
            <button
              key={option.name}
              aria-pressed={i === index}
              className={i === index ? "on" : ""}
              onClick={() => setIndex(i)}
            >
              {option.name}
            </button>
          ))}
        </div>
      </div>
      <div className="labDifference" aria-live="polite">
        <strong>
          {difference === null ? "—" : points(index === 0 ? delta.estimate : difference) + " п. п."}
        </strong>
        <div>
          Разница долей ложных тревог при входе
          <small>
            {index === 0
              ? `B минус A · 95%-й интервал от ${points(delta.low)} до ${points(delta.high)} п. п.`
              : r.protocol === 2
                ? index === 1
                  ? "Каскад по сравнению с первой моделью"
                  : "Поток с пропусками по сравнению с полным"
                : index === 1
                  ? "Модель B по сравнению с правилом A"
                  : "Пополняемый профиль по сравнению с исходным"}
          </small>
        </div>
      </div>
      <table className="labPlotTable" aria-label={options[index].name}>
        <thead>
          <tr>
            <th scope="col">Показатель</th>
            <th scope="col">
              <span className="labLegend">{left}</span>
            </th>
            <th scope="col" aria-label="Шкала долей">
              <div className="labAxis">
                <span>0%</span>
                <span>50%</span>
                <span>100%</span>
              </div>
            </th>
            <th scope="col">
              <span className="labLegend labRight">{right}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {metrics.map((k) => (
            <tr key={k}>
              <th scope="row">{labels[k]}</th>
              <td>
                <Ratio value={a[k]} />
              </td>
              <td aria-hidden="true">
                <ComparisonLine a={a[k].rate} b={b[k].rate} />
              </td>
              <td>
                <Ratio value={b[k]} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>{note}</p>
      <p className="labPrintOnly labDelayNote">
        Медиана задержки среди выявленных за {r.parameters.window_s} секунд эпизодов, в порядке столбцов.
        Чужие данные ({seconds(a.credentials.median_s)} / {seconds(b.credentials.median_s)}). Смена
        пользователя ({seconds(a.session.median_s)} / {seconds(b.session.median_s)}). Прочерк означает
        отсутствие обнаружений.
      </p>
      <details className="labDelays">
        <summary>Пропуски и время до обнаружения</summary>
        <table className="labTable labTiming" aria-label="Пропуски и медиана задержки">
          <thead>
            <tr>
              <th>Сценарий</th>
              <th>{left}</th>
              <th>{right}</th>
            </tr>
          </thead>
          <tbody>
            {(["credentials", "session"] as const).map((k) => (
              <tr key={k}>
                <th scope="row">{k === "credentials" ? "Чужие данные" : "Смена пользователя"}</th>
                {[a[k], b[k]].map((v, i) => (
                  <td key={i}>
                    {count(v.missed)} из {count(v.total)}
                    <small>Медиана {seconds(v.median_s)}</small>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        <p>
          От первого действия в инциденте до тревоги отводится {r.parameters.window_s} секунд. Медиана
          рассчитана только для выявленных эпизодов. Прочерк означает отсутствие обнаружений.
        </p>
      </details>
    </section>
  )
}

function Gate({ run }: { run: Run }) {
  const r = run.result
  const first = r.protocol === 1
  const stats = first
    ? r.candidates.find((c) => c.engine === r.selected.engine)?.validation
    : r.admission.stats
  if (!stats) return <Warning text="В этом запуске нет данных для проверки условий." />
  const title = first
    ? "Первый протокол без независимого допуска"
    : run.permission
      ? "Независимая проверка пройдена"
      : "Независимая проверка не пройдена"
  return (
    <section className="panel labGate" id="labGate" tabIndex={-1}>
      <h2>{title}</h2>
      <p>
        {first
          ? (r.selected.eligible ? "Валидация пройдена. " : "Условия валидации не выполнены. ") +
            "Модель и порог выбраны на одной выборке. Рядом приведён результат группы B на новых аккаунтах."
          : `Для допуска важны все четыре границы. Оценка по ${count(r.admission.pairs)} парам, ${count(r.admission.resamples)} повторных выборок. Уровень каждой односторонней границы 98,75%.`}
      </p>
      {!first && !r.tuning.B.passed && (
        <p className="labFail">
          На этапе подбора не достигнуты требуемые 85% обнаружений обоих сценариев.
        </p>
      )}
      <table
        className="labTable labConditions"
        aria-label={first ? "Проверка условий валидации" : "Проверка допуска"}
      >
        <thead>
          <tr>
            <th>Показатель</th>
            <th>{first ? "Валидация" : "Оценка"}</th>
            <th>{first ? "Группа B" : "Граница"}</th>
            <th>Условие</th>
            <th>Итог</th>
          </tr>
        </thead>
        <tbody>
          {metrics.map((k) => {
            const upper = ordinary(k)
            const bound = first ? undefined : r.admission.bounds[k]
            const limit =
              bound?.limit ??
              (k === "read" ? null : upper ? r.parameters.max_false_rate : r.parameters.min_detection)
            const observed = r.ab.B[k].rate
            const valid =
              bound?.passed ??
              (limit === null || observed === null
                ? null
                : upper
                  ? observed <= limit
                  : observed >= limit)
            return (
              <tr key={k}>
                <th scope="row">{labels[k]}</th>
                <td>
                  <Ratio value={stats[k]} />
                </td>
                <td>
                  {!bound ? (
                    <Ratio value={r.ab.B[k]} />
                  ) : (
                    <>
                      {percent(bound.bound)}
                      <small>{upper ? "Верхняя" : "Нижняя"}</small>
                    </>
                  )}
                </td>
                <td>{limit === null ? "—" : (upper ? "≤ " : "≥ ") + percent(limit)}</td>
                <td className={valid === false ? "labFail" : ""}>
                  {valid === null
                    ? "Вне отбора"
                    : bound?.variable === false
                      ? "Мало данных"
                      : valid
                        ? "Выполнено"
                        : "Не выполнено"}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
      <p>
        {first
          ? "Итог по строкам относится к группе B. Для обычных чтений протокол не задавал предела ложных тревог."
          : "Пороги зафиксированы до этой проверки. Для итогового сравнения использованы другие аккаунты."}
      </p>
    </section>
  )
}
type Variant = { label: string; scores: Stats }
function ScoreTable({ variants, title }: { variants: Variant[]; title: string }) {
  const short = ["Ложные на входе", "Ложные на чтении", "Чужие данные", "Смена пользователя"]
  return (
    <table className="labTable labVariants" aria-label={title}>
      <thead>
        <tr>
          <th>Вариант</th>
          {short.map((s) => (
            <th key={s}>{s}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {variants.map((v) => (
          <tr key={v.label}>
            <th scope="row">{v.label}</th>
            {metrics.map((k, i) => (
              <td key={k} data-title={short[i]}>
                <Ratio value={v.scores[k]} />
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function Details({ result: r, revision }: { result: Result; revision: string }) {
  const groups = r.clusters
  const variants =
    r.protocol === 1
      ? [
          ...r.candidates.map((c) => ({
            label: engines[c.engine] + " · " + c.threshold,
            scores: c.test,
          })),
          { label: "B только при входе", scores: r.login_only },
        ]
      : [
          { label: "Первая модель · 65", scores: r.replay.frozen },
          { label: "Каскад", scores: r.replay.B },
          {
            label: `С DBSCAN · ${r.tuning.grouped.thresholds.login} / ${r.tuning.grouped.thresholds.read}`,
            scores: r.replay.grouped,
          },
          { label: "С DBSCAN при порогах B", scores: r.replay.shared },
        ]
  const events = r.protocol === 2 ? r.stress.coverage.events : null
  return (
    <section className="panel labDetails">
      <details>
        <summary>Модели на одном потоке событий</summary>
        <div>
          <p>
            Первые два столбца с результатами показывают ложные тревоги на обычных действиях. Последние
            два показывают обнаруженные инциденты. Числа рядом с названием модели обозначают пороги.
          </p>
          <ScoreTable title="Контрольные варианты" variants={variants} />
          <p>
            Число групп DBSCAN — {groups.count}. Из {count(groups.profiles)} обучающих профилей вне групп
            осталось {count(groups.noise)}. В итоговом потоке для {count(groups.test_events.cold)}{" "}
            событий не хватало истории, ещё {count(groups.test_events.noise)} оказались вне групп.
          </p>
        </div>
      </details>
      {r.protocol === 2 && events && (
        <details>
          <summary>Влияние потерь данных</summary>
          <div>
            <p>
              Доступно {count(events.seen)} из {count(events.total)} событий. Полностью исключено визитов
              — {count(r.stress.lost_visits)}. В остальных пропущено ещё{" "}
              {count(r.stress.lost_events_in_remaining)} действий.
            </p>
            <ScoreTable
              title="Проверка каскада при потере данных"
              variants={[
                { label: "Без потерь", scores: r.replay.B },
                { label: "Среди доступных", scores: r.stress.observed.B },
                { label: "По исходным знаменателям", scores: r.stress.overall.B },
              ]}
            />
            <p>
              Две последние строки относятся к одному потоку с потерями. В последней строке скрытые
              целиком инциденты засчитаны как пропуски.
            </p>
          </div>
        </details>
      )}
      <details>
        <summary>Выборки и проверка расчёта</summary>
        <div>
          <table className="labTable labSplits" aria-label="Объём синтетических выборок">
            <thead>
              <tr>
                <th>Этап</th>
                <th>Пар</th>
                <th>Аккаунтов</th>
                <th>Событий</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(stages).map(([key, title]) => {
                const split = r.splits[key]
                return (
                  split && (
                    <tr key={key}>
                      <th scope="row">{title}</th>
                      <td>{count(split.pairs)}</td>
                      <td>{count(split.accounts)}</td>
                      <td>{count(split.events)}</td>
                    </tr>
                  )
                )
              })}
            </tbody>
          </table>
          <p>
            В каждой выборке свои аккаунты и период. Интервал разности A/B для обычных входов рассчитан
            по {count(r.delta.resamples)} повторным выборкам целых пар.
          </p>
          <p>
            Python {r.versions.python} · scikit-learn {r.versions.scikit_learn} · NumPy{" "}
            {r.versions.numpy} · SciPy {r.versions.scipy}
          </p>
          <dl className="labDigests">
            <dt>Код запуска</dt>
            <dd>{r.revision}</dd>
            <dt>Код сервера</dt>
            <dd>{revision}</dd>
            <dt>Данные · SHA-256</dt>
            <dd>{r.input_sha256}</dd>
            <dt>Модель · SHA-256</dt>
            <dd>{r.model_sha256}</dd>
            <dt>Строки · SHA-256</dt>
            <dd>{r.rows_sha256}</dd>
            {r.protocol === 2 && (
              <>
                <dt>Эталон · SHA-256</dt>
                <dd>{r.reference_sha256}</dd>
              </>
            )}
          </dl>
        </div>
      </details>
    </section>
  )
}

function Report({
  run,
  revision,
  active,
  locked,
  choose,
}: {
  run: Run
  active?: Run
  revision: string
  locked: boolean
  choose: (id: number) => void
}) {
  const { send } = useApp()
  const r = run.result
  const activeText = run.active
    ? "Наблюдение включено"
    : active
      ? `Сейчас наблюдает модель из запуска № ${active.id}`
      : "Наблюдение выключено"
  return (
    <>
      <div className="labReportHead">
        <div>
          <div className="labVerdict">
            <h2>
              Протокол {r.protocol} · запуск № {run.id}
            </h2>
            <a href="#labGate" className={r.protocol === 2 && !run.permission ? "labFail" : ""}>
              {r.protocol === 1
                ? "Допуск не проверялся"
                : run.permission
                  ? "Допуск пройден"
                  : "Допуск не пройден"}
            </a>
          </div>
          <p>
            <Thresholds result={r} /> · зерно {run.seed} · {count(r.splits.test.events)} событий
          </p>
          <p className="labPrintOnly">
            Контур входа · {new Date(run.created).toLocaleString("ru-RU")} · {r.revision}
          </p>
        </div>
        <div className="labExports labNoPrint" aria-label="Экспорт результатов">
          <Download aria-hidden="true" />
          {(
            [
              ["summary", "Сводка"],
              ["log", "Журнал"],
              ["model", "Модель"],
            ] as const
          ).map(([format, name]) => (
            <a
              key={format}
              href={`/api/export?run=${run.id}&format=${format}`}
              download
              title={name + " · JSON"}
            >
              {name}
            </a>
          ))}
          <button onClick={() => window.print()}>
            <Printer aria-hidden="true" />
            Печать
          </button>
        </div>
      </div>
      <ComparisonChart result={r} />
      <Gate run={run} />
      <div className="labObserve labNoPrint">
        <div>
          <h3>{activeText}</h3>
          <p>Модель записывает оценки входов и чтений. Доступ определяют правила сайта.</p>
        </div>
        <button
          className="secondary"
          disabled={locked || (!run.active && !r.recounted)}
          onClick={() =>
            send("research", { kind: run.active ? "disable" : "observe", run: run.id }, () =>
              choose(run.id),
            )
          }
        >
          {run.active ? <EyeOff /> : <Eye />}
          {run.active
            ? "Отключить наблюдение"
            : active
              ? "Переключить на этот запуск"
              : "Включить наблюдение"}
        </button>
      </div>
      <Details result={r} revision={revision} />
      <p className="labFoot">
        {r.recounted ? "Журнал прошёл независимый пересчёт. " : "Независимый пересчёт не подтверждён. "}
        Данные синтетические. По ним нельзя оценить точность защиты на реальных пользователях.
      </p>
    </>
  )
}

export default function Lab() {
  const { send, online, busy, state } = useApp()
  const [protocol, setProtocol] = useState<Protocol>(2)
  const [seed, setSeed] = useState(defaults[protocol])
  const [selected, choose] = useState<number>()
  const [starting, setStarting] = useState(false)
  const [watch, setWatch] = useState(false)
  const { data, error } = useRead<LabData>("lab", watch || starting ? 6000 : 0)
  useEffect(
    () => setWatch(!!data?.running || (!!error && !!state.user?.owner)),
    [data?.running, error, state.user?.owner],
  )
  const running = starting || !!data?.running
  const locked = busy || !online || !data || !!error || !state.user?.owner
  const current = data?.runs.find((r) => r.id === selected) ?? data?.runs[0]
  const active = data?.runs.find((r) => r.active)
  const valid = /^\d{1,10}$/.test(seed) && Number(seed) <= 2147483647
  const isDefault = seed === defaults[protocol]
  async function start() {
    if (locked || running || !valid) return
    setStarting(true)
    try {
      await send("research", { kind: "run", protocol, seed: Number(seed) }, (reply) => {
        if (typeof reply.run === "number") choose(reply.run)
      })
    } finally {
      setStarting(false)
    }
  }
  if (!data) return error ? <Warning text={error} /> : <p role="status">Загружаем историю запусков…</p>
  return (
    <div className="lab">
      <Warning text={error} />
      <form
        className="labStart labNoPrint"
        onSubmit={(e) => {
          e.preventDefault()
          start()
        }}
      >
        <label>
          Протокол
          <select
            aria-label="Протокол"
            value={protocol}
            onChange={(e) => {
              const n = Number(e.target.value) as Protocol
              setProtocol(n)
              setSeed(defaults[n])
            }}
            disabled={running}
          >
            <option value="1">1 · Четыре модели</option>
            <option value="2">2 · Вход и чтение</option>
          </select>
        </label>
        <label>
          Зерно
          <input
            type="text"
            inputMode="numeric"
            autoComplete="off"
            value={seed}
            disabled={running}
            aria-invalid={!valid}
            aria-describedby="labSeedNote"
            onChange={(e) => setSeed(e.target.value)}
          />
        </label>
        <button className="primary" disabled={locked || running || !valid}>
          <Play aria-hidden="true" />
          {running ? "Идёт расчёт…" : "Запустить эксперимент"}
        </button>
        {current && (
          <label className="labHistory">
            История запусков
            <select
              aria-label="История запусков"
              value={current.id}
              onChange={(e) => choose(Number(e.target.value))}
            >
              {data.runs.map((run) => (
                <option key={run.id} value={run.id}>
                  № {run.id} · {stamp(run.created)} · протокол {run.result.protocol} · зерно {run.seed}
                  {run.active ? " · наблюдение" : ""}
                </option>
              ))}
            </select>
          </label>
        )}
        <p className="labHint" id="labSeedNote" role="status">
          {running
            ? "Сервер обучает модели и проверяет журнал. Расчёт может занять до трёх минут."
            : !valid
              ? "Введите целое число от 0 до 2 147 483 647."
              : isDefault
                ? "Синтетические события. Запуск не меняет правила доступа на сайтах."
                : "Зерно отличается от основного опыта. "}
          {!running && !isDefault && (
            <button className="link" type="button" onClick={() => setSeed(defaults[protocol])}>
              Вернуть {defaults[protocol]}
            </button>
          )}
        </p>
      </form>
      {current ? (
        <Report
          key={current.id}
          run={current}
          active={active}
          revision={data.revision}
          locked={locked}
          choose={choose}
        />
      ) : (
        <section className="panel labEmpty">
          <h2>{running ? "Первый расчёт выполняется" : "Сохранённых запусков пока нет"}</h2>
          <p>
            {protocol === 2
              ? "Второй протокол отдельно оценивает вход и чтение. Он проверит условия допуска на новых аккаунтах и покажет, что изменится при потере записей."
              : "Первый протокол сравнит случайный лес и Isolation Forest с группировкой профилей и без неё. Затем проверит выбранную модель на новых аккаунтах."}
          </p>
          <p>
            После расчёта здесь появятся сравнение с правилом нового IP, результат проверки и файлы для
            пересчёта.
          </p>
        </section>
      )}
    </div>
  )
}
