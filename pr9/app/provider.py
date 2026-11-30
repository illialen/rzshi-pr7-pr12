"""Клієнт OpenAI-сумісного API та спільна обробка відповідей."""

import os
from pathlib import Path
from time import perf_counter

from dotenv import load_dotenv
from openai import (
    APIConnectionError, APIStatusError, APITimeoutError, OpenAI,
)

load_dotenv(Path(__file__).resolve().parents[1] / ".env")


class LLMError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def complete(messages, *, temperature=None, schema=None, max_tokens=500, deadline=None):
    url = os.getenv("LLM_BASE_URL")
    key = os.getenv("LLM_API_KEY")
    model = os.getenv("LLM_MODEL")
    if not all((url, key, model)):
        raise LLMError(503, "Налаштуйте LLM_BASE_URL, LLM_API_KEY і LLM_MODEL у .env.")
    options = {}
    if schema is not None:
        options["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "support_reply", "strict": True, "schema": schema},
        }
    if os.getenv("LLM_REASONING_EFFORT"):
        options["reasoning_effort"] = os.environ["LLM_REASONING_EFFORT"]
    try:
        timeout = float(os.getenv("LLM_TIMEOUT", "45"))
        if deadline is not None:
            timeout = min(timeout, deadline)
        limit = min(int(os.getenv("LLM_MAX_TOKENS", str(max_tokens))), max_tokens)
        temperature = float(os.getenv("LLM_TEMPERATURE", "0.2")) if temperature is None else temperature
        client = OpenAI(base_url=url, api_key=key, timeout=timeout, max_retries=0)
    except ValueError as exc:
        raise LLMError(503, "Перевірте числові параметри моделі в .env.") from exc
    started = perf_counter()
    try:
        with client:
            response = client.chat.completions.create(
                model=model, messages=messages, temperature=temperature, max_tokens=limit, **options,
            )
    except APITimeoutError as exc:
        raise LLMError(504, "Модель не встигла відповісти. Спробуйте ще раз.") from exc
    except APIConnectionError as exc:
        raise LLMError(503, "Сервіс моделі недоступний.") from exc
    except APIStatusError as exc:
        status = exc.status_code
        if status in (401, 403):
            raise LLMError(503, "Провайдер відхилив доступ. Перевірте ключ і дозволи.") from exc
        if status == 429:
            raise LLMError(429, "Вичерпано ліміт запитів до моделі. Спробуйте пізніше.") from exc
        if status >= 500:
            raise LLMError(503, "Провайдер тимчасово недоступний.") from exc
        raise LLMError(502, "Провайдер відхилив запит. Перевірте модель і її налаштування.") from exc
    if not response.choices:
        raise LLMError(502, "Модель не повернула відповідь.")
    choice = response.choices[0]
    if choice.finish_reason == "length":
        raise LLMError(502, "Відповідь обірвалася через ліміт токенів.")
    answer = choice.message.content
    if not isinstance(answer, str) or not answer.strip():
        raise LLMError(502, "Модель повернула порожню відповідь.")
    return {
        "answer": answer.strip(), "model": response.model or model,
        "elapsed": round(perf_counter() - started, 4),
        "usage": response.usage.model_dump() if response.usage is not None else None,
    }
