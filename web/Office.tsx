import { useState } from "react"
import {
  ArrowDownToLine,
  BookOpen,
  Calendar,
  ChevronRight,
  ClipboardList,
  FileText,
  FileUp,
  Folder,
  FolderLock,
  Layers3,
  LayoutGrid,
  List,
  LockKeyhole,
  NotebookPen,
  PenLine,
  Plus,
  Search,
  Trash2,
} from "lucide-react"
import { Modal, useApp, Warning } from "./client"
import { Empty, Pill } from "./Dashboard"
import { stamp } from "./types"

type Doc = {
  ref: string
  title: string
  version: number
  shared: boolean
  personal: boolean
  body: string
  folder: string
  locked: boolean
  updated: string | null
}
export type Bureau = { documents: Omit<Doc, "body">[] }
const icons: Record<string, typeof FileText> = {
  brief: Layers3,
  calendar: Calendar,
  start: BookOpen,
  access: FolderLock,
  budget: ClipboardList,
}
const blank: Doc = {
  ref: "",
  title: "",
  version: 0,
  body: "",
  shared: false,
  personal: true,
  folder: "Личные",
  locked: false,
  updated: null,
}

export function Office({ data }: { data: Bureau }) {
  const { state, busy, online, send, error, clear } = useApp()
  const [folder, choose] = useState("Все")
  const [needle, search] = useState("")
  const [list, layout] = useState(false)
  const [doc, open] = useState<Doc>(),
    [draft, edit] = useState<Doc>()
  const [deleting, confirm] = useState(false),
    [issue, warn] = useState("")
  const editor = state.user!.role === "editor"
  const disabled = busy || !online
  const docs = data.documents.filter(
    (d) =>
      (folder === "Все" || folder === d.folder) &&
      d.title.toLowerCase().includes(needle.trim().toLowerCase()),
  )
  function close() {
    open(undefined)
    edit(undefined)
    confirm(false)
    warn("")
    clear()
  }
  function download(item: Doc) {
    const link = document.createElement("a")
    link.href = URL.createObjectURL(
      new Blob([item.title + "\n\n" + item.body], { type: "text/plain;charset=utf-8" }),
    )
    link.download = "bureau-" + item.ref + ".txt"
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  }
  async function load(file?: File) {
    if (!file || !draft) return
    if (!file.name.toLowerCase().endsWith(".txt") || file.size > 32000) {
      warn("Выберите .txt не больше 32 КБ")
      return
    }
    try {
      const body = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer())
      if (body.length > 8000 || body.includes("\0")) {
        warn("Нужен обычный текст до 8 000 символов")
        return
      }
      edit({ ...draft, title: draft.title || file.name.slice(0, -4).slice(0, 96), body })
      warn("")
    } catch {
      warn("Сохраните файл в кодировке UTF-8.")
    }
  }
  return (
    <div className="officeLayout">
      <aside className="folders">
        <div className="eyebrow">Папки</div>
        {["Все", ...new Set(data.documents.map((d) => d.folder))].map((k) => (
          <button key={k} className={folder === k ? "on" : ""} onClick={() => choose(k)}>
            {k === "Все" ? <LayoutGrid /> : <Folder />}
            {k}
            <span>{data.documents.filter((d) => k === "Все" || k === d.folder).length}</span>
          </button>
        ))}
        <div className="roleNote">
          <LockKeyhole />
          <b>{editor ? "Редактор" : "Читатель"}</b>
          <p>
            {editor
              ? "Вы можете публиковать свои заметки для команды."
              : "Создавайте личные заметки. Общие документы доступны для чтения."}
          </p>
        </div>
      </aside>
      <div className="stack docSpace">
        <div className="between">
          <div>
            <div className="eyebrow">Команда · Город и свет</div>
            <h1>{folder === "Все" ? "Документы" : folder}</h1>
          </div>
          <button className="primary" onClick={() => edit(blank)}>
            <Plus />
            Новая заметка
          </button>
        </div>
        <div className="row">
          <div className="inputIcon search">
            <Search />
            <input
              placeholder="Поиск по названию"
              value={needle}
              onChange={(e) => search(e.target.value)}
            />
          </div>
          <button className="secondary" aria-label="Сменить вид" onClick={() => layout(!list)}>
            {list ? <LayoutGrid /> : <List />}
          </button>
        </div>
        <div className={"docGrid " + (list ? "listed" : "")}>
          {docs.map((d, i) => {
            const Icon = icons[d.ref] || NotebookPen
            return (
              <button
                key={d.ref}
                className="docItem"
                title={d.locked ? "Нужна роль редактора" : d.title}
                disabled={disabled || d.locked}
                onClick={() =>
                  send("resource", { kind: "open", ref: d.ref }, (r) =>
                    open({ ...d, ...(r.document as Doc) }),
                  )
                }
              >
                <div className={"docArt pattern" + (i % 4)}>
                  <Icon />
                  <span>{String(i + 1).padStart(2, "0")}</span>
                </div>
                <div className="docSummary">
                  <strong>{d.title}</strong>
                  <p>
                    {d.folder} · {d.updated ? stamp(d.updated) : "Инструкция"}
                  </p>
                </div>
                <div className="between">
                  {d.locked ? (
                    <Pill color="amber">Для редактора</Pill>
                  ) : (
                    <span>{d.personal ? "Моя заметка" : "Открыть"}</span>
                  )}
                  {d.locked ? <LockKeyhole /> : <ChevronRight />}
                </div>
              </button>
            )
          })}
        </div>
        {!docs.length && <Empty title="Здесь пока нет документов" />}
        <p className="small">
          Учебные материалы. Не загружайте личные или рабочие данные. Открытие документа фиксируется в
          истории доступа.
        </p>
      </div>
      {doc && !draft && (
        <Modal wide title={doc.title} close={close}>
          <div className="stack">
            <div className="between">
              <Pill color="green">
                {doc.folder} · версия {doc.version}
              </Pill>
              <button className="link" onClick={() => download(doc)}>
                <ArrowDownToLine />
                Скачать .txt
              </button>
            </div>
            <article className="paper">{doc.body}</article>
            {doc.personal && (
              <div className="between">
                <button className="secondary" onClick={() => edit(doc)}>
                  <PenLine />
                  Редактировать
                </button>
                {!deleting ? (
                  <button className="link trash" onClick={() => confirm(true)}>
                    <Trash2 />
                    Удалить
                  </button>
                ) : (
                  <button
                    className="dangerBtn"
                    disabled={disabled}
                    onClick={() =>
                      send("resource", { kind: "remove", ref: doc.ref, version: doc.version }, close)
                    }
                  >
                    Удалить безвозвратно
                  </button>
                )}
              </div>
            )}
            <Warning text={error} />
          </div>
        </Modal>
      )}
      {draft && (
        <Modal wide title={draft.ref ? "Изменить заметку" : "Новая заметка"} close={close}>
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault()
              send(
                "resource",
                {
                  kind: "save",
                  ref: draft.ref,
                  title: draft.title,
                  body: draft.body,
                  shared: draft.shared,
                  version: draft.version,
                },
                () => {
                  close()
                  choose("Все")
                  search("")
                },
              )
            }}
          >
            <label>
              Название
              <input
                required
                maxLength={96}
                value={draft.title}
                onChange={(e) => edit({ ...draft, title: e.target.value })}
              />
            </label>
            <label>
              Содержание
              <textarea
                required
                rows={8}
                maxLength={8000}
                value={draft.body}
                onChange={(e) => edit({ ...draft, body: e.target.value })}
              />
            </label>
            <div className="between">
              <label className="link row fileInput">
                <FileUp />
                Загрузить .txt
                <input type="file" accept=".txt" onChange={(e) => load(e.target.files?.[0])} />
              </label>
              <small>{draft.body.length} / 8 000</small>
            </div>
            {editor && (
              <label className="row">
                <input
                  type="checkbox"
                  checked={draft.shared}
                  onChange={(e) => edit({ ...draft, shared: e.target.checked })}
                />
                Открыть для команды
              </label>
            )}
            <p className="small">
              Используйте вымышленные сведения. Файл отправляется как обычный текст после нажатия
              «Сохранить».
            </p>
            <Warning text={issue || error} />
            <button className="primary" disabled={disabled}>
              Сохранить
            </button>
          </form>
        </Modal>
      )}
    </div>
  )
}
