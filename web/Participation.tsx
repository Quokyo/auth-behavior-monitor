import { useState } from "react"
import { ArrowLeft, ArrowRight, Check, Fingerprint, SquarePen, UserRound } from "lucide-react"
import { Modal, useApp, useRead, Warning, type Reply } from "./client"
import { Password, Qr } from "./main"
import { names, operations, stamp } from "./types"
import "./pilot.css"

export type PilotConfig = {
  open: boolean
  end: number
  contact: string
  version: string
  otp: boolean
  days: number
}

type Entry = {
  eid: string
  at: string
  op: "login" | "read"
  label: "" | "regular" | "unknown"
  source: "" | "ordinary" | "task"
}

const expiry = (end: number) =>
  new Date(end * 1000).toLocaleString("ru-RU", {
    day: "numeric",
    month: "long",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZoneName: "short",
  })

function Conditions({ config }: { config: PilotConfig }) {
  return (
    <div className="pilotTerms">
      <p>
        Проверяем, как часто правило нового адреса и поведенческая модель ошибочно отмечают обычный вход.
        Вы можете отказаться в любой момент.
      </p>
      <dl>
        <dt>Что нужно сделать</dt>
        <dd>
          Заведите по учебному аккаунту на «Модуле» и в «Бюро». Войдите, посмотрите заказы или откройте
          документ, а затем отметьте свои действия. Повторите в другой день.
        </dd>
        <dt>Что записываем</dt>
        <dd>
          Время, операцию, результат, семейство браузера, ОС, тип устройства, число ошибок, метки адреса
          и сети, оценку риска и ваши отметки. Регион учитывается, если доступен. Анализатор не получает
          пароль, полный IP, текст документов и состав заказов.
        </dd>
        <dt>Кто увидит данные</dt>
        <dd>
          Авторизованные операторы видят события своих сайтов. Исследователь связывает два разных профиля
          по одному приглашению. Вариант сравнения назначается случайно и не управляет доступом. Для
          отчёта используются сводные показатели.
        </dd>
        <dt>Срок и удаление</dt>
        <dd>
          Сбор до {expiry(config.end)}. В рабочих базах данные хранятся до {config.days} дней с первого
          согласия. Отзыв на любом из сайтов запускает удаление обоих учебных аккаунтов и связанной
          истории. При потере связи удаление на других узлах продолжится после восстановления. Отдельные
          резервные копии могут сохраняться до истечения их срока.
        </dd>
        <dt>Ответственный за исследование</dt>
        <dd>{config.contact}</dd>
      </dl>
      <p>
        Используйте вымышленные данные и разные учебные пароли. Не указывайте настоящее имя или контакты.
        Никому не передавайте пароль, код из приложения и содержимое сеанса.
      </p>
    </div>
  )
}

function Consequences() {
  return (
    <p className="pilotConsequences">
      С обоих сайтов будут удалены ваши учебные аккаунты, заказы, документы, сеансы, отметки и события
      анализа. Отменить удаление нельзя. При недоступности другой службы запрос останется в очереди.
    </p>
  )
}

type Mode = "join" | "withdraw"
type Exit = (hint?: string, login?: string) => void

export function PilotForm({ mode, back }: { mode: Mode; back: Exit }) {
  const { state, send, error, clear, online, busy } = useApp()
  const config = state.pilot!
  const [accepted, agree] = useState(false)
  const [code, setCode] = useState("")
  const [username, user] = useState("")
  const [password, pass] = useState("")
  const [otp, pin] = useState("")
  const [factor, enroll] = useState<Reply>()
  const [checked, confirm] = useState(false)
  const join = mode === "join"
  const consent = join && !accepted
  const locked = busy || !online
  const title = consent ? "Участие в исследовании" : join ? "Учебный аккаунт" : "Отозвать согласие"
  async function submit() {
    if (locked) return
    if (consent) {
      if (checked && config.open) {
        clear()
        agree(true)
        confirm(false)
      }
      return
    }
    if (join && config.otp && !factor) {
      await send("enroll", { username }, (r) => enroll(r))
      return
    }
    if (!join && !checked) return
    const details = join
      ? { code: code.trim(), consent: accepted, version: config.version }
      : { confirm: checked }
    const reply = await send("pilot", { kind: mode, username, password, otp, ...details })
    if (reply && !reply.error) {
      back(
        join
          ? "Участие подтверждено. Войдите с учебным паролем." +
              (factor ? " Дождитесь следующего кода аутентификатора." : "")
          : String(reply.message),
        join ? username : "",
      )
    }
  }

  return (
    <form
      className={"signin stack pilotForm" + (consent ? " reading" : "")}
      autoComplete="off"
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
    >
      <button className="link" type="button" disabled={busy} onClick={() => back()}>
        <ArrowLeft />
        Вернуться ко входу
      </button>
      <div>
        <h1>{title}</h1>
        <p>
          {names[state.service]} · {state.remote ? "исследование" : "локальная репетиция"}
          {consent ? " · условия " + config.version : ""}
        </p>
      </div>
      {join && !config.open ? (
        <Warning text="Набор закрыт. Войти по новому приглашению нельзя." />
      ) : consent ? (
        <>
          <Conditions config={config} />
          <label className="agreeRow">
            <input
              required
              type="checkbox"
              checked={checked}
              onChange={(e) => confirm(e.target.checked)}
            />
            Я прочитал условия и добровольно соглашаюсь на участие и обработку перечисленных данных.
          </label>
        </>
      ) : (
        <>
          {join ? (
            <>
              <p>
                Один код можно использовать по разу на каждом из двух сайтов. Логин и пароль задайте
                отдельно для этой площадки.
              </p>
              <label>
                Код приглашения
                <input
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  minLength={32}
                  maxLength={32}
                  required
                  value={code}
                  onChange={(e) => setCode(e.target.value.trim())}
                />
              </label>
            </>
          ) : (
            <>
              <Consequences />
              <p>
                Введите данные своего учебного аккаунта на этом сайте. Это можно сделать и после закрытия
                набора, пока аккаунт существует.
              </p>
            </>
          )}
          <label>
            Логин
            <div className="inputIcon">
              <UserRound />
              <input
                required
                minLength={3}
                maxLength={32}
                pattern="[a-zA-Z0-9][a-zA-Z0-9_.\-]*"
                readOnly={!!factor}
                value={username}
                autoComplete="username"
                onChange={(e) => user(e.target.value)}
              />
            </div>
          </label>
          <Password fresh={join} value={password} onChange={pass} />
          {join && !factor && !config.otp && (
            <button
              className="link"
              type="button"
              disabled={locked || !username}
              onClick={() => send("enroll", { username }, (r) => enroll(r))}
            >
              <Fingerprint />
              Подключить одноразовые коды
            </button>
          )}
          {join && config.otp && !factor && (
            <p>
              Для удалённого входа нужен одноразовый код. Сначала добавьте аккаунт в
              приложение-аутентификатор.
            </p>
          )}
          {factor && <Qr reply={factor} />}
          {(!join || factor) && (
            <label>
              Код аутентификатора{!join && !config.otp ? " (если подключён)" : ""}
              <input
                value={otp}
                required={!!factor || config.otp}
                inputMode="numeric"
                autoComplete="one-time-code"
                pattern="[0-9]{6}"
                maxLength={6}
                placeholder="000000"
                onChange={(e) => pin(e.target.value)}
              />
            </label>
          )}
          {!join && (
            <label className="agreeRow">
              <input
                type="checkbox"
                checked={checked}
                required
                onChange={(e) => confirm(e.target.checked)}
              />
              Подтверждаю удаление обоих учебных аккаунтов.
            </label>
          )}
          {join && (
            <details>
              <summary>Посмотреть условия ещё раз</summary>
              <Conditions config={config} />
            </details>
          )}
        </>
      )}
      <Warning text={error} />
      {(!join || config.open) && (
        <button
          className={join ? "primary big" : "dangerBtn"}
          disabled={locked || ((consent || !join) && !checked)}
        >
          {consent
            ? "Продолжить"
            : join
              ? config.otp && !factor
                ? "Получить QR-код"
                : "Подтвердить участие"
              : "Отозвать и удалить аккаунты"}
          {join && <ArrowRight />}
        </button>
      )}
    </form>
  )
}

function MarkAction({ event, close }: { event: Entry; close: () => void }) {
  const { send, busy, online, error } = useApp()
  const [label, mark] = useState(event.label)
  const [source, origin] = useState(event.source)
  return (
    <Modal title="Отметить действие" close={close}>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (label && source)
            send("pilot", { kind: "label", eid: event.eid, label, source }, () => close())
        }}
      >
        <p>
          {operations[event.op]} · {stamp(event.at)}
        </p>
        <fieldset className="pilotOptions">
          <legend>Узнаёте это действие?</legend>
          <label>
            <input
              type="radio"
              name="label"
              checked={label === "regular"}
              onChange={() => mark("regular")}
            />
            Да, это моё действие
          </label>
          <label>
            <input
              type="radio"
              name="label"
              checked={label === "unknown"}
              onChange={() => mark("unknown")}
            />
            Не узнаю или не уверен
          </label>
        </fieldset>
        <fieldset className="pilotOptions">
          <legend>Это время отводилось на задание?</legend>
          <label>
            <input
              type="radio"
              name="source"
              checked={source === "ordinary"}
              onChange={() => origin("ordinary")}
            />
            Нет, обычное посещение
          </label>
          <label>
            <input
              type="radio"
              name="source"
              checked={source === "task"}
              onChange={() => origin("task")}
            />
            Да, работал по инструкции
          </label>
        </fieldset>
        <Warning text={error} />
        <div className="between">
          <button type="button" className="link" onClick={close}>
            Пропустить
          </button>
          <button className="primary" disabled={!label || !source || busy || !online}>
            Сохранить отметку
          </button>
        </div>
      </form>
    </Modal>
  )
}

export function Participation() {
  const { state, send, busy, online, error, clear } = useApp()
  const { data, error: loadError } = useRead<{ events: Entry[]; pending: number }>("pilot", 5000)
  const [selected, choose] = useState<Entry>()
  const [withdraw, ask] = useState(false)
  const pilot = state.pilot!
  function reset() {
    clear()
    ask(false)
    choose(undefined)
  }
  return (
    <section className="siteCard stack participation">
      <div className="between">
        <h2>Мои действия в исследовании</h2>
        {data && (
          <span>
            {data.events.filter((item) => item.label).length} из {data.events.length} отмечено
          </span>
        )}
      </div>
      <p>
        Отметьте свои входы и просмотры. Ответ можно изменить. Здесь показаны последние 100 действий на
        этом сайте. Разметка не влияет на доступ.
      </p>
      <Warning text={loadError} />
      {data &&
        (data.events.length ? (
          <div className="pilotEntries">
            {data.events.map((entry) => (
              <div key={entry.eid} className="between pilotEntry">
                <div>
                  <b>{operations[entry.op]}</b>
                  <p>{stamp(entry.at)}</p>
                </div>
                <span>
                  {entry.label
                    ? (entry.label === "regular" ? "Моё действие" : "Не узнаю") +
                      (entry.source === "task" ? " · по инструкции" : " · обычное")
                    : "Без отметки"}
                </span>
                <button
                  className="secondary"
                  disabled={!online || busy}
                  onClick={() => {
                    clear()
                    choose(entry)
                  }}
                >
                  {entry.label ? <Check /> : <SquarePen />}
                  {entry.label ? "Изменить" : "Отметить"}
                </button>
              </div>
            ))}
          </div>
        ) : (
          <p>Входы и просмотры появятся после регистрации события.</p>
        ))}
      {!!data?.pending && <p role="status">Ожидают подтверждения от сервера · {data.pending}</p>}
      <details>
        <summary>Сроки и условия участия</summary>
        <Conditions config={pilot} />
      </details>
      <div className="between">
        <span>{pilot.contact}</span>
        <button
          className="link pilotDanger"
          onClick={() => {
            clear()
            ask(true)
          }}
        >
          Отозвать согласие
        </button>
      </div>
      {selected && <MarkAction key={selected.eid} event={selected} close={reset} />}
      {withdraw && (
        <Modal title="Прекратить участие?" close={reset}>
          <div className="stack">
            <Consequences />
            <Warning text={error} />
            <div className="between">
              <button type="button" className="secondary" onClick={reset}>
                Остаться
              </button>
              <button
                type="button"
                className="dangerBtn"
                disabled={busy || !online}
                onClick={() => send("pilot", { kind: "withdraw", confirm: true }, reset)}
              >
                Отозвать и удалить аккаунты
              </button>
            </div>
          </div>
        </Modal>
      )}
    </section>
  )
}
