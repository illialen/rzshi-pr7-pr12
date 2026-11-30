"""Шлюз до моделі: єдиний шлях, яким застосунок звертається до
провайдера.

Решта застосунку не викликає провайдерів напряму. Вона каже шлюзу
«згенеруй» — і отримує або результат, або контрольовану помилку. Між
цими двома подіями шлюз робить те, що не повинен робити ані провайдер,
ані веб-рівень, ані фонова задача:

* обирає провайдера за конфігурацією (`LLM_PROVIDER`) і запасний
  варіант (`LLM_FALLBACK`);
* тримає таймаути: на спробу, на бездіяльність у streaming, на весь
  запит разом зі спробами;
* повторює спроби — лише ті збої, які має сенс повторювати, з
  наростаючою паузою й випадковою часткою, не більше `MAX_ATTEMPTS`
  і не довше за `TOTAL_TIMEOUT`;
* обмежує кількість одночасних звертань до провайдера на весь
  застосунок (`MAX_CONCURRENT`);
* перериває роботу, коли той, хто просив, передумав;
* повідомляє, що відбувається: яка спроба, який провайдер, чи це
  запасний варіант — щоб сторінка могла це показати.

Шлюз не знає, що саме генерується (чернетка відповіді чи щось інше) і
звідки прийшов запит (сторінка, тест, скрипт). Він знає лише
`providers.base`.

Функції нижче — заготовки. Рішення з розділу 2 практичної роботи:

* три таймаути — на спробу, на бездіяльність, на весь запит. Який
  ловить що, і що стається, коли спливає кожен із них посеред
  streaming, коли частину тексту вже віддано;
* які `kind` повторювати, а які ні; що робити з `retry_after` від
  провайдера, якщо він більший за ваш бюджет часу;
* чи повторювати спробу після того, як перший фрагмент уже віддано
  споживачеві. Якщо так — як сказати йому «починаємо спочатку»;
* коли вмикати запасний варіант: після всіх спроб, після першої, одразу
  на певних видах збою? Що з результату має сказати, що він запасний;
* що означає `MAX_CONCURRENT`, коли місця немає: чекати (скільки?) чи
  відмовляти одразу — і як це відрізняється від обмеження частоти для
  клієнтів у `app/limits.py`;
* як передавати фрагменти й стан назовні: зворотний виклик, генератор,
  черга? Як дізнаватися про скасування між фрагментами й між спробами;
* що потрапляє в підсумок для журналу: спроби, провайдер, модель, час
  до першого фрагмента, загальний час, токени.
"""

import os
from typing import Callable

from dotenv import load_dotenv

from .providers.base import Provider, Request, Result

load_dotenv()

PROVIDER = os.getenv("LLM_PROVIDER", "mock")
FALLBACK = os.getenv("LLM_FALLBACK", "none")

TIMEOUT = float(os.getenv("LLM_TIMEOUT", "20"))
IDLE_TIMEOUT = float(os.getenv("LLM_IDLE_TIMEOUT", "8"))
TOTAL_TIMEOUT = float(os.getenv("LLM_TOTAL_TIMEOUT", "45"))
MAX_ATTEMPTS = int(os.getenv("LLM_MAX_ATTEMPTS", "3"))
BACKOFF_BASE = float(os.getenv("LLM_BACKOFF_BASE", "0.5"))
BACKOFF_MAX = float(os.getenv("LLM_BACKOFF_MAX", "8"))
MAX_CONCURRENT = int(os.getenv("LLM_MAX_CONCURRENT", "2"))

# Параметри генерації — спільні для всіх провайдерів.
MODEL = os.getenv("LLM_MODEL")
TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.3"))
MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "600"))


def settings() -> dict:
    """Чинні налаштування шлюзу — для сторінки й журналу. Ключа тут
    немає і бути не може."""
    return {
        "provider": PROVIDER,
        "fallback": FALLBACK,
        "model": "mock-1" if PROVIDER == "mock" else MODEL,
        "timeout": TIMEOUT,
        "idle_timeout": IDLE_TIMEOUT,
        "total_timeout": TOTAL_TIMEOUT,
        "max_attempts": MAX_ATTEMPTS,
        "max_concurrent": MAX_CONCURRENT,
    }


from contextlib import closing
from dataclasses import replace
from queue import Queue, Empty, Full
from random import uniform
from threading import BoundedSemaphore, Thread, Event
from time import perf_counter, sleep

from .providers.base import ProviderError
from .providers.mock import MockProvider
from .providers.openai_compat import OpenAICompatProvider

SLOTS=BoundedSemaphore(max(1,MAX_CONCURRENT))
END=object()


def make_provider(name):
    if name=="mock":
        return MockProvider()
    url,key=os.getenv("LLM_BASE_URL"),os.getenv("LLM_API_KEY")
    model=MODEL if name=="openai" else name
    if not all((url,key,model)):
        raise ProviderError("auth","Налаштуйте адресу, ключ і назву моделі.")
    return OpenAICompatProvider(url,key,model,TIMEOUT)


def run_attempt(provider,request,on_delta,is_cancelled,deadline):
    if not SLOTS.acquire(blocking=False):
        raise ProviderError("busy","Усі місця генерації зайняті.")
    stopped=Event()
    events=Queue(maxsize=32)
    started=perf_counter()
    def send(item):
        while not stopped.is_set():
            try:
                events.put(item,timeout=.05)
                return True
            except Full:
                continue
        return False

    def producer():
        try:
            with closing(provider.stream(request)) as stream:
                for chunk in stream:
                    if not send(chunk):
                        return
            send(END)
        except ProviderError as exc:
            send(exc)
        except Exception:
            send(ProviderError("unknown","Не вдалося отримати відповідь."))
        finally:
            SLOTS.release()
    Thread(target=producer,daemon=True).start()
    chunks=[]
    usage=None
    first=None
    finish=None
    idle=started+IDLE_TIMEOUT
    try:
        while True:
            if is_cancelled():
                raise ProviderError("cancelled","Генерацію скасовано.")
            now=perf_counter()
            if now >= deadline:
                raise ProviderError("timeout", "Вичерпано загальний час.")
            if now >= started + TIMEOUT:
                raise ProviderError("timeout", "Вичерпано час окремої спроби.", retryable=True)
            if now >= idle:
                raise ProviderError("timeout", "Потік не надсилає фрагменти вчасно.", retryable=True)
            left = min(deadline, started + TIMEOUT, idle) - now
            try:
                item=events.get(timeout=min(.1,left))
            except Empty:
                continue
            if item is END:
                break
            if isinstance(item,ProviderError):
                raise item
            idle=perf_counter()+IDLE_TIMEOUT
            if item.text:
                if first is None: first=perf_counter()-started
                chunks.append(item.text)
                on_delta(item.text)
            usage=item.usage or usage
            finish=item.finish_reason or finish
        if not chunks or finish=="length":
            raise ProviderError("bad_response","Відповідь порожня або обірвана.")
        result=Result("".join(chunks),provider.name,provider.model,usage,finish,perf_counter()-started)
        result.first_chunk=first
        return result
    finally:
        stopped.set()


def generate(request,on_delta,on_status,is_cancelled,on_attempt=None,before_attempt=None):
    deadline=perf_counter()+TOTAL_TIMEOUT
    variants=[PROVIDER]+([FALLBACK] if FALLBACK not in {"none","",PROVIDER} else [])
    attempt=0
    error=ProviderError("unavailable","Генерація недоступна.")
    for slot,name in enumerate(variants):
        for retry in range(MAX_ATTEMPTS if slot==0 else 1):
            if is_cancelled():
                raise ProviderError("cancelled","Генерацію скасовано.")
            if perf_counter()>=deadline:
                raise ProviderError("timeout","Вичерпано загальний час.")
            attempt+=1
            timing=perf_counter()
            on_status({"status":"running","attempt":attempt,"provider":name,"fallback":bool(slot),"reset":attempt>1})
            if before_attempt: before_attempt(attempt,name)
            try:
                adapter=make_provider(name)
                attempt_request=replace(request,model=adapter.model if slot else request.model,
                    metadata={k:v for k,v in request.metadata.items() if not slot or k!="mock_failure"})
                response=run_attempt(adapter,attempt_request,on_delta,is_cancelled,deadline)
            except ProviderError as exc:
                error=exc
                if on_attempt: on_attempt(attempt,name,bool(slot),None,exc,perf_counter()-timing)
                if exc.kind in {"cancelled","busy","budget"}:
                    raise
                if not exc.retryable or retry+1>=MAX_ATTEMPTS or slot:
                    break
                delay=max(exc.retry_after or 0,min(BACKOFF_MAX,BACKOFF_BASE*2**retry)+uniform(0,.15))
                until=min(deadline,perf_counter()+delay)
                while perf_counter()<until:
                    if is_cancelled(): raise ProviderError("cancelled","Генерацію скасовано.")
                    sleep(min(.05,max(0,until-perf_counter())))
            else:
                if on_attempt: on_attempt(attempt,name,bool(slot),response,None,perf_counter()-timing)
                return response
    raise error
