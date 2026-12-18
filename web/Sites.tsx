import { useState } from "react"
import { Shield, ShoppingBag, UserRound } from "lucide-react"
import { useApp, useRead, Warning } from "./client"
import { Account, type AccountData } from "./Account"
import { Brand, Logout, Mode, Scenario } from "./main"
import { Shop, type Store } from "./Shop"
import { Office, type Bureau } from "./Office"

export default function Sites() {
  const { state } = useApp()
  const shop = state.service === "shop"
  const { data, error } = useRead<AccountData & Store & Bureau>("account")
  const [screen, navigate] = useState(shop ? "catalog" : "docs")
  const pages = shop
    ? [
        ["catalog", "Каталог"],
        ["orders", "Заказы"],
        ["bag", "Корзина"],
      ]
    : [["docs", "Документы"]]
  function go(s: string) {
    navigate(s)
    window.scrollTo(0, 0)
  }
  const count = Object.values(data?.cart || {}).reduce((a, b) => a + b, 0)
  return (
    <div className="trainingApp">
      <div className="trainingBar">
        <div className="between frame">
          <Mode />
          <Scenario />
          <span className="row">
            <Shield size={14} />
            {state.policy ? "Правила v" + state.policy : "Правила недоступны"}
          </span>
        </div>
      </div>
      <header className="siteNav">
        <div className="frame row">
          <button onClick={() => go(pages[0][0])}>
            <Brand />
          </button>
          <nav>
            {pages.map(([key, title]) => (
              <button key={key} className={screen === key ? "current" : ""} onClick={() => go(key)}>
                {key === "bag" && <ShoppingBag />}
                {title}
                {key === "bag" && count > 0 && <b>{count}</b>}
              </button>
            ))}
          </nav>
          <div className="siteAccount row">
            <button
              className={"profileButton " + (screen === "account" ? "current" : "")}
              onClick={() => go("account")}
              aria-label="Мой аккаунт"
            >
              <UserRound />
              <span>{state.user!.username}</span>
            </button>
            <Logout />
          </div>
        </div>
      </header>
      <main className="frame siteBody stack">
        <Warning text={error} />
        {!data ? (
          <p>Загрузка…</p>
        ) : screen === "account" ? (
          <Account data={data} />
        ) : shop ? (
          <Shop key={screen} data={data} screen={screen} go={go} />
        ) : (
          <Office data={data} />
        )}
      </main>
      <footer className="between frame">
        <span>{shop ? "Модуль · Учебный магазин" : "Бюро · Учебный портал"}</span>
        <button onClick={() => go("account")}>
          <Shield />
          Безопасность аккаунта
        </button>
      </footer>
    </div>
  )
}
