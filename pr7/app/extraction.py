"""Конвеєр обробки документа: від байтів файлу до рішення, що з ним робити.

Єдине місце, яке знає всі кроки послідовно: підготувати зображення
(`images.prepare`), вилучити поля (`llm.extract`), перевірити їх
правилами (`rules.check`) і вирішити долю документа. Учасники одне про
одного не знають: модуль зображень — про модель, модель — про правила,
правила — про веб-рівень.

Рішення про документ — одне з трьох:

* `auto` — дані можна передати в реєстр платежів без людини;
* `review` — дані є, але їх має переглянути людина: причини перелічено;
* `reject` — це не рахунок на оплату або з документа нічого не взяти.

Рішення ухвалює код за результатами перевірок, а не модель. Функції
нижче — заготовки:

* які перевірки мають бути пройдені для `auto` і чи всі проблеми
  однаково важкі: неправильна одиниця виміру і неправильний IBAN
  коштують по-різному;
* що робити з полем, якого модель не прочитала, і з полем, яке вона
  прочитала, але про яке сама сказала, що не впевнена;
* що вимірювати окремо: підготовку, вилучення, перевірки.
"""

from dataclasses import dataclass, field

from .rules import Issue, check
from . import images, llm, schema
from time import perf_counter
from jsonschema.exceptions import ValidationError


@dataclass
class Result:
    """Результат конвеєра — те, з чим працює веб-рівень.

    `decision` — `auto`, `review` або `reject`; `reasons` — чому саме так,
    словами для людини. `document` — поля, які повернула модель і які
    пройшли схему (або `None`, якщо до цього не дійшло). `issues` —
    проблеми, знайдені правилами. `image` — розміри до й після підготовки.
    `elapsed` — час за етапами, наприклад `{"prepare": 0.05,
    "extraction": 6.8, "checks": 0.001}`. `usage` — токени, якщо модель
    викликалась.
    """

    decision: str
    reasons: list[str] = field(default_factory=list)
    document: dict | None = None
    issues: list[Issue] = field(default_factory=list)
    image: dict = field(default_factory=dict)
    model: str | None = None
    elapsed: dict = field(default_factory=dict)
    usage: dict | None = None


def decide(document, issues):
    if document["document_type"] and document["document_type"]!="рахунок":
        return "reject", ["Документ іншого типу."]
    if not document["document_type"] and not any(
        (document["number"], document["date"], document["items"], document["supplier"]["name"])
    ):
        return "reject", ["Не вдалося вилучити дані документа."]
    blocking=[f"{item.field}: {item.message}" for item in issues if item.severity=="error"]
    return ("review",blocking) if blocking else ("auto",["Контрольні правила пройдено."])


def process(content: bytes) -> Result:
    started=perf_counter()
    image=images.prepare(content)
    prepared=perf_counter()-started
    result=llm.extract(image)
    try:
        document=schema.validate(result["answer"])
    except (ValueError, ValidationError) as exc:
        raise llm.LLMError(502,"Відповідь моделі не відповідає схемі.") from exc
    started=perf_counter()
    issues=check(document)
    decision,reasons=decide(document,issues)
    return Result(decision,reasons,document,issues,{"original":image.original,"sent":image.sent},
        result["model"],{"prepare":prepared,"model":result["elapsed"],"rules":perf_counter()-started},result["usage"])
