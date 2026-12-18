import { useState } from "react"
import {
  ArrowRight,
  Box,
  Check,
  ChevronLeft,
  MapPin,
  Minus,
  Plus,
  Search,
  ShoppingBag,
  X,
} from "lucide-react"
import { Modal, useApp } from "./client"
import { ProductArt } from "./Products"
import { Empty, Pill } from "./Dashboard"
import { stamp } from "./types"

type Product = {
  sku: string
  name: string
  type: string
  color: string
  description: string
  price: number
}
type Purchase = {
  number: string
  total: number
  items: { sku: string; name: string; price: number; qty: number }[]
  at: string
  location: string
  cancelled: boolean
}
export type Store = {
  catalog: Product[]
  cart: Record<string, number>
  places: Record<string, string>
  location: string
}
const rub = (price: number) => price.toLocaleString("ru-RU") + " ₽"

export function Shop({ data, screen, go }: { data: Store; screen: string; go: (s: string) => void }) {
  const { send, busy, online } = useApp()
  const [type, category] = useState("Все")
  const [needle, search] = useState("")
  const [order, sort] = useState("")
  const [place, location] = useState("")
  const [focus, show] = useState<Product>()
  const [result, confirm] = useState<Purchase>()
  const [history, list] = useState<Purchase[]>()
  const [cancel, ask] = useState<Purchase>()
  const { catalog, cart, places } = data,
    where = place || data.location
  const lines = catalog.filter((p) => cart[p.sku])
  const total = lines.reduce((n, p) => p.price * cart[p.sku] + n, 0)
  const disable = busy || !online
  const change = (sku: string, qty: number) => send("resource", { kind: "cart", sku, qty })
  const products = catalog
    .filter(
      (p) =>
        (type === "Все" || p.type === type) &&
        [p.name, p.color, p.type].join(" ").toLowerCase().includes(needle.trim().toLowerCase()),
    )
    .sort((a, b) => (order === "up" ? a.price - b.price : order === "down" ? b.price - a.price : 0))
  function quantity(p: Product) {
    const count = cart[p.sku] || 0
    return count ? (
      <div className="units">
        <button
          aria-label="Уменьшить количество"
          disabled={disable}
          onClick={() => change(p.sku, count - 1)}
        >
          <Minus />
        </button>
        {count}
        <button
          aria-label="Увеличить количество"
          disabled={disable || count >= 9}
          onClick={() => change(p.sku, count + 1)}
        >
          <Plus />
        </button>
      </div>
    ) : (
      <button
        className="addCart"
        aria-label={"В корзину · " + p.name}
        disabled={disable}
        onClick={() => change(p.sku, 1)}
      >
        <Plus />
      </button>
    )
  }
  const viewOrders = () => send("resource", { kind: "history" }, (r) => list(r.orders as Purchase[]))
  if (screen === "orders")
    return (
      <div className="stack">
        <div className="between">
          <div>
            <h1>Мои заказы</h1>
            <p>Здесь собраны последние 100 учебных заказов.</p>
          </div>
          <button className="primary" disabled={disable} onClick={viewOrders}>
            {history ? "Обновить заказы" : "Показать заказы"}
            <ArrowRight />
          </button>
        </div>
        {history ? (
          history.length ? (
            history.map((o) => (
              <div key={o.number} className="siteCard stack">
                <div className="between">
                  <h2>
                    № {o.number.slice(0, 8)} · {rub(o.total)}
                  </h2>
                  <Pill color={o.cancelled ? "slate" : "green"}>
                    {o.cancelled ? "Отменён" : "Принят"}
                  </Pill>
                </div>
                <p>
                  {stamp(o.at)} · {o.location}
                </p>
                <div>
                  {o.items.map((i) => (
                    <div className="between orderLine" key={i.sku}>
                      <span>
                        {i.name} × {i.qty}
                      </span>
                      <b>{rub(i.price * i.qty)}</b>
                    </div>
                  ))}
                </div>
                {!o.cancelled && (
                  <button className="link" onClick={() => ask(o)}>
                    Отменить заказ
                  </button>
                )}
              </div>
            ))
          ) : (
            <Empty title="Вы ещё ничего не заказывали" />
          )
        ) : (
          <div className="siteCard">
            <Empty title="Доступ по запросу">
              <p>Для получения истории заказов сайт проверит текущий сеанс.</p>
            </Empty>
          </div>
        )}
        {cancel && (
          <Modal title="Отменить заказ?" close={() => ask(undefined)}>
            <div className="stack">
              <p>
                Учебный заказ № {cancel.number.slice(0, 8)} на сумму {rub(cancel.total)}.
              </p>
              <button
                className="dangerBtn"
                disabled={disable}
                onClick={() =>
                  send("resource", { kind: "cancel", number: cancel.number }, () => {
                    list(
                      history?.map((o) => (o.number === cancel.number ? { ...o, cancelled: true } : o)),
                    )
                    ask(undefined)
                  })
                }
              >
                Подтвердить отмену
              </button>
            </div>
          </Modal>
        )}
      </div>
    )
  if (screen === "bag")
    return (
      <div className="stack">
        <button className="link" onClick={() => go("catalog")}>
          <ChevronLeft />К покупкам
        </button>
        <h1>Корзина</h1>
        {result && (
          <div className="siteCard stack">
            <div className="notice">
              <Check />
              Заказ № {result.number.slice(0, 8)} принят
            </div>
            <p>
              {result.location} · {rub(result.total)}. Деньги не списываются.
            </p>
            <button className="link" onClick={() => go("orders")}>
              К моим заказам
              <ArrowRight />
            </button>
          </div>
        )}
        {lines.length ? (
          <div className="basketGrid">
            <div className="siteCard stack">
              {lines.map((p) => (
                <div className="bagLine" key={p.sku}>
                  <ProductArt sku={p.sku} />
                  <div>
                    <b>{p.name}</b>
                    <p>{p.color}</p>
                  </div>
                  {quantity(p)}
                  <b>{rub(cart[p.sku] * p.price)}</b>
                  <button
                    className="icon"
                    aria-label={"Убрать " + p.name}
                    disabled={disable}
                    onClick={() => change(p.sku, 0)}
                  >
                    <X />
                  </button>
                </div>
              ))}
            </div>
            <div className="siteCard stack">
              <h2 className="row">
                <MapPin />
                Самовывоз
              </h2>
              <p>Все адреса вымышлены. Выберите удобный пункт выдачи.</p>
              <select aria-label="Пункт выдачи" value={where} onChange={(e) => location(e.target.value)}>
                {Object.entries(places).map(([v, n]) => (
                  <option key={v} value={v}>
                    {n}
                  </option>
                ))}
              </select>
              {where !== data.location && (
                <button
                  className="link"
                  disabled={disable}
                  onClick={() => send("resource", { kind: "address", location: where })}
                >
                  Сделать основным
                </button>
              )}
              <hr />
              <div className="between">
                <b>Итого</b>
                <h2>{rub(total)}</h2>
              </div>
              <button
                className="primary"
                disabled={disable}
                onClick={() =>
                  send("resource", { kind: "checkout", cart, total, location: where }, (r) =>
                    confirm(r.order as Purchase),
                  )
                }
              >
                Оформить учебный заказ
                <ArrowRight />
              </button>
              <small>Без оплаты и реальной доставки</small>
            </div>
          </div>
        ) : (
          !result && (
            <div className="siteCard">
              <Empty title="Ваша корзина пуста">
                <button className="link" onClick={() => go("catalog")}>
                  Перейти в каталог
                </button>
              </Empty>
            </div>
          )
        )}
      </div>
    )
  return (
    <div className="stack store">
      <section className="heroProduct">
        <div>
          <span className="eyebrow">
            <span />
            Аудио · Wave 02
          </span>
          <h1>В своём ритме</h1>
          <p>Мягкие амбушюры и до 42 часов музыки. Сосредоточьтесь на важном.</p>
          <button className="blackBtn" onClick={() => show(catalog[0])}>
            О наушниках
            <ArrowRight />
          </button>
        </div>
        <ProductArt sku="wave" />
      </section>
      <div className="between storeHead">
        <h2>
          Каталог <sup>{products.length}</sup>
        </h2>
        <div className="row">
          <div className="inputIcon search">
            <Search />
            <input placeholder="Найти товар" value={needle} onChange={(e) => search(e.target.value)} />
          </div>
          <select value={order} onChange={(e) => sort(e.target.value)} aria-label="Сортировка">
            <option value="">Сортировка</option>
            <option value="up">Дешевле</option>
            <option value="down">Дороже</option>
          </select>
        </div>
      </div>
      <div className="categories">
        {["Все", ...new Set(catalog.map((p) => p.type))].map((k) => (
          <button key={k} className={k === type ? "on" : ""} onClick={() => category(k)}>
            {k}
          </button>
        ))}
      </div>
      <div className="productGrid">
        {products.map((p) => (
          <article key={p.sku} className="product">
            <button className="artPanel" onClick={() => show(p)} aria-label={"Открыть " + p.name}>
              <ProductArt sku={p.sku} />
            </button>
            <div className="between">
              <div>
                <button onClick={() => show(p)}>{p.name}</button>
                <p>{p.color}</p>
              </div>
            </div>
            <div className="between">
              <b>{rub(p.price)}</b>
              {quantity(p)}
            </div>
          </article>
        ))}
      </div>
      {!products.length && (
        <Empty title="Товаров не найдено">
          <button
            className="link"
            onClick={() => {
              category("Все")
              search("")
            }}
          >
            Сбросить фильтры
          </button>
        </Empty>
      )}
      {focus && (
        <Modal title={focus.name} close={() => show(undefined)}>
          <div className="stack">
            <div className="artPanel">
              <ProductArt sku={focus.sku} />
            </div>
            <p>
              {focus.type} · {focus.color}
            </p>
            <div>{focus.description}</div>
            <div className="between">
              <h2>{rub(focus.price)}</h2>
              {quantity(focus)}
            </div>
            {cart[focus.sku] ? (
              <button
                className="primary"
                onClick={() => {
                  show(undefined)
                  go("bag")
                }}
              >
                <ShoppingBag />
                Перейти в корзину
              </button>
            ) : (
              <button className="secondary" disabled={disable} onClick={() => change(focus.sku, 1)}>
                <Box />
                Добавить в корзину
              </button>
            )}
          </div>
        </Modal>
      )}
    </div>
  )
}
