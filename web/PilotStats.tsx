import { useEffect, useState, type ReactNode } from "react"
import { Printer, RefreshCw } from "lucide-react"
import { useRead, Warning } from "./client"
import { names } from "./types"
import "./pilot-stats.css"

const arms = ["A", "B"] as const
const sites = ["shop", "office"] as const
type Arm = (typeof arms)[number]
type Site = (typeof sites)[number]
type Pair<T> = Record<Arm, T>
type Interval = {
  status: "empty" | "few" | "constant" | "ok"
  low: number | null
  high: number | null
}
type Sample = {
  people: number
  actions: number
  detector: boolean
  alerts: number | null
  affected: number | null
  rate: number | null
  mean: number | null
}
type MainSample = Sample & { interval: Interval; zero_upper: number | null }
type Cohort = {
  mode: "server" | "local"
  end: number
  finished: boolean
  enrolled: Pair<Record<Site | "people" | "both", number>>
  primary: Pair<MainSample> & { difference: { estimate: number | null; interval: Interval } }
  slices: Record<Site | "first" | "cold" | "task" | "read", Pair<Sample>>
  flow: Record<"login" | "read", Pair<Record<string, number>>>
}
type PilotData = {
  cohorts: Cohort[]
  delivery: Record<Site, { queue: number | null; lost: number | null }>
  min_people: number
  resamples: number
}

const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 })
const finish = new Intl.DateTimeFormat("ru-RU", {
  dateStyle: "short",
  timeStyle: "short",
  timeZone: "UTC",
})
function percent(value: number | null) {
  return value == null ? "—" : number.format(value * 100) + " %"
}
function points(value: number) {
  const sign = value > 0 ? "+" : value < 0 ? "−" : ""
  return sign + number.format(Math.abs(value) * 100) + " п. п."
}
function range(interval: Interval) {
  if (interval.status === "few") return "Малая группа"
  if (interval.status === "constant") return "Нет разброса"
  if (interval.low == null || interval.high == null) return "—"
  return percent(interval.low) + " … " + percent(interval.high)
}
function describe(batch: Cohort, index: number) {
  const mode = batch.mode === "server" ? "Сервер" : "Локальный запуск"
  return index + 1 + ". " + mode + " · до " + finish.format(batch.end * 1000) + " UTC"
}
function Row({ label, value }: { label: string; value: (arm: Arm) => ReactNode }) {
  return (
    <tr>
      <th scope="row">{label}</th>
      {arms.map((arm) => (
        <td key={arm}>{value(arm)}</td>
      ))}
    </tr>
  )
}
function Columns({ label }: { label: string }) {
  return (
    <thead>
      <tr>
        <th scope="col">{label}</th>
        <th scope="col">A · Новый IP</th>
        <th scope="col">B · Модель</th>
      </tr>
    </thead>
  )
}

function Results({ batch, data }: { batch: Cohort; data: PilotData }) {
  const { primary: main, enrolled } = batch
  const { estimate, interval } = main.difference
  return (
    <>
      <div className="psDifference">
        <h3>Разность средних долей тревог, B − A</h3>
        {estimate == null ? (
          <p>Сравнение появится, когда в каждой группе будет хотя бы один подходящий вход.</p>
        ) : (
          <>
            <strong>{points(estimate)}</strong>
            <p>
              {interval.status === "ok"
                ? "95%-й интервал от " + points(interval.low!) + " до " + points(interval.high!)
                : "Для разности интервал пока не рассчитан."}
            </p>
          </>
        )}
      </div>
      <p>
        Берём успешные входы с историей, которые участники сами отметили как свои при обычном посещении.
        Исключаем резервные решения и события без оценки. Объединяем оба сайта и даём каждому человеку
        одинаковый вес.
      </p>
      <table className="psTable" aria-label="Основное сравнение входов">
        <Columns label="Обычные входы" />
        <tbody>
          <Row label="Среднее по людям" value={(a) => <strong>{percent(main[a].mean)}</strong>} />
          <Row label="95%-й интервал" value={(a) => range(main[a].interval)} />
          <Row
            label="Люди с данными / участники"
            value={(a) => main[a].people + " / " + enrolled[a].people}
          />
          <Row label="Хотя бы одна тревога" value={(a) => main[a].affected + " из " + main[a].people} />
          <Row label="Тревоги / входы" value={(a) => main[a].alerts + " / " + main[a].actions} />
          <Row label="Доля по всем входам" value={(a) => percent(main[a].rate)} />
        </tbody>
      </table>
      <div className="psNotes">
        {arms.map(
          (arm) =>
            main[arm].zero_upper != null && (
              <p key={arm}>
                Среди участников группы {arm} с подходящими входами тревогу получили 0 из{" "}
                {main[arm].people}. Верхняя односторонняя граница 95 % для доли людей хотя бы с одной
                тревогой равна {percent(main[arm].zero_upper)} при независимых участниках с одинаковой
                вероятностью тревоги.
              </p>
            ),
        )}
        <p>
          Для интервала нужны разные доли и минимум {data.min_people} человек с данными в группе. Для
          разности эти условия должны выполниться в обеих группах. В каждом из{" "}
          {number.format(data.resamples)} повторов заново выбираем людей со всеми их действиями. Прочерк
          означает, что оценки нет.
        </p>
        <p>
          Участники сами отмечают действия. Если одна группа делает это чаще другой, сравнение может быть
          смещено. По этим данным нельзя оценить долю обнаруженных атак или обосновать блокировки.
        </p>
      </div>
    </>
  )
}

const slices: [keyof Cohort["slices"], string][] = [
  ["shop", "Модуль · входы"],
  ["office", "Бюро · входы"],
  ["first", "Первый вход на сайте"],
  ["cold", "Без истории"],
  ["task", "Задания инструктажа"],
  ["read", "Обычные просмотры"],
]
function Subsets({ batch }: { batch: Cohort }) {
  const { enrolled } = batch
  return (
    <div className="psBlock">
      <h3>Сайты и условия наблюдения</h3>
      <p>
        Для каждого среза показаны средняя доля по людям, число тревог и число действий. Входы по сайтам
        относятся к основному сравнению. Остальные срезы могут пересекаться.
      </p>
      <table className="psTable" aria-label="Участники и дополнительные срезы">
        <Columns label="Участники" />
        <tbody>
          <Row label="Только «Модуль»" value={(a) => enrolled[a].shop - enrolled[a].both} />
          <Row label="Только «Бюро»" value={(a) => enrolled[a].office - enrolled[a].both} />
          <Row label="Оба сайта" value={(a) => enrolled[a].both} />
        </tbody>
        <tbody className="psSlices">
          {slices.map(([key, label]) => (
            <Row
              key={key}
              label={label}
              value={(a) => {
                const item = batch.slices[key][a]
                return (
                  <>
                    {item.detector ? percent(item.mean) : "Нет детектора"}
                    <small>
                      {item.detector ? item.alerts + " / " + item.actions : item.actions + " просм."} ·{" "}
                      {item.people} чел.
                    </small>
                  </>
                )
              }}
            />
          ))}
        </tbody>
      </table>
      <p>
        Первую попытку учитываем на каждом сайте отдельно. В таблицу тревог она входит только после
        успешного входа, оценки и разметки. Правило нового IP работает только при входе.
      </p>
    </div>
  )
}

const counts = [
  ["received", "Получено"],
  ["ordinary", "Своё при обычном посещении"],
  ["task", "Своё по заданию"],
  ["unknown", "Не узнаю"],
  ["unmarked", "Без разметки"],
  ["first", "Первая попытка"],
  ["cold", "Без истории"],
  ["fallback", "Резервное решение"],
  ["unavailable", "Нет оценки"],
  ["pending", "Без итога"],
  ["failed", "Не завершено успешно"],
  ["invalid", "Недействительно"],
  ["simulated", "Симуляции"],
  ["mismatch", "Ошибка назначения"],
  ["wrong_model", "Другая модель или порог"],
  ["missing_support", "История неизвестна"],
  ["conflict", "Подтверждён инцидент"],
]
function Evidence({ flow }: { flow: Cohort["flow"] }) {
  return (
    <div className="psBlock">
      <h3>Разметка и исключения</h3>
      <p>В одном действии могут совпасть несколько причин. Ответ «Не узнаю» не подтверждает инцидент.</p>
      <table className="psTable psFlow" aria-label="Полученные события и причины исключений">
        <thead>
          <tr>
            <th rowSpan={2} scope="col">
              События
            </th>
            <th colSpan={2} scope="colgroup">
              Входы
            </th>
            <th colSpan={2} scope="colgroup">
              Просмотры
            </th>
          </tr>
          <tr>
            {["login", "read"].flatMap((op) =>
              arms.map((a) => (
                <th scope="col" key={op + a}>
                  {a}
                </th>
              )),
            )}
          </tr>
        </thead>
        <tbody>
          {counts.map(([key, label]) => (
            <tr key={key}>
              <th scope="row">{label}</th>
              {arms.map((a) => (
                <td key={"login" + a}>{flow.login[a][key]}</td>
              ))}
              {arms.map((a) => (
                <td key={"read" + a}>{key === "first" ? "—" : flow.read[a][key]}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Delivery({ delivery }: { delivery: PilotData["delivery"] }) {
  return (
    <div className="psBlock psDelivery">
      <h3>Доставка сообщений со всех аккаунтов</h3>
      <p>
        Приведена последняя сводка со всего сайта. Потерянные сообщения нельзя распределить по группам.
        Прочерк означает, что сайт не прислал значение.
      </p>
      <table className="psTable" aria-label="Последние данные сайтов о доставке">
        <thead>
          <tr>
            <th scope="col">Сайт</th>
            <th scope="col">В очереди</th>
            <th scope="col">Потеряно</th>
          </tr>
        </thead>
        <tbody>
          {sites.map((site) => (
            <tr key={site}>
              <th scope="row">{names[site]}</th>
              <td>{delivery[site].queue ?? "—"}</td>
              <td>{delivery[site].lost ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Report({
  data,
  index,
  select,
}: {
  data: PilotData
  index: number
  select: (i: number) => void
}) {
  const batch = data.cohorts[index]
  return (
    <>
      {!batch ? (
        <div className="psNotes">
          <h3>Пока нет подтверждённых участников</h3>
          <p>
            Для набора включите наблюдение во втором эксперименте с зерном 8601. Выдайте одно приглашение
            на человека для обоих сайтов. После согласия участники отмечают свои обычные действия и
            задания инструктажа отдельно.
          </p>
          <p>
            Для основного сравнения нужны повторные входы с историей. Локальные запуски и серверные
            данные отображаются раздельно.
          </p>
        </div>
      ) : (
        <>
          <div className="psSelection">
            {data.cohorts.length > 1 && (
              <select
                aria-label="Набор пилота"
                value={index}
                onChange={(event) => select(Number(event.target.value))}
              >
                {data.cohorts.map((b, i) => (
                  <option key={i} value={i}>
                    {describe(b, i)}
                  </option>
                ))}
              </select>
            )}
            <p>{describe(batch, index)}</p>
            <span>{batch.finished ? "Набор завершён" : "Промежуточные данные"}</span>
          </div>
          <p>
            {batch.mode === "local"
              ? "Локальный запуск нужен для проверки процедуры. В серверное сравнение эти данные не входят."
              : "Режим сервера не подтверждает участие человека. Для выводов используйте только набор добровольцев."}{" "}
            При отзыве согласия и удалении записей числа могут уменьшиться.
          </p>
          <Results batch={batch} data={data} />
          <div className="psExtras">
            <Subsets batch={batch} />
            <Evidence flow={batch.flow} />
          </div>
        </>
      )}
      <Delivery delivery={data.delivery} />
    </>
  )
}

// Keep the same cohort on refresh without exposing any invitation or model identifiers.
function cohortKeys(batches: Cohort[]) {
  const keys = batches.map((b) => b.mode + "-" + b.end)
  const total = new Map<string, number>()
  const ordinal = keys.map((key) => {
    const n = (total.get(key) ?? 0) + 1
    total.set(key, n)
    return n
  })
  return keys.map((key, i) => [key, ordinal[i], total.get(key)].join("/"))
}

type Controls = {
  reload: () => void
  picked: string
  choose: (key: string) => void
}

function Readout({ reload, picked, choose }: Controls) {
  const { data, error } = useRead<PilotData>("pilot-stats", 0)
  const keys = cohortKeys(data?.cohorts ?? [])
  const first = keys[0] ?? ""
  const index = picked ? keys.indexOf(picked) : 0
  useEffect(() => {
    if (data && !error && (!picked || !first)) choose(first)
  }, [data, error, picked, first, choose])
  return (
    <section className="pilotStats panel" aria-labelledby="pilot-stats-title">
      <header>
        <h2 id="pilot-stats-title">Сравнение групп</h2>
        <div className="psActions">
          <button type="button" onClick={reload} disabled={!error && !data}>
            <RefreshCw size={16} /> Обновить
          </button>
          {!error && data && data.cohorts[index] && (
            <button type="button" onClick={() => window.print()}>
              <Printer size={16} /> Печать
            </button>
          )}
        </div>
      </header>
      {error ? (
        <Warning text={error} />
      ) : data && first && index < 0 ? (
        <div className="psNotes">
          <p>Прежний набор больше недоступен. Проверьте период и режим перед сравнением.</p>
          <button type="button" className="link" onClick={() => choose(first)}>
            Открыть {describe(data.cohorts[0], 0)}
          </button>
        </div>
      ) : data ? (
        <Report data={data} index={index} select={(i) => choose(keys[i])} />
      ) : (
        <p role="status">Считаем показатели…</p>
      )}
    </section>
  )
}

export default function PilotStats() {
  const [revision, bump] = useState(0)
  const [picked, choose] = useState("")
  return <Readout key={revision} picked={picked} choose={choose} reload={() => bump((n) => n + 1)} />
}
