"""Заготовка з ПР10. Замініть цей файл своїм `pr10/app/jobs.py` і
допишіть те, що перелічено нижче.

Що додати в ПР11:

* ідентифікатор запиту: фонова робота виконується в іншому потоці, і
  контекстна змінна `telemetry.request_id_var` там порожня. Передайте
  ідентифікатор явно (у `Draft`, у `Request.metadata`, в `extra`
  кожного запису) або запустіть роботу в копії контексту
  (`contextvars.copy_context().run`). Усі записи чернетки мають містити
  `draft_id` і `request_id`;
* журнал: `draft.created` (звернення, клієнт, fresh) і `draft.done` /
  `draft.failed` / `draft.cancelled` (спроб, провайдер, кеш, вартість,
  тривалість). Текст чернетки — ні;
* прапорець `fresh` з `POST /api/drafts`: `start(sample, client,
  fresh=False)` → `Request.metadata` → шлюз оминає кеш. Сигнатуру
  заготовки нижче вже змінено — змініть і свою;
* у `Draft`, знімку й події `done` — `cached`, `cost`, `cost_estimated`:
  сторінка показує їх, якщо вони є;
* відмова через бюджет: шлюз підіймає `ProviderError(kind="budget")` —
  це подія `error` з `retryable=False` і часом відновлення в
  повідомленні. Чи перевіряти бюджет ще й до запуску роботи, щоб
  оператор дізнався одразу, — див. `main.py`.

Нижче — заготовка ПР10 без змін.

Фонові задачі: чернетка генерується не в HTTP-запиті, а окремо.

`POST /api/drafts` повертається одразу з номером чернетки, а робота
триває у фоні: сторінка дізнається про стан через потік подій
(`GET /api/drafts/{id}/events`) або знімок (`GET /api/drafts/{id}`) і
може скасувати її (`POST /api/drafts/{id}/cancel`). Так чернетка не
прив'язана до одного HTTP-зʼєднання: сторінку можна перезавантажити,
а потім відкрити ту саму чернетку й побачити все, що встигло статися.

Модуль не знає, як влаштований шлюз і що саме генерується; він знає
лише `Draft`, події і те, що робота виконується не в потоці запиту.

Що тут дано готовим — реєстр чернеток і події. `emit` додає подію до
журналу чернетки й будить тих, хто чекає; `subscribe` віддає події
від указаного номера і далі в міру надходження, доки чернетка не
дійде до кінцевого статусу. Веб-рівень перетворює це на
server-sent events; реалізація фонової роботи до цього не торкається.

Заготовки — `start` і `cancel`. Рішення з розділу 2 практичної роботи:

* у чому виконувати: потік на чернетку, пул потоків, asyncio-задача?
  Що обмежує кількість одночасних робіт — це чи шлюз;
* порядок дій у фоновій роботі: яку подію й який статус виставити
  спершу, що робити з фрагментами, що — з результатом і з помилкою.
  Жоден виняток не має лишити чернетку в стані `running`;
* скасування — спільне: фонова робота сама перевіряє прапорець між
  фрагментами й спробами. Хто його ставить, де він живе, що
  відбувається з текстом, який уже надіслано, і чи може скасована
  чернетка потім стати `done`, якщо потік завершився пізніше;
* `cancel` для чернетки, яка вже завершена чи не існує, — помилка якого
  роду і з яким HTTP-статусом;
* що буває зі старими чернетками: реєстр у памʼяті росте з кожною.
  Скільки тримати і коли прибирати.

Події, які розуміє сторінка (інші вона показує як є):

    status     {"status": "running", "attempt": 1, "provider": "openai",
                "fallback": false, "detail": "…"}
    delta      {"text": "…"}                      приріст тексту
    done       {"text": "…", "provider": "…", "model": "…",
                "usage": {...}, "elapsed": {...}, "attempts": 2,
                "fallback": false, "warnings": ["…"]}
    error      {"kind": "timeout", "message": "…", "retryable": true}
    cancelled  {}

Поля — відправна точка; змінюючи їх, змініть і сторінку.
"""

import datetime
import threading
import uuid
from dataclasses import dataclass, field
from typing import Iterator

# Статуси, після яких подій більше не буде.
TERMINAL = {"done", "failed", "cancelled"}


@dataclass
class Draft:
    """Стан однієї чернетки — те, що зберігається в реєстрі і йде на
    сторінку як знімок.

    `status` — `queued`, `running`, `done`, `failed`, `cancelled`.
    `text` — накопичений текст. `attempts`, `provider`, `model`,
    `fallback` — звідки взявся результат. `error` — остаточна помилка,
    якщо є: `kind`, `message`, `retryable`. `elapsed` — секунди, наприклад
    `{"first_token": 0.8, "total": 4.1}`. `warnings` — зауваження до
    чернетки з `drafting.check`. `events` — журнал подій для потоку;
    у знімок на сторінку не входить.
    """

    draft_id: str
    request_id: str
    client: str
    status: str = "queued"
    text: str = ""
    attempts: int = 0
    provider: str | None = None
    model: str | None = None
    fallback: bool = False
    error: dict | None = None
    usage: dict | None = None
    elapsed: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    cost_usd: float = 0.0
    cost_estimated: bool = False
    cached: bool = False
    events: list[dict] = field(default_factory=list)


_drafts: dict[str, Draft] = {}
_order: list[str] = []
_lock = threading.RLock()
_changed = threading.Condition(_lock)


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def new_draft(request_id: str, client: str) -> Draft:
    """Створити чернетку зі статусом `queued` і зареєструвати її.
    Роботу не запускає — це справа `start`."""
    draft = Draft(draft_id=uuid.uuid4().hex[:8], request_id=request_id, client=client,
                  created_at=_now(), updated_at=_now())
    with _lock:
        _drafts[draft.draft_id] = draft
        _order.insert(0, draft.draft_id)
    return draft


def get(draft_id: str) -> Draft | None:
    with _lock:
        return _drafts.get(draft_id)


def list_drafts(limit: int = 50) -> list[Draft]:
    """Чернетки, нові першими."""
    with _lock:
        return [_drafts[i] for i in _order[:limit]]


def emit(draft: Draft, event: str, data: dict | None = None) -> None:
    """Додати подію до журналу чернетки й розбудити підписників.

    Статус і текст чернетки ця функція не змінює — це робить фонова
    робота разом із подією, під тим самим замком, якщо їй потрібна
    узгодженість між знімком і потоком.
    """
    with _changed:
        draft.events.append({"id": len(draft.events) + 1, "event": event, "data": data or {}})
        draft.updated_at = _now()
        _changed.notify_all()


def subscribe(draft_id: str, since: int = 0, heartbeat: float = 15.0) -> Iterator[dict | None]:
    """Віддавати події чернетки, починаючи з номера `since + 1`.

    Спершу — ті, що вже є, потім — нові в міру надходження. Завершується,
    коли чернетка в кінцевому статусі й усі події віддано, або коли
    чернетки немає. Якщо подій немає довше за `heartbeat` секунд, віддає
    `None`: веб-рівень надсилає порожній коментар, щоб зʼєднання не
    закрив проксі і щоб помітити, що клієнт відключився.
    """
    while True:
        with _changed:
            draft = _drafts.get(draft_id)
            if draft is None:
                return
            pending = draft.events[since:]
            if not pending:
                if draft.status in TERMINAL:
                    return
                _changed.wait(timeout=heartbeat)
                pending = draft.events[since:]
        if not pending:
            yield None
            continue
        for event in pending:
            yield event
        since += len(pending)


from dataclasses import asdict
from time import perf_counter
from . import gateway, drafting, budget, cache, costs, telemetry
import logging
from .providers.base import ProviderError


def start(sample,client,fresh=False):
    if sample is None:
        raise LookupError("Невідоме звернення.")
    draft=new_draft(telemetry.request_id_var.get() or telemetry.new_request_id(),client)
    emit(draft,"status",{"status":"queued"})

    def cancelled():
        return draft.status=="cancelled"

    def status(data):
        with _changed:
            if cancelled(): return
            draft.status="running"
            draft.attempts=data["attempt"]
            draft.provider=data["provider"]
            draft.fallback=data["fallback"]
            if data["reset"]: draft.text=""
            emit(draft,"status",data)

    def delta(text):
        with _changed:
            if cancelled(): return
            draft.text+=text
            emit(draft,"delta",{"text":text})

    def work():
        started=perf_counter()
        try:
            request=drafting.build_request(sample)
            request.metadata["client"]=client
            key=cache.make_key(request,drafting.PROMPT_VERSION)
            result = cache.get(key, fresh=fresh)
            draft.cached=result is not None
            log=logging.getLogger(__name__)
            base={"request_id":draft.request_id,"draft_id":draft.draft_id,"client":client,"prompt_version":drafting.PROMPT_VERSION}
            log.info("cache",extra={**base,"event":"cache","cache_hit":draft.cached,"fresh":fresh,"cache_key":key,"avoided_cost_usd":result.cost if result else 0})
            if result is None:
                reservations={}
                def before(attempt,provider):
                    upper={"prompt_tokens":sum(len(m["content"].encode("utf-8"))+12 for m in request.messages),
                           "completion_tokens":request.max_tokens}
                    amount,_=costs.estimate(upper,provider=provider)
                    try:
                        reservations[attempt]=(amount,budget.reserve(amount))
                    except budget.BudgetExceeded as exc:
                        raise ProviderError("budget",str(exc)) from exc
                def after(attempt,provider,fallback,outcome,error,elapsed):
                    reserved,day=reservations.pop(attempt)
                    usage=outcome.usage if outcome else None
                    amount,estimated=costs.estimate(usage,provider=provider,text=outcome.text if outcome else None)
                    if estimated:
                        conservative={"prompt_tokens":sum(len(m["content"].encode("utf-8")) for m in request.messages),
                                      "completion_tokens":(len(outcome.text.encode("utf-8")) if outcome else request.max_tokens)}
                        amount,_=costs.estimate(conservative,provider=provider)
                    budget.record(amount,reserved,day)
                    if outcome:
                        outcome.cost = amount
                        outcome.cost_estimated = estimated
                    draft.cost_usd+=amount or 0
                    draft.cost_estimated|=estimated
                    log.info("provider_attempt",extra={**base,"event":"provider_attempt","attempt":attempt,"provider":provider,
                        "fallback":fallback,"model":outcome.model if outcome else None,"total_s":elapsed,
                        "first_token_s":getattr(outcome,"first_chunk",None),"status":"error" if error else "ok",
                        "error_kind":error.kind if error else None,"usage":usage,"cost_usd":amount,"estimated":estimated})
                result=gateway.generate(request,delta,status,cancelled,on_attempt=after,before_attempt=before)
                if not draft.fallback and result.finish_reason == "stop" and not drafting.check(result.text,sample):
                    cache.put(key,result)
            else:
                delta(result.text)
            with _changed:
                if cancelled(): return
                draft.text=result.text
                draft.provider=result.provider
                draft.model=result.model
                draft.usage=result.usage
                draft.warnings=drafting.check(result.text,sample)
                draft.elapsed={"total":perf_counter()-started,"first":getattr(result,"first_chunk",None)}
                draft.status="done"
                data=asdict(draft)
                data.pop("events",None)
                data["cost"] = draft.cost_usd
                log.info("draft_terminal", extra={**base, "event": "draft_terminal",
                         "status": draft.status, "cost_usd": draft.cost_usd, "cached": draft.cached})
                emit(draft,"done",data)
        except ProviderError as exc:
            with _changed:
                if cancelled(): return
                draft.status="failed"
                logging.getLogger(__name__).info("draft_terminal", extra={"event": "draft_terminal",
                    "request_id": draft.request_id, "draft_id": draft.draft_id, "status": draft.status,
                    "cost_usd": draft.cost_usd})
                draft.error={"kind":exc.kind,"message":str(exc),"retryable":exc.retryable,
                             "request_id":draft.request_id}
                if exc.kind == "budget":
                    draft.error["resets_at"] = budget.status()["resets_at"]
                emit(draft,"error",{"error":draft.error})
        except Exception:
            with _changed:
                if cancelled(): return
                draft.status="failed"
                logging.getLogger(__name__).info("draft_terminal", extra={"event": "draft_terminal",
                    "request_id": draft.request_id, "draft_id": draft.draft_id, "status": draft.status,
                    "cost_usd": draft.cost_usd})
                draft.error={"kind":"unknown","message":"Генерацію не завершено."}
                emit(draft,"error",{"error":draft.error})
    threading.Thread(target=work,daemon=True).start()
    return draft


def cancel(draft_id):
    with _changed:
        draft=get(draft_id)
        if draft is None:
            raise LookupError("Чернетку не знайдено.")
        if draft.status not in TERMINAL:
            draft.status="cancelled"
            logging.getLogger(__name__).info("draft_terminal", extra={"event": "draft_terminal",
                "request_id": draft.request_id, "draft_id": draft.draft_id, "status": draft.status})
            emit(draft,"cancelled",{"status":"cancelled"})
        return draft
