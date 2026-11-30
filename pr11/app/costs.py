"""Вартість виклику: токени → гроші.

Провайдер тарифікує токени окремо на вході й на виході; кешовані ним
вхідні токени — дешевше. Ціни — з `.env`, за мільйон токенів; значення
зі зразка орієнтовні, чинні — на сторінці цін провайдера. Безкоштовний
рівень не скасовує розрахунку: рахуємо так, ніби платимо, інакше нема
чого обмежувати й порівнювати.

Модуль знає лише ціни та `usage`; про провайдерів, чернетки й журнал
він не знає. Шлюз викликає `estimate` після кожного звертання і кладе
результат у `Result.cost` та в журнал; ліміт (`budget.py`) додає його
до витрат дня.

Функція нижче — заготовка. Рішення з розділу 2 практичної роботи:

* назви полів `usage`: OpenAI-сумісний API віддає `prompt_tokens`,
  `completion_tokens`, іноді `prompt_tokens_details.cached_tokens`;
  підставний провайдер — те, що ви в ньому напишете. Що робити з
  полями, яких немає;
* `usage` не прийшов (потік обірвано, провайдер не підтримує
  `stream_options`): повернути `None`, нуль чи оцінку за довжиною
  тексту (приблизно 4 символи на токен для англійської, для
  української помітно менше)? Якщо оцінку — вона має бути позначена
  як оцінка, а не факт, у `Result` і в журналі;
* чия ціна: модель запасного варіанту може коштувати інакше, ніж
  основна; підставний провайдер за замовчуванням рахується за цінами
  справжнього (`MOCK_BILLABLE=1`), щоб бюджет можна було перевірити
  без ключа — чи лишати так;
* одиниці й округлення: долари з шістьма знаками, центи, мікродолари?
  Суми за день складаються з тисяч дрібних чисел.
"""

import os

from dotenv import load_dotenv

load_dotenv()

# Ціни за мільйон токенів, у доларах.
PRICE_INPUT = float(os.getenv("LLM_PRICE_INPUT_PER_1M", "0.30"))
PRICE_OUTPUT = float(os.getenv("LLM_PRICE_OUTPUT_PER_1M", "2.50"))
_cached = os.getenv("LLM_PRICE_CACHED_INPUT_PER_1M", "")
PRICE_CACHED_INPUT = float(_cached) if _cached else PRICE_INPUT * 0.25
MOCK_BILLABLE = os.getenv("MOCK_BILLABLE", "1") == "1"


def settings() -> dict:
    """Чинні ціни — для сторінки й журналу."""
    return {
        "input_per_1m": PRICE_INPUT,
        "output_per_1m": PRICE_OUTPUT,
        "cached_input_per_1m": PRICE_CACHED_INPUT,
        "mock_billable": MOCK_BILLABLE,
        "currency": "USD",
    }


def estimate(usage, *, provider=None, model=None, text=None):
    if provider=="mock" and not MOCK_BILLABLE:
        return 0.0, False
    if not usage:
        if text is None: return None,True
        tokens=(len(text.encode("utf-8"))+2)//3
        return tokens*PRICE_OUTPUT/1_000_000,True
    incoming=usage.get("prompt_tokens") or 0
    outgoing=usage.get("completion_tokens") or 0
    cached=min(incoming,(usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
    return ((incoming-cached)*PRICE_INPUT+cached*PRICE_CACHED_INPUT+outgoing*PRICE_OUTPUT)/1_000_000,False
