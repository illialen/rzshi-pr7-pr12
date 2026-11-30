"""Справжній провайдер: OpenAI-сумісний API — той самий, що в ПР3–ПР9.

Єдиний модуль застосунку, який імпортує SDK `openai`. Його справа —
перетворити наш `Request` на виклик API, а відповідь і збої API — на
`Result`, `Chunk` і `ProviderError` з `base.py`. Що робити зі збоєм —
повторити, зачекати, перейти на запасний варіант — тут не вирішується:
це справа шлюзу.

Клас нижче — заготовка. Рішення з розділу 2 практичної роботи:

* який виняток SDK у який `kind` перетворюється і який із них
  `retryable`: `APITimeoutError`, `RateLimitError` (429),
  `APIConnectionError`, `InternalServerError` (5xx),
  `AuthenticationError` (401), `BadRequestError` (400). Де взяти
  `Retry-After`, якщо провайдер його надіслав;
* таймаут: SDK приймає його при створенні клієнта і на окремий виклик
  (`with_options`). Що передавати — `LLM_TIMEOUT` на спробу чи щось
  інше — і хто рахує таймаут бездіяльності в streaming: SDK такого не
  вміє, це робиться у споживача фрагментів;
* `max_retries` SDK за замовчуванням не нульовий — SDK сам мовчки
  повторює деякі запити. Залишити це йому чи вимкнути й повторювати у
  шлюзі, де видно спроби, бюджет і запасний варіант;
* streaming: `stream=True` віддає обʼєкт, по якому йдуть фрагментами
  (`choices[0].delta.content`). Як закрити його, якщо споживач
  перестав читати (скасування, таймаут бездіяльності), і чи приходить
  `usage` в останньому фрагменті (`stream_options`), а якщо ні —
  що записати;
* що з відповіді потрапляє в `detail` для журналу, а що — у `message`
  для людини. Ключ і повний текст запиту — ні туди, ні туди.

Обробку збоїв із ПР3–ПР9 перенесіть сюди — але тепер вона не підіймає
власний `LLMError`, а зводить усе до `ProviderError`.
"""

from typing import Iterator

from .base import Chunk, ProviderError, Request, Result


import os
from time import perf_counter
from openai import OpenAI, APIError, APIConnectionError, APITimeoutError


def translated(exc):
    if isinstance(exc,APITimeoutError):
        return ProviderError("timeout","Запит перевищив таймаут.",retryable=True)
    if isinstance(exc,APIConnectionError):
        return ProviderError("unavailable","З’єднання з провайдером недоступне.",retryable=True)
    status=getattr(exc,"status_code",0)
    if status==429:
        after=getattr(exc,"response",None)
        value=after.headers.get("Retry-After") if after is not None else None
        try: seconds=float(value)
        except (ValueError,TypeError): seconds=None
        return ProviderError("rate_limit","Провайдер обмежив частоту.",retryable=True,retry_after=seconds)
    if status>=500:
        return ProviderError("unavailable","Провайдер тимчасово недоступний.",retryable=True)
    return ProviderError("auth" if status in {401,403} else "bad_request","Провайдер відхилив запит.")


class OpenAICompatProvider:
    name="openai"

    def __init__(self, base_url, api_key, model, timeout):
        self.model=model
        self.client=OpenAI(base_url=base_url,api_key=api_key,timeout=timeout,max_retries=0)

    def call(self,request,stream=False):
        options = {"stream_options": {"include_usage": True}} if stream else {}
        if effort := os.getenv("LLM_REASONING_EFFORT"):
            options["reasoning_effort"] = effort
        return self.client.chat.completions.create(
            model=request.model or self.model, messages=request.messages,
            temperature=request.temperature, max_tokens=request.max_tokens,
            stream=stream, **options,
        )

    def complete(self,request):
        start=perf_counter()
        try:
            completion=self.call(request)
            if not completion.choices:
                raise ProviderError("bad_request","Порожня відповідь моделі.")
            choice=completion.choices[0]
            usage=completion.usage.model_dump() if completion.usage else None
            return Result(choice.message.content or "",self.name,completion.model,usage,choice.finish_reason,perf_counter()-start)
        except APIError as exc:
            raise translated(exc) from exc

    def stream(self,request):
        try:
            with self.call(request,True) as events:
                for event in events:
                    self.model=event.model or self.model
                    choice=next(iter(event.choices),None)
                    yield Chunk(choice.delta.content or "" if choice else "",
                                event.usage.model_dump() if event.usage else None,
                                choice.finish_reason if choice else None)
        except APIError as exc:
            raise translated(exc) from exc
