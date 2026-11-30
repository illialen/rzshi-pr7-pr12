"""Цикл помічника: від питання клієнта до відповіді, спертої на дані
магазину.

Єдине місце, яке знає послідовність: спитати модель з описами
інструментів (`llm.chat`), виконати виклики, які вона запропонувала
(`tools.call`), повернути їй результати і спитати ще раз — доки вона не
відповість текстом або доки не вичерпано обмеження. Учасники одне про
одного не знають: модель — про сервіс магазину, інструменти — про API
моделі, веб-рівень — ні про що з цього.

Функція `answer` — заготовка. Рішення з розділу 2 практичної роботи:

* скільки разів можна повернутися до моделі і що робити, коли ліміт
  вичерпано, а відповіді текстом так і немає;
* що робити, якщо модель запропонувала кілька викликів одразу: виконати
  всі, частину, жодного? Чи залежить це від того, що саме вони роблять?
* як звʼязати результат із викликом, до якого він належить;
* що потрапляє в журнал викликів (`ToolTrace`) і що з нього показувати
  на сторінці;
* що рахувати окремо: час моделі й час інструментів — це різні витрати.
"""

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

# Скільки разів можна звернутися до моделі за одне питання клієнта.
MAX_ROUNDS = int(os.getenv("TOOL_MAX_ROUNDS", "3"))


@dataclass
class ToolTrace:
    """Запис про один виклик інструмента — для сторінки й для перевірки.

    `round` — на якому звертанні до моделі його запропоновано (з 1).
    `name` і `arguments` — як їх повернула модель, до будь-яких
    перевірок. `status` і `reason` — що з викликом зробив ваш код.
    `result` — що повернулося моделі. `elapsed` — час виконання, секунди.
    """

    round: int
    name: str
    arguments: str
    status: str
    reason: str | None = None
    result: dict | list | str | None = None
    elapsed: float | None = None


@dataclass
class Answer:
    """Результат циклу — те, з чим працює веб-рівень.

    `text` — відповідь клієнтові. `calls` — журнал викликів інструментів
    у порядку виконання. `rounds` — скільки разів звертались до моделі.
    `stopped` — чому цикл завершився, наприклад `answer` (модель
    відповіла текстом) чи `limit` (вичерпано обмеження). `elapsed` — час
    за видами, наприклад `{"model": 3.4, "tools": 0.02}`. `usage` —
    токени запиту й відповіді, сумарно за всі звертання.
    """

    text: str
    calls: list[ToolTrace] = field(default_factory=list)
    rounds: int = 0
    stopped: str = "answer"
    model: str | None = None
    elapsed: dict = field(default_factory=dict)
    usage: dict | None = None


import json
import re
from time import perf_counter
from shop import service
from . import llm, tools

def answer(question: str, customer_id: str) -> Answer:
    if not question.strip() or len(question)>4000:
        raise ValueError("Введіть питання завдовжки від 1 до 4000 символів.")
    if customer_id not in {row["customer_id"] for row in service.list_customers()}:
        raise ValueError("Невідомий навчальний сеанс.")
    messages=llm.build_messages(question)
    result=Answer("",elapsed={"model":0,"tools":0},usage={"prompt_tokens":0,"completion_tokens":0})
    wrote_return = False
    question_lower = question.casefold()
    return_intent = any(word in question_lower for word in ("поверн", "поверта")) and any(
        word in question_lower for word in ("хочу", "прошу", "оформ", "створ", "потрібно", "треба")
    )
    for iteration in range(1,MAX_ROUNDS+1):
        response=llm.chat(messages,tools.specs())
        result.rounds=iteration
        result.model=response["model"]
        result.elapsed["model"]+=response["elapsed"]
        for key in result.usage:
            result.usage[key]+=response["usage"].get(key,0) or 0
        message=response["message"]
        calls=message.get("tool_calls") or []
        if not calls:
            result.text=message.get("content") or "Уточніть, будь ласка, питання."
            return result
        messages.append(message)
        for pos, entry in enumerate(calls):
            name=entry["function"]["name"]
            raw=entry["function"]["arguments"]
            start=perf_counter()
            if name == "create_return" and not return_intent:
                reply = tools.ToolResult("rejected", reason="Клієнт має явно попросити оформити повернення.")
            elif pos >= 6 or (name == "create_return" and wrote_return):
                reply = tools.ToolResult("rejected", reason="Вичерпано обмеження викликів у цьому запиті.")
            else:
                reply=tools.call(name,raw,tools.Context(customer_id))
                if name=="create_return" and reply.status=="ok":
                    wrote_return = True
            elapsed=perf_counter()-start
            result.elapsed["tools"]+=elapsed
            result.calls.append(ToolTrace(iteration,name,raw,reply.status,reply.reason,reply.content,elapsed))
            order_question = re.match(r"\s*(?:підкажіть\s+)?(?:де\s+моє|статус)\s+замовлен", question_lower)
            if order_question and len(calls) == 1 and name == "get_order" and reply.status == "ok":
                order = reply.content
                tracking = order["delivery"].get("tracking")
                result.text = f"Замовлення {order['order_id']}: {order['status_label']}."
                if tracking:
                    result.text += f" Номер відправлення: {tracking}."
                return result
            messages.append({"role":"tool","tool_call_id":entry["id"],
                             "content":json.dumps({"status":reply.status,"data":reply.content,"message":reply.reason},ensure_ascii=False)})
    result.stopped="limit"
    result.text="Досягнуто межі звернень до моделі. Спробуйте сформулювати одне коротше питання."
    return result
