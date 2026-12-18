import {
  createContext,
  useState,
  useContext,
  useEffect,
  useRef,
  useCallback,
  type ReactNode,
} from "react"
import { AlertTriangle, CheckCircle2, LoaderCircle, RefreshCw, ShieldCheck, X } from "lucide-react"
import type { State } from "./types"
import mark from "./mark.svg"

export type Body = Record<string, unknown>
export type Reply = Body & {
  error?: string
  message?: string
  challenge?: boolean
  second?: boolean
  fallback?: boolean
  decision?: string
  csrf?: string
  secret?: string
  qr?: string
}
type Done = (result: Reply) => void
type Pending = { path: string; data: Body; done?: Done; message: string }
type Context = {
  state: State
  busy: boolean
  endingSession: boolean
  error: string
  clear: () => void
  online: boolean
  updated: Date
  refresh: () => void
  revision: number
  send: (path: string, data?: Body, done?: Done) => Promise<Reply | undefined>
}
const Session = createContext<Context | null>(null)
export const useApp = () => useContext(Session)!
export function Mark({ small = false }: { small?: boolean }) {
  return <img className="mark" src={mark} width={small ? 30 : 38} height={small ? 30 : 38} alt="" />
}
async function request(path: string, token?: string, data?: Body, cancel?: AbortSignal) {
  const timeout = AbortSignal.timeout(path === "research" ? 180000 : 15000)
  const r = await fetch("/api/" + path, {
    cache: "no-store",
    credentials: "same-origin",
    redirect: "error",
    signal: cancel ? AbortSignal.any([cancel, timeout]) : timeout,
    ...(data
      ? {
          method: "POST",
          headers: { "X-CSRFToken": token!, "Content-Type": "application/json" },
          body: JSON.stringify(data),
        }
      : {}),
  })
  if (!r.headers.get("content-type")?.includes("application/json")) throw Error("Нет связи со службой")
  return { result: await r.json(), ok: r.ok, status: r.status }
}
export function useRead<T>(path: string, period = 5000) {
  const { revision, refresh, endingSession } = useApp()
  const [data, set] = useState<T>()
  const [error, warn] = useState("")
  useEffect(() => {
    if (endingSession) return
    const controller = new AbortController()
    let live = true,
      loading = false
    async function load() {
      if (loading) return
      loading = true
      try {
        const r = await request(path, undefined, undefined, controller.signal)
        if (live) {
          if (r.ok) {
            set(r.result)
            warn("")
          } else {
            warn(r.result.error || "Ошибка чтения")
            if (r.status === 401) refresh()
          }
        }
      } catch {
        if (live) warn("Показаны данные последнего обновления. Проверяем соединение…")
      } finally {
        loading = false
      }
    }
    load()
    const t = period ? window.setInterval(load, period) : undefined
    return () => {
      live = false
      controller.abort()
      clearInterval(t)
    }
  }, [path, revision, refresh, period, endingSession])
  return { data, error }
}
export function Modal({
  title,
  children,
  close,
  wide = false,
}: {
  title: string
  children: ReactNode
  close: () => void
  wide?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = ref.current!
    d.showModal()
    return () => d.close()
  }, [])
  return (
    <dialog
      ref={ref}
      className={wide ? "wide" : ""}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault()
        close()
      }}
      onClick={(e) => {
        if (e.target === ref.current) close()
      }}
    >
      <section className="dialogBody">
        <div className="between">
          <h2>{title}</h2>
          <button className="icon" onClick={close} aria-label="Закрыть">
            <X size={19} />
          </button>
        </div>
        {children}
      </section>
    </dialog>
  )
}
export function Warning({ text }: { text?: string }) {
  return text ? (
    <div className="warning" role="alert">
      <AlertTriangle size={17} />
      {text}
    </div>
  ) : null
}
export function SessionProvider({ children }: { children: ReactNode }) {
  const [state, set] = useState<State>()
  const [error, warn] = useState("")
  const [busy, work] = useState(false)
  const [endingSession, endSession] = useState(false)
  const [revision, bump] = useState(0)
  const [online, connect] = useState(true)
  const [updated, seen] = useState(new Date())
  const [pending, ask] = useState<Pending>()
  const [toast, say] = useState("")
  const run = useRef(0),
    locked = useRef(false)
  const refresh = useCallback(async () => {
    const turn = ++run.current
    try {
      const { ok, result } = await request("state")
      if (!ok || !result.service) throw Error()
      if (turn === run.current) {
        set(result)
        seen(new Date())
        connect(true)
      }
    } catch {
      if (turn === run.current) connect(false)
    }
  }, [])
  useEffect(() => {
    refresh()
    const interval = setInterval(refresh, 4500)
    window.addEventListener("focus", refresh)
    return () => {
      clearInterval(interval)
      window.removeEventListener("focus", refresh)
    }
  }, [refresh])
  useEffect(() => {
    if (!toast) return
    const t = window.setTimeout(() => say(""), 2600)
    return () => clearTimeout(t)
  }, [toast])
  if (!state)
    return (
      <main className="centerPage">
        <Mark />
        <h2>{online ? "Подключение…" : "Нет связи со службой"}</h2>
        {online ? (
          <LoaderCircle className="spin" />
        ) : (
          <button className="primary" onClick={refresh}>
            <RefreshCw />
            Повторить
          </button>
        )}
      </main>
    )
  async function send(path: string, input: Body = {}, done?: Done) {
    if (locked.current || !online) return
    const data = { id: crypto.randomUUID(), ...input }
    const leaving = path === "logout" || (path === "pilot" && input.kind === "withdraw")
    locked.current = true
    if (leaving) endSession(true)
    work(true)
    warn("")
    say("")
    let reply: Reply | undefined
    try {
      const { ok, result, status } = await request(path, state!.csrf, data)
      reply = result
      if (result.challenge) {
        ask({ path, data: { ...data, otp: undefined }, done, message: result.message })
        return
      }
      if (!ok) {
        warn(result.error || "Не удалось выполнить операцию")
        if (status === 403 || status === 401) ask(undefined)
      } else {
        ask(undefined)
        if (leaving) {
          run.current++
          set((current) => current && { ...current, user: null, csrf: result.csrf || current.csrf })
        }
        const suffix = result.fallback
          ? " · Резервный режим"
          : result.decision === "notice"
            ? " · Оператор уведомлён"
            : ""
        if (result.message) say(result.message + suffix)
      }
      await refresh()
      bump((n) => n + 1)
    } catch {
      warn("Ответ не получен. Перед повтором проверьте историю операции.")
      connect(false)
    } finally {
      locked.current = false
      if (leaving) endSession(false)
      work(false)
    }
    if (reply && !reply.error) done?.(reply)
    return reply
  }
  const cancel = () => {
    ask(undefined)
    warn("")
  }
  return (
    <Session.Provider
      value={{
        state,
        send,
        error,
        busy,
        endingSession,
        clear: () => warn(""),
        online,
        updated,
        refresh,
        revision,
      }}
    >
      {children}
      {!online && (
        <div className="offline" role="alert">
          Связь прервана. Последнее обновление в {updated.toLocaleTimeString("ru-RU")}. Команды
          приостановлены.
        </div>
      )}
      {busy && <div className="running" role="progressbar" aria-label="Отправка команды" />}
      {pending && (
        <Modal title="Подтверждение действия" close={cancel}>
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault()
              const otp = new FormData(e.currentTarget).get("otp")
              send(pending.path, { ...pending.data, otp }, pending.done)
              e.currentTarget.reset()
            }}
          >
            <ShieldCheck className="tint" size={32} />
            <p>{pending.message}. Код действует только для этой операции.</p>
            <label>
              Одноразовый код
              <input
                name="otp"
                autoFocus
                autoComplete="one-time-code"
                inputMode="numeric"
                pattern="[0-9]{6}"
                maxLength={6}
                required
                placeholder="000000"
              />
            </label>
            <Warning text={error} />
            <button className="primary" disabled={busy || !online}>
              Подтвердить
            </button>
          </form>
        </Modal>
      )}
      {(toast || (error && state.user && !pending)) && (
        <button
          role="status"
          className={"toast " + (error ? "danger" : "")}
          onClick={() => {
            say("")
            warn("")
          }}
        >
          {error ? <AlertTriangle /> : <CheckCircle2 />}
          {error || toast}
          <X size={16} />
        </button>
      )}
    </Session.Provider>
  )
}
