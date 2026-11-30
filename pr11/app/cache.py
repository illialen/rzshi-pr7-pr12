"""Кеш відповідей: однакове питання — одна оплата.

Повтори беруться звідусіль: «Повторити» без правок, пʼять натискань
поспіль, двоє операторів над одним зверненням. Кеш повертає готовий
результат, не звертаючись до провайдера, — і це видно операторові,
журналу й бюджету.

Модуль знає `Request` і `Result` з контракту провайдера і більше
нічого: ані хто питає, ані навіщо. Шлюз (`app/gateway.py`) перед
першою спробою питає `get(make_key(...))`, після вдалої генерації
кладе `put`; прапорець `fresh` у `Request.metadata` каже кеш оминути.

Функції нижче — заготовки. Рішення з розділу 2 практичної роботи:

* що входить у ключ: усе, що впливає на відповідь (провайдер, модель,
  версія prompt, повідомлення, температура, `max_tokens`), і нічого з
  того, що не впливає (клієнт, номер чернетки, час). Канонічне подання
  — `json.dumps(..., sort_keys=True)` → `hashlib.sha256`;
* термін життя: факти звернення змінюються; що таке «застаріло» для
  чернетки — година, день? Коли видаляти прострочене — при читанні чи
  окремо;
* сховище: словник у памʼяті (зникає з перезапуском) чи файл JSON у
  `state/` (переживає, але потребує обмеження розміру й атомарного
  запису). Що робити, коли записів більше за `MAX_ENTRIES`;
* що кешувати: результат запасного варіанту? підставного провайдера?
  відповідь, у якій `finish_reason` не `stop`;
* `fresh` оминає читання — а запис? Нова чернетка після «Повторити»
  має замінити стару в кеші чи ні;
* пʼять однакових запитів одночасно промахнуться всі — чи має другий
  чекати на перший (обʼєднання запитів у польоті) і скільки;
* лічильники для `stats`: влучання, промахи, обходи, записів зараз;
  чи скидати їх із перезапуском.
"""

import os

from dotenv import load_dotenv

from .providers.base import Request, Result

load_dotenv()

ENABLED = os.getenv("CACHE_ENABLED", "1") == "1"
TTL_SECONDS = float(os.getenv("CACHE_TTL_SECONDS", "3600"))
MAX_ENTRIES = int(os.getenv("CACHE_MAX_ENTRIES", "500"))
# Порожнє значення — кеш лише в памʼяті процесу.
CACHE_FILE = os.getenv("CACHE_FILE", "state/cache.json")


def settings() -> dict:
    """Чинні налаштування — для сторінки й журналу."""
    return {
        "enabled": ENABLED,
        "ttl_seconds": TTL_SECONDS,
        "max_entries": MAX_ENTRIES,
        "file": CACHE_FILE or None,
    }


import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from time import time
from . import gateway


def db():
    path=Path(CACHE_FILE).with_suffix(".sqlite3")
    path.parent.mkdir(parents=True,exist_ok=True)
    conn=sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, expires REAL, body TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS counters (category TEXT PRIMARY KEY, count INTEGER NOT NULL)")
    return conn


def make_key(request,prompt_version):
    body={"messages":request.messages,"max_tokens":request.max_tokens,"temperature":request.temperature,
          "model":request.model or gateway.MODEL,"prompt":prompt_version,"provider":gateway.PROVIDER,
          "base_url":os.getenv("LLM_BASE_URL"),"fallback":gateway.FALLBACK,"example":request.metadata.get("mock_reply"),
          "client":request.metadata.get("client")}
    return hashlib.sha256(json.dumps(body,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def get(key, *, fresh=False):
    with closing(db()) as conn, conn:
        row = None
        if not ENABLED or fresh:
            category = "bypassed"
        else:
            row = conn.execute("SELECT body FROM items WHERE id=? AND expires>?", (key, time())).fetchone()
            category = "hits" if row else "misses"
        conn.execute("INSERT INTO counters VALUES (?,1) ON CONFLICT(category) DO UPDATE SET count=count+1",
                     (category,))
    return Result(**json.loads(row[0])) if row else None


def put(key,result):
    if not ENABLED: return
    with closing(db()) as conn,conn:
        conn.execute("DELETE FROM items WHERE expires<=?",(time(),))
        conn.execute("INSERT OR REPLACE INTO items VALUES(?,?,?)",(key,time()+TTL_SECONDS,json.dumps(asdict(result))))
        conn.execute("DELETE FROM items WHERE id IN (SELECT id FROM items ORDER BY expires DESC LIMIT -1 OFFSET ?)",(MAX_ENTRIES,))


def stats():
    with closing(db()) as conn,conn:
        count=conn.execute("SELECT COUNT(*) FROM items WHERE expires>?",(time(),)).fetchone()[0]
        counters = dict(conn.execute("SELECT category,count FROM counters"))
    return {**settings(), "entries": count, "hits": 0, "misses": 0, "bypassed": 0, **counters}
