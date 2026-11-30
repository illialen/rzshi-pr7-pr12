"""Денний ліміт витрат: скільки застосунок може витратити за добу.

Обмеження частоти з ПР10 рахує запити за хвилину і не завадить
витратити місячний бюджет рівномірним потоком. Тут рахуються гроші за
день на весь застосунок. Ліній дві: мʼяка — попередження на частці
`WARN_AT` (оператор бачить, журнал отримує `WARNING`), жорстка —
відмова після вичерпання.

Модуль знає лише суму, ліміт і день. Шлюз (`app/gateway.py`) викликає
`check()` перед платним звертанням до провайдера і `record(cost)`
після нього; веб-рівень показує `status()` на сторінці.

Функції нижче — заготовки. Рішення з розділу 2 практичної роботи:

* де перевіряти: перед кожним платним викликом у шлюзі — обовʼязково
  (влучання в кеш безкоштовне й перевірки не потребує); чи ще й до
  запуску фонової роботи, щоб оператор дізнався одразу, а не подією
  через секунду;
* що з двома одночасними викликами на залишок бюджету: обидва пройдуть
  перевірку. Резервувати очікувану вартість наперед і уточнювати після
  — чи змиритися з невеликим перевищенням;
* стан на диску: лічильник у памʼяті обнулюється з перезапуском — і
  перезапуск «поповнює» бюджет. Файл у `state/` з датою і сумою,
  атомарний запис, як у ПР9;
* межа доби: за яким часом — локальним чи UTC; коли саме відновлюється
  ліміт і як це сказати операторові (`resets_at`);
* чернетка, яка вже генерується, коли бюджет вичерпався посеред неї:
  дати завершити чи перервати;
* вартість `None` (не визначено): рахувати як нуль, як оцінку, чи
  відмовляти, бо не знаємо, скільки витратили.
"""

import os

from dotenv import load_dotenv

load_dotenv()

DAILY_USD = float(os.getenv("BUDGET_DAILY_USD", "1.00"))
WARN_AT = float(os.getenv("BUDGET_WARN_AT", "0.8"))
BUDGET_FILE = os.getenv("BUDGET_FILE", "state/budget.json")


class BudgetExceeded(Exception):
    """Денний ліміт вичерпано. `spent`, `limit` — у доларах; `resets_at` —
    коли ліміт відновиться, у форматі ISO."""

    def __init__(self, spent: float, limit: float, resets_at: str) -> None:
        super().__init__(f"денний ліміт витрат {limit:.2f} $ вичерпано (витрачено {spent:.4f} $); "
                         f"відновиться {resets_at}")
        self.spent = spent
        self.limit = limit
        self.resets_at = resets_at


def settings() -> dict:
    """Чинні налаштування — для сторінки."""
    return {"daily_usd": DAILY_USD, "warn_at": WARN_AT, "file": BUDGET_FILE}


import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path


def db():
    path=Path(BUDGET_FILE).with_suffix(".sqlite3")
    path.parent.mkdir(parents=True,exist_ok=True)
    conn=sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS ledger (day TEXT PRIMARY KEY, spent REAL NOT NULL, held REAL NOT NULL)")
    return conn


def amounts(conn,day):
    return conn.execute("SELECT spent,held FROM ledger WHERE day=?",(day,)).fetchone() or (0,0)


def today():
    return datetime.now(timezone.utc).date()


def last_reset(day):
    return (day+timedelta(days=1)).isoformat()+"T00:00:00Z"


def mutate(action,cost,reservation=0,day=None):
    day=day or today().isoformat()
    with closing(db()) as conn,conn:
        conn.execute("BEGIN IMMEDIATE")
        spent,held=amounts(conn,day)
        if action in ("check","hold") and (spent+held+cost>DAILY_USD or (not cost and spent+held>=DAILY_USD)):
            raise BudgetExceeded(spent,DAILY_USD,last_reset(datetime.fromisoformat(day).date()))
        if action=="hold":
            held+=cost
        elif action=="record":
            spent+=cost
            held=max(0,held-reservation)
        conn.execute("INSERT OR REPLACE INTO ledger VALUES(?,?,?)",(day,spent,held))
    return day


def check(expected_cost=None):
    mutate("check",expected_cost or 0)


def reserve(cost):
    return mutate("hold",cost) if cost else None


def record(cost,reservation=0,day=None):
    mutate("record",cost or 0,reservation,day)


def status():
    date=today()
    with closing(db()) as conn:
        spent,held=amounts(conn,date.isoformat())
    free=max(0,DAILY_USD-spent-held)
    return {"day":date.isoformat(),"spent":spent,"reserved":held,"limit":DAILY_USD,"remaining":free,
            "warning":spent>=DAILY_USD*WARN_AT,"exceeded":free==0,"resets_at":last_reset(date)}
