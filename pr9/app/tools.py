"""Інструменти помічника: що модель може попросити виконати і як це
перевіряється.

Єдине місце застосунку, яке знає і про модель, і про сервіс магазину
(`shop/service.py`). Тут описано інструменти для моделі, тут перевіряють
аргументи, які вона повернула, і тут викликають сервіс. Модуль моделі
(`app/llm.py`) не знає, які інструменти існують, а сервіс не знає, що
його викликає модель.

Набір можливостей помічника задано (розділ 2 практичної роботи):

* перелік замовлень клієнта і стан конкретного замовлення;
* пошук товарів у каталозі й картка товару;
* наявність товару на складі;
* вартість і строк доставки;
* заявка на повернення товару.

Скасування замовлення — на ваш розсуд, з обґрунтуванням. Адміністративні
операції сервісу моделі недоступні за жодних умов.

Функції нижче — заготовки. Рішення з розділу 2 практичної роботи:

* скільки інструментів і які саме: одна функція сервісу — один
  інструмент, чи інакше; як їх назвати й описати, щоб модель обирала
  правильно — і коли не обирала жодного;
* які параметри має кожен інструмент і як їх обмежити схемою: типи,
  переліки допустимих значень, формати, межі;
* звідки береться, хто клієнт: з аргументів, які заповнила модель, чи з
  контексту сеансу, який модель не бачить і не може змінити;
* що перевірити після схеми: чи існує замовлення, чиє воно, чи
  дозволена операція;
* що повертати моделі з результату сервісу: запис цілком чи лише
  потрібні поля — і чому;
* як повідомляти моделі про відмову й помилку так, щоб вона могла
  пояснити їх клієнтові, не вигадуючи.
"""

from dataclasses import dataclass


@dataclass
class Context:
    """Те, що відомо про сеанс незалежно від моделі.

    `customer_id` — клієнт, який увійшов. У справжньому застосунку його
    бере веб-рівень із сесії після автентифікації; тут його обирають на
    сторінці. Модель цього поля не бачить і змінити не може.
    """

    customer_id: str


@dataclass
class ToolResult:
    """Підсумок одного виклику інструмента.

    `status` — що сталося, наприклад: `ok` — виконано; `rejected` —
    виклик не пройшов ваших перевірок, сервіс не викликався; `error` —
    сервіс відмовив або не відповів. `content` — те, що піде моделі як
    результат виклику. `reason` — пояснення для журналу й сторінки, якщо
    виклик відхилено або він завершився помилкою. `arguments` —
    аргументи після перевірки, якщо до неї дійшло. Склад полів — ваше
    рішення; `app/assistant.py` і сторінка працюють з тим, що тут буде.
    """

    status: str
    content: dict | list | str | None = None
    reason: str | None = None
    arguments: dict | None = None


import json
from threading import RLock
from jsonschema import validate
from jsonschema.exceptions import ValidationError
from shop import service
SERVICE_LOCK=RLock()

def object_schema(properties, required=()):
    return {"type":"object","properties":properties,"required":list(required),"additionalProperties":False}


TEXT={"type":"string","minLength":1,"maxLength":160}
ORDER={"type":"string","pattern":"^[0-9]{5,8}$"}
QUANTITY={"type":"integer","minimum":1,"maximum":100}
DEFINITIONS={
    "list_orders":("Перелік замовлень поточного клієнта",object_schema({})),
    "get_order":("Показати стан конкретного замовлення",object_schema({"order_id":ORDER},["order_id"])),
    "search_products":("Пошук за назвою чи категорією",object_schema({"query":TEXT,"category":TEXT},["query"])),
    "get_product":("Характеристики товару за артикулом",object_schema({"sku":TEXT},["sku"])),
    "get_stock":("Наявність за артикулом",object_schema({"sku":TEXT},["sku"])),
    "delivery_quote":("Вартість і термін доставки",object_schema({
        "city":TEXT,"method":{"enum":["branch","courier","pickup"]},
        "items":{"type":"array","minItems":1,"maxItems":20,
          "items":object_schema({"sku":TEXT,"quantity":QUANTITY},["sku","quantity"])}
    },["city","method","items"])),
    "create_return":("Створити заявку на повернення, якщо клієнт явно попросив",object_schema({
        "order_id":ORDER,"sku":TEXT,"reason":{"enum":["not_suitable","defect"]},"quantity":QUANTITY,
    },["order_id","sku","reason"])),
}


def specs():
    return [{"type":"function","function":{"name":key,"description":description,"parameters":parameters}}
            for key,(description,parameters) in DEFINITIONS.items()]


def public_order(order):
    output={key:order[key] for key in ("order_id","created_at","status","status_label","total")}
    output["items"]=[{key:item[key] for key in ("sku","quantity")} for item in order["items"]]
    allowed=("method","city","carrier","tracking","expected_at","delivered_at")
    delivery=order.get("delivery") or {}
    output["delivery"]={key:delivery[key] for key in allowed if key in delivery}
    return output


def call(name: str, raw_arguments: str, ctx: Context) -> ToolResult:
    if name not in DEFINITIONS:
        return ToolResult("rejected",reason="Інструмент недоступний.")
    try:
        if len(raw_arguments)>6000:
            raise ValueError
        args=json.loads(raw_arguments)
        validate(args,DEFINITIONS[name][1])
    except (ValueError,TypeError,ValidationError):
        return ToolResult("rejected",reason="Аргументи не відповідають схемі.")
    try:
        with SERVICE_LOCK:
            if name in {"get_order","create_return"}:
                order=service.get_order(args["order_id"])
                if order["customer_id"]!=ctx.customer_id:
                    return ToolResult("rejected",reason="Замовлення недоступне в цьому сеансі.",arguments=args)
                if name=="get_order":
                    data=public_order(order)
                else:
                    data=service.create_return(**args)
                    data.pop("comment",None)
            elif name=="list_orders":
                data=service.list_orders(ctx.customer_id)[:20]
            elif name=="get_product":
                product=service.get_product(**args)
                data={k:product[k] for k in ("sku","name","category","price","weight_kg","warranty_months","returnable")}
            elif name=="search_products":
                data=service.search_products(**args,limit=8)
            elif name=="delivery_quote":
                data=service.delivery_quote(**args)
            else:
                data=service.get_stock(**args)
        return ToolResult("ok",data,arguments=args)
    except service.ShopError as exc:
        return ToolResult("error",reason=str(exc),arguments=args)
