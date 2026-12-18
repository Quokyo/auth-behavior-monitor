import { useState } from "react"
import { CheckCircle2, Fingerprint, KeyRound, Monitor, ShieldCheck, ShieldQuestion } from "lucide-react"
import { Password, Qr } from "./main"
import { useApp, type Reply } from "./client"
import { operations, outcomes, stamp, type Op } from "./types"
import { Pill } from "./Dashboard"
import { Participation } from "./Participation"

type Session = { sid: string; device: string; started: string; last: string; expires: string }
type RecordRow = {
  op: Op
  actual: string
  outcome: string
  at: string
  eid: string
  sid: string
  fallback: boolean
}
export type AccountData = { sessions: Session[]; recent: RecordRow[] }
export function Account({ data }: { data: AccountData }) {
  const { state, busy, send, online } = useApp()
  const user = state.user!
  const [current, old] = useState(""),
    [fresh, change] = useState(""),
    [password, pass] = useState("")
  const [factor, enroll] = useState<Reply>(),
    [otp, code] = useState("")
  const disable = busy || !online
  return (
    <div className="stack accountPage">
      <div>
        <h1>Безопасность аккаунта</h1>
        <p>
          {user.username} · профиль <code>{user.subject.slice(0, 8)}</code>
        </p>
      </div>
      {user.study && state.pilot && <Participation />}
      <div className="gridTwo">
        <section className="siteCard stack">
          <h2 className="row">
            <Fingerprint />
            Одноразовые коды
          </h2>
          {user.otp ? (
            <>
              <div className="notice">
                <CheckCircle2 />
                Аутентификатор подключён
              </div>
              <p>
                Для подтверждения действий вводите новый шестизначный код из приложения. Повторно
                использовать код нельзя.
              </p>
            </>
          ) : (
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault()
                if (!factor) send("enroll", { password }, (r) => enroll(r))
                else
                  send("activate", { password, otp }, () => {
                    pass("")
                    code("")
                    enroll(undefined)
                  })
              }}
            >
              <p>
                Подключите приложение-аутентификатор заранее. Если его нет, защищённое действие с
                запросом кода будет запрещено.
              </p>
              <Password title="Текущий пароль для настройки" value={password} onChange={pass} />
              {factor && (
                <>
                  <Qr reply={factor} />
                  <label>
                    Код из приложения
                    <input
                      required
                      pattern="[0-9]{6}"
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      value={otp}
                      onChange={(e) => code(e.target.value)}
                    />
                  </label>
                </>
              )}
              <button className="secondary" disabled={disable}>
                {factor ? "Подтвердить привязку" : "Получить QR-код"}
              </button>
            </form>
          )}
        </section>
        <form
          className="siteCard stack"
          onSubmit={(e) => {
            e.preventDefault()
            send("password", { password: current, new: fresh }, () => {
              old("")
              change("")
            })
          }}
        >
          <h2 className="row">
            <KeyRound />
            Пароль
          </h2>
          <p>Другие сеансы завершатся сразу после смены пароля.</p>
          <Password title="Действующий пароль" value={current} onChange={old} />
          <Password fresh title="Новый пароль" value={fresh} onChange={change} />
          <button className="primary" disabled={disable}>
            Сменить пароль
          </button>
        </form>
      </div>
      <section className="siteCard stack">
        <h2>Мои сеансы</h2>
        {data.sessions.map((s) => (
          <div className="between sessionLine" key={s.sid}>
            <div className="row">
              <Monitor size={19} />
              <div>
                <b>{s.device}</b>
                <p>
                  Вход {stamp(s.started)} · активность {stamp(s.last)}
                </p>
              </div>
            </div>
            {s.sid === user.sid ? (
              <Pill color="green">Этот сеанс</Pill>
            ) : (
              <button
                className="secondary"
                disabled={disable}
                onClick={() => send("close", { sid: s.sid })}
              >
                Завершить
              </button>
            )}
          </div>
        ))}
      </section>
      {state.service !== "console" && !user.study && (
        <section className="siteCard stack">
          <h2>История доступа</h2>
          <div>
            {data.recent.map((r) => (
              <div className="between sessionLine" key={r.eid}>
                <div className="row">
                  {r.fallback ? <ShieldQuestion /> : <ShieldCheck />}
                  <div>
                    <b>{operations[r.op]}</b>
                    <p>
                      {stamp(r.at)}
                      {r.fallback ? " · Резервный режим" : ""}
                    </p>
                  </div>
                </div>
                <Pill color={r.actual === "deny" ? "red" : r.actual === "allow" ? "green" : "amber"}>
                  {outcomes[r.outcome]}
                </Pill>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}
