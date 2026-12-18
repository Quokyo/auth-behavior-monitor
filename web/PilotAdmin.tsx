import { useState } from "react"
import { ClipboardCopy, Plus, Ticket } from "lucide-react"
import { Modal, useApp, useRead, Warning } from "./client"
import { names, stamp, type Site } from "./types"
import type { PilotConfig } from "./Participation"

const states = {
  unused: "Ожидает участника",
  started: "Подключён один сайт",
  used: "Оба сайта подключены",
  expired: "Срок кода истёк",
}

type Invitation = {
  id: string
  created: string
  expires: string
  status: keyof typeof states
  sites: Site[]
}
type Data = PilotConfig & {
  canInvite: boolean
  reason: string
  invitations: Invitation[]
  pending: number
}
type Issued = { id: string; code: string; expires: string }

function Issue({ item, done }: { item: Issued; done: () => void }) {
  const [copy, set] = useState<"ok" | "manual">()
  async function copyCode() {
    try {
      await navigator.clipboard.writeText(item.code)
      set("ok")
    } catch {
      set("manual")
    }
  }
  return (
    <Modal title="Новое приглашение" close={done}>
      <div className="stack">
        <p>
          Передайте код одному участнику по личному каналу. Он действует до {stamp(item.expires)} и
          вводится по одному разу на каждом сайте.
        </p>
        <label>
          Одноразовый код
          <input
            readOnly
            className="pilotSecret"
            value={item.code}
            onFocus={(e) => e.target.select()}
            autoComplete="off"
            spellCheck={false}
          />
        </label>
        <button className="secondary" onClick={copyCode}>
          <ClipboardCopy />
          Скопировать код
        </button>
        {copy && (
          <p role="status">
            {copy === "ok"
              ? "Код скопирован. После передачи очистите буфер обмена."
              : "Выделите код и скопируйте вручную."}
          </p>
        )}
        <p>
          После закрытия повторно посмотреть код нельзя. В журнале останется номер приглашения{" "}
          <code>{item.id.slice(0, 8)}</code>. Не показывайте код на общем экране.
        </p>
        <button className="primary" onClick={done}>
          Закрыть и скрыть код
        </button>
      </div>
    </Modal>
  )
}

export default function PilotAdmin() {
  const { state, busy, online, send, clear, error } = useApp()
  const { data, error: loadError } = useRead<Data>("pilot", 10000)
  const [issued, show] = useState<Issued>()
  const [revoking, ask] = useState<Invitation>()
  const locked = busy || !online || !!loadError
  return (
    <section className="pilotAdmin panel">
      <div className="between">
        <h2>Приглашения</h2>
        <button
          className="primary"
          disabled={locked || !data?.canInvite}
          onClick={() => {
            send("pilot", { kind: "invite" }, (reply) => {
              if (
                typeof reply.code === "string" &&
                typeof reply.expires === "string" &&
                typeof reply.id === "string"
              )
                show({ code: reply.code, expires: reply.expires, id: reply.id })
            })
          }}
        >
          <Plus />
          Создать приглашение
        </button>
      </div>
      <Warning text={loadError} />
      {data && (
        <>
          <div className="pilotDescription">
            <p>
              {!state.remote && <strong>Локальная репетиция. </strong>}
              {data.open ? (
                <>
                  Участие до {stamp(new Date(data.end * 1000).toISOString())} · {data.contact}.
                </>
              ) : (
                "Приём участников закрыт. Вход по приглашению выключен."
              )}
            </p>
            <p>
              Один код на человека для «Модуля» и «Бюро». Срок кода до 48 часов, распределение между A и
              B случайное. Отметки участников не меняют доступ.
            </p>
            {data.reason && data.open && <p className="pilotReason">{data.reason}</p>}
            {data.open && (
              <p>
                Для набора закреплена версия модели. Отключение наблюдения вне исследования не меняет
                модель участников.
              </p>
            )}
            {!!data.pending && <p role="status">Ожидают подтверждения удаления · {data.pending}</p>}
          </div>
          {data.invitations.length ? (
            <div className="invitationList">
              <div className="inviteRow headings" aria-hidden="true">
                <span>Номер</span>
                <span>Создано</span>
                <span>Код до</span>
                <span>Состояние</span>
                <span />
              </div>
              {data.invitations.map((i) => (
                <div className="inviteRow" key={i.id}>
                  <code>{i.id.slice(0, 8)}</code>
                  <span>
                    <small>Создано </small>
                    {stamp(i.created)}
                  </span>
                  <span>
                    <small>Код до </small>
                    {stamp(i.expires)}
                  </span>
                  <span>
                    {states[i.status]}
                    {i.sites.length === 1 ? " · " + names[i.sites[0]] : ""}
                  </span>
                  <button
                    className="link"
                    disabled={locked}
                    onClick={() => {
                      clear()
                      ask(i)
                    }}
                  >
                    Отозвать
                  </button>
                </div>
              ))}
              {data.invitations.length === 200 && <p>Показаны 200 последних приглашений.</p>}
            </div>
          ) : (
            <div className="noInvites">
              <Ticket size={18} />
              Приглашений пока нет
            </div>
          )}
        </>
      )}
      {issued && <Issue item={issued} done={() => show(undefined)} />}
      {revoking && (
        <Modal title="Отозвать приглашение?" close={() => ask(undefined)}>
          <div className="stack">
            <p>
              Код приглашения <code>{revoking.id.slice(0, 8)}</code> перестанет действовать. Связанные
              учебные аккаунты, документы, заказы и события будут удалены с обоих сайтов и сервера
              анализа. Отменить удаление нельзя.
            </p>
            <Warning text={error} />
            <div className="between">
              <button className="secondary" onClick={() => ask(undefined)}>
                Отмена
              </button>
              <button
                className="dangerBtn"
                disabled={locked}
                onClick={() =>
                  send("pilot", { kind: "revoke", invitation: revoking.id }, () => ask(undefined))
                }
              >
                Отозвать и удалить
              </button>
            </div>
          </div>
        </Modal>
      )}
    </section>
  )
}
