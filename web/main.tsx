import "@fontsource/ibm-plex-sans/latin-400.css"
import "@fontsource/ibm-plex-sans/cyrillic-400.css"
import "@fontsource/ibm-plex-sans/latin-500.css"
import "@fontsource/ibm-plex-sans/cyrillic-500.css"
import "@fontsource/ibm-plex-sans/latin-600.css"
import "@fontsource/ibm-plex-sans/cyrillic-600.css"
import "@fontsource-variable/manrope"
import "@fontsource/ibm-plex-mono/500.css"
import { useEffect, useState } from "react"
import { createRoot } from "react-dom/client"
import {
  ArrowRight,
  Box,
  BriefcaseBusiness,
  Check,
  ChevronDown,
  Eye,
  EyeOff,
  Fingerprint,
  Globe2,
  KeyRound,
  LaptopMinimal,
  LockKeyhole,
  LogOut,
  Radar,
  ShieldCheck,
  UserRound,
} from "lucide-react"
import { Mark, SessionProvider, useApp, Warning, type Reply } from "./client"
import { names, scenarios } from "./types"
import Dashboard from "./Dashboard"
import "./style.css"
import "./sites.css"
import "./watch.css"
import { EntranceStory } from "./Watch"
import Sites from "./Sites"
import { PilotForm } from "./Participation"

export function Mode() {
  const { state } = useApp()
  return (
    <span className="mode">
      {state.remote ? <Globe2 /> : <LaptopMinimal />}
      {state.remote ? "Удалённый сервер" : "Локальный стенд"}
    </span>
  )
}
export function Logout() {
  const { busy, send, online } = useApp()
  return (
    <button
      className="icon logout"
      disabled={busy || !online}
      title="Выйти"
      aria-label="Выйти"
      onClick={() => send("logout")}
    >
      <LogOut size={18} />
    </button>
  )
}
export function Brand() {
  const { state } = useApp()
  return (
    <span className="brand">
      {state.service === "console" ? (
        <Mark />
      ) : (
        <span className="siteMark">{state.service === "shop" ? <Box /> : <BriefcaseBusiness />}</span>
      )}
      {names[state.service]}
    </span>
  )
}
export function Scenario() {
  const { state, send, busy } = useApp()
  if (state.remote || state.service === "console" || state.user?.study) return null
  return (
    <label className="scenario">
      <Radar size={17} />
      <span>Учебная среда</span>
      <select
        aria-label="Условия входа"
        value={state.scenario}
        disabled={busy}
        onChange={(e) => send("scenario", { name: e.currentTarget.value })}
      >
        {Object.entries(scenarios).map(([v, n]) => (
          <option key={v} value={v}>
            {n}
          </option>
        ))}
      </select>
      <ChevronDown size={16} />
    </label>
  )
}
export function Password({
  title = "Пароль",
  fresh = false,
  value,
  onChange,
}: {
  title?: string
  fresh?: boolean
  value: string
  onChange: (s: string) => void
}) {
  const [show, toggle] = useState(false)
  return (
    <label>
      {title}
      <div className="inputIcon">
        <LockKeyhole />
        <input
          required
          type={show ? "text" : "password"}
          autoComplete={fresh ? "new-password" : "current-password"}
          minLength={fresh ? 15 : 1}
          maxLength={128}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={fresh ? "Не меньше 15 символов" : "Введите пароль"}
        />
        <button
          type="button"
          className="icon"
          aria-label={show ? "Скрыть пароль" : "Показать пароль"}
          onClick={() => toggle(!show)}
        >
          {show ? <EyeOff /> : <Eye />}
        </button>
      </div>
    </label>
  )
}
export function Qr({ reply }: { reply: Reply }) {
  return (
    <div className="qr">
      <img src={reply.qr} alt="QR-код аутентификатора" />
      <div>
        <b>Добавьте аккаунт в приложение для одноразовых кодов</b>
        <details>
          <summary>Ввести ключ вручную</summary>
          <code>{reply.secret}</code>
        </details>
      </div>
    </div>
  )
}
function SignIn() {
  const { state, send, busy, error, clear, online } = useApp()
  const owner = state.service === "console",
    setup = state.setup
  const [signup, change] = useState(setup)
  const [study, showStudy] = useState<"join" | "withdraw">()
  function showForm(mode?: "join" | "withdraw", hint = "", login = "") {
    clear()
    showStudy(mode)
    change(false)
    user(login)
    pass("")
    code("")
    ask(false)
    enroll(undefined)
    say(hint)
  }
  const [username, user] = useState(""),
    [password, pass] = useState(""),
    [otp, code] = useState("")
  const [factor, enroll] = useState<Reply>(),
    [second, ask] = useState(false)
  const registering = setup || signup
  const title = setup
    ? "Создайте кабинет"
    : registering
      ? "Регистрация"
      : owner
        ? "Вход в кабинет"
        : "Вход в аккаунт"
  const [hint, say] = useState("")
  function toggle() {
    change(!signup)
    code("")
    ask(false)
    clear()
    enroll(undefined)
    say("")
  }
  async function submit() {
    const data = { username, password, otp }
    const r = await send(registering ? "register" : "login", data)
    if (r?.second) ask(true)
    if (registering && r && !r.error && !r.open) {
      change(false)
      code("")
      enroll(undefined)
      say("Аккаунт создан. Войдите с указанным паролем.")
    }
  }
  return (
    <div className="entrance">
      <aside className="cover">
        <Brand />
        <div className="coverCopy">
          <h1>
            {owner
              ? "Журнал входов и действий"
              : state.service === "shop"
                ? "Техника для рабочего стола"
                : "Документы команды"}
          </h1>
          <p>
            {owner
              ? "Проверяйте, с какого устройства вошёл пользователь и как сайт ответил на изменения в сеансе."
              : state.service === "shop"
                ? "Соберите заказ и выберите пункт выдачи. Оплата и доставка в магазине учебные."
                : "Откройте план выставки, проверьте календарь и сохраните личные заметки."}
          </p>
          <EntranceStory role={state.service} />
        </div>
        <footer>
          <span>{owner ? "Кабинет дежурного" : "Учебный сайт"}</span>
          <span>v{state.version}</span>
        </footer>
      </aside>
      <section className="authside">
        <div className="between authTop">
          <span className="mobile">
            <Brand />
          </span>
          <Mode />
        </div>
        {study && state.pilot && !owner ? (
          <PilotForm
            key={study}
            mode={study}
            back={(message, login) => showForm(undefined, message, login)}
          />
        ) : (
          <form
            className="signin stack"
            onSubmit={(e) => {
              e.preventDefault()
              submit()
            }}
          >
            <div>
              <h1>{title}</h1>
              <p>
                {setup
                  ? "Задайте логин и пароль первого администратора"
                  : registering
                    ? "Выберите вымышленный логин и отдельный учебный пароль"
                    : "Введите данные " + (owner ? "оператора" : "учебного аккаунта")}
              </p>
            </div>
            {hint && (
              <div className="notice">
                <Check />
                {hint}
              </div>
            )}
            <label>
              Логин
              <div className="inputIcon">
                <UserRound />
                <input
                  required
                  autoFocus
                  autoComplete="username"
                  placeholder={owner ? "Логин оператора" : "Логин на сайте"}
                  value={username}
                  onChange={(e) => user(e.target.value)}
                  minLength={3}
                  maxLength={32}
                  pattern="[a-zA-Z0-9][a-zA-Z0-9_.\-]*"
                  title="От 3 до 32 символов латиницей, без пробелов"
                />
              </div>
            </label>
            <Password fresh={registering} value={password} onChange={pass} />
            {registering && !factor && (
              <button
                type="button"
                className="link"
                disabled={!username || busy}
                onClick={() => send("enroll", { username }, (r) => enroll(r))}
              >
                <Fingerprint />
                Подключить одноразовые коды
              </button>
            )}
            {factor && <Qr reply={factor} />}
            {(second || factor) && (
              <label>
                Код аутентификатора
                <div className="inputIcon">
                  <KeyRound />
                  <input
                    value={otp}
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    onChange={(e) => code(e.target.value)}
                    required
                    pattern="[0-9]{6}"
                    maxLength={6}
                    placeholder="000000"
                  />
                </div>
              </label>
            )}
            <Warning text={error} />
            <button className="primary big" disabled={busy || !online}>
              {setup ? "Создать кабинет" : signup ? "Создать аккаунт" : "Войти"}
              <ArrowRight />
            </button>
            {!owner && !state.remote && (
              <button type="button" className="link center" onClick={toggle}>
                {signup ? "Уже есть аккаунт? Войти" : "Создать учебный аккаунт"}
              </button>
            )}
            {!owner && !signup && state.pilot && (state.pilot.end > 0 || state.remote) && (
              <div className="pilotActions">
                {state.pilot.open && (
                  <button
                    className="link"
                    type="button"
                    disabled={busy}
                    onClick={() => showForm("join")}
                  >
                    Участвовать по приглашению
                  </button>
                )}
                <button
                  className="link"
                  type="button"
                  disabled={busy}
                  onClick={() => showForm("withdraw")}
                >
                  Отозвать согласие
                </button>
              </div>
            )}
            <Scenario />
          </form>
        )}
        <div className="authFoot">
          <ShieldCheck size={17} />
          {state.remote ? "Подключение по HTTPS" : "Данные остаются на этом устройстве"}
        </div>
      </section>
    </div>
  )
}
function App() {
  const { state } = useApp()
  useEffect(() => {
    document.documentElement.dataset.app = state.service
    document.title = names[state.service]
  }, [state.service])
  return (
    <div className={state.service}>
      {!state.user ? (
        <SignIn />
      ) : state.service === "console" ? (
        <Dashboard key={state.user.sid} />
      ) : (
        <Sites key={state.user.sid} />
      )}
    </div>
  )
}
createRoot(document.getElementById("root")!).render(
  <SessionProvider>
    <App />
  </SessionProvider>,
)
