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
  if (state.remote || state.service === "console") return null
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
function Constellation() {
  return (
    <svg className="radar" viewBox="0 0 560 390" fill="none" aria-hidden="true">
      <defs>
        <radialGradient id="core">
          <stop stopColor="#638cff" stopOpacity=".45" />
          <stop offset="1" stopColor="#4a73fd" stopOpacity="0" />
        </radialGradient>
        <linearGradient id="sweep">
          <stop stopColor="#4473ff" stopOpacity="0" />
          <stop offset="1" stopColor="#547ffe" stopOpacity=".65" />
        </linearGradient>
        <pattern id="grid" width="18" height="18" patternUnits="userSpaceOnUse">
          <circle cx="2" cy="2" r="0.85" fill="#7090e8" fillOpacity=".42" />
        </pattern>
      </defs>
      <rect x="4" y="12" width="552" height="360" fill="url(#grid)" />
      <circle cx="280" cy="193" r="190" fill="url(#core)" />
      {[44, 86, 129, 174].map((r, i) => (
        <circle
          key={i}
          cx="280"
          cy="193"
          r={r}
          stroke="#85a6ff"
          strokeOpacity=".38"
          strokeDasharray={i === 2 ? "2 5" : ""}
        />
      ))}
      <path d="M280 19V367 M42 193H518" stroke="#92acf7" opacity=".22" strokeDasharray="4 5" />
      <path d="M280 193L280 19A174 174 0 0 1 437.7 119.5Z" fill="url(#sweep)" />
      <path d="M280 193 437.7 119.5" stroke="#95b5ff" strokeWidth="1.5" />
      <path
        d="M160 256 216 135 280 193 378 235 410 133"
        stroke="#aac3ff"
        opacity=".7"
        strokeDasharray="4 5"
      />
      {[
        [160, 256],
        [216, 135],
        [378, 235],
        [410, 133],
        [237, 310],
        [365, 82],
        [147, 156],
      ].map(([x, y], i) => (
        <g key={i}>
          <circle
            cx={x}
            cy={y}
            r={i === 3 ? 17 : 10}
            fill={i === 3 ? "#ffb662" : "#a5c4ff"}
            fillOpacity=".2"
          />
          <circle cx={x} cy={y} r={i === 3 ? 6 : 4.5} fill={i === 3 ? "#ffba70" : "#abcaff"} />
        </g>
      ))}
      <circle cx="280" cy="193" r="33" fill="#4266f5" stroke="#7ea2ff" />
      <ShieldCheck x="262" y="175" width="36" height="36" stroke="white" strokeWidth="1.7" />
      <g stroke="#6582bf" opacity=".7">
        <path d="M160 256H101L84 273H27" />
        <path d="M410 133H465L482 116H539" />
      </g>
      <g fill="#b6ceff" fontSize="11" fontFamily="IBM Plex Mono">
        <text x="30" y="291">
          01 / IP
        </text>
        <text x="467" y="106">
          02 / OS
        </text>
      </g>
    </svg>
  )
}

function SignIn() {
  const { state, send, busy, error, clear, online } = useApp()
  const owner = state.service === "console",
    setup = state.setup
  const [signup, change] = useState(setup)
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
  const topic = owner
    ? "Контроль доступа"
    : state.service === "shop"
      ? "Магазин техники"
      : "Рабочее пространство"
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
          <div className="eyebrow">{topic}</div>
          <h1>
            {owner ? (
              <>
                Безопасность
                <br />
                каждого входа
              </>
            ) : state.service === "shop" ? (
              "Ваше рабочее место"
            ) : (
              "Всё для команды"
            )}
          </h1>
          <p>
            {owner
              ? "Следите за изменениями в поведении, проверяйте тревоги и управляйте доступом к двум сайтам."
              : state.service === "shop"
                ? "Соберите комплект техники, оформите учебный заказ и следите за его статусом."
                : "Читайте внутренние документы, создавайте заметки и управляйте своими сеансами."}
          </p>
        </div>
        <Constellation />
        <footer>
          <span>{owner ? "КОНТУР ВХОДА" : "УЧЕБНЫЙ САЙТ"}</span>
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
                ? "Это первый запуск. Задайте логин и пароль для управления защитой."
                : registering
                  ? "Используйте вымышленный логин и отдельный учебный пароль."
                  : "Введите данные " + (owner ? "оператора" : "учебного аккаунта") + "."}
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
          {!owner && (
            <button type="button" className="link center" onClick={toggle}>
              {signup ? "Уже есть аккаунт? Войти" : "Создать учебный аккаунт"}
            </button>
          )}
          <Scenario />
        </form>
        <div className="authFoot">
          <ShieldCheck size={17} />
          {state.remote ? "Защищённое подключение" : "Данные остаются на этом устройстве"}
        </div>
      </section>
    </div>
  )
}
function Site() {
  const { state } = useApp()
  return (
    <div className="siteContent">
      <div className="between">
        <Brand />
        <Mode />
        <Logout />
      </div>
      <div className="panel stack">
        <h1>{state.user!.username}</h1>
        <p>Учебный сеанс открыт</p>
        <Scenario />
      </div>
    </div>
  )
}
function App() {
  const { state } = useApp()
  useEffect(() => {
    document.title = names[state.service]
  }, [state.service])
  return (
    <div className={state.service}>
      {!state.user ? (
        <SignIn />
      ) : state.service === "console" ? (
        <Dashboard key={state.user.sid} />
      ) : (
        <Site />
      )}
    </div>
  )
}
createRoot(document.getElementById("root")!).render(
  <SessionProvider>
    <App />
  </SessionProvider>,
)
