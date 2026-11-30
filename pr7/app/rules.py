"""Програмні правила: перевірка змісту вилучених даних.

Схема (`app/schema.py`) каже, що IBAN — рядок, а сума — число. Чи це
справжній IBAN і чи сходиться сума з позиціями, схема не знає. Це знає
документ: у рахунку багато надлишковості — контрольні розряди в кодах,
підсумки, що мають дорівнювати сумі рядків, ПДВ, що має дорівнювати
п'ятій частині. Модель, яка прочитала 8 замість 3, цю надлишковість
порушує, і код це бачить. Правила тут не знають ні про модель, ні про
веб-рівень: на вході — перевірений за схемою словник, на виході — перелік
знайдених проблем.

Набір правил задано (розділ 2 практичної роботи):

* IBAN: формат і контрольне число за ISO 13616 (залишок mod 97);
* код постачальника й покупця: 8 цифр ЄДРПОУ з контрольним розрядом
  або 10 цифр РНОКПП;
* арифметика: кількість × ціна = сума в кожному рядку; сума рядків =
  разом без ПДВ; ПДВ = 20 % (або нуль для неплатника); разом + ПДВ =
  до сплати — з допуском на округлення, який ви оберете й обґрунтуєте;
* дати: існують, не з майбутнього, строк дії не раніше дати рахунку;
* покупець — ваша компанія (`reference/company.json`);
* постачальник відомий, і IBAN збігається з довідником
  (`reference/suppliers.json`);
* обовʼязкові поля присутні.

Рішення — ваші: які правила дають помилку, а які — попередження; чи
перевіряти правило, якщо потрібного поля немає; як рахувати гроші, щоб
0,1 + 0,2 не дало 0,30000000000000004.
"""

import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from dataclasses import dataclass
from pathlib import Path

REFERENCE_DIR = Path(__file__).resolve().parent.parent / "reference"


@dataclass
class Issue:
    """Проблема, знайдена правилом.

    `field` — шлях до поля, наприклад `supplier.iban` чи `items.1.amount`
    (другий рядок: індекс — з нуля); сторінка підсвічує поле з таким
    шляхом. `rule` — коротка назва
    правила. `message` — пояснення для людини, яка перевірятиме документ.
    `severity` — `error` або `warning`; що з цього випливає для рішення,
    вирішує `app/extraction.py`.
    """

    field: str
    rule: str
    message: str
    severity: str = "error"


def load_reference() -> tuple[dict, list[dict]]:
    """Прочитати реквізити своєї компанії й довідник постачальників."""
    company = json.loads((REFERENCE_DIR / "company.json").read_text(encoding="utf-8"))
    suppliers = json.loads((REFERENCE_DIR / "suppliers.json").read_text(encoding="utf-8"))
    return company, suppliers


def valid_code(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{8}|[0-9]{10}", value):
        return False
    digits = list(map(int, value))
    if len(digits)==10:
        weights=(-1,5,7,9,4,6,10,5,7)
        return sum(a*b for a,b in zip(digits,weights)) % 11 % 10 == digits[-1]
    central=30_000_000 <= int(value) < 60_000_000
    weights=(7,1,2,3,4,5,6) if central else (1,2,3,4,5,6,7)
    control=sum(a*b for a,b in zip(digits,weights)) % 11
    if control==10:
        control=sum(a*(b+2) for a,b in zip(digits,weights)) % 11 % 10
    return control==digits[-1]


def money(value):
    try:
        number=Decimal(str(value))
        if number.is_finite() and 0 <= number <= 10**12:
            return number
    except InvalidOperation:
        pass
    return None


def check(document: dict) -> list[Issue]:
    issues=[]
    def issue(field,rule,message):
        issues.append(Issue(field,rule,message))

    if not document["document_type"]:
        issue("document_type","required","Тип документа не розпізнано.")
        return issues
    if document["document_type"] != "рахунок":
        issue("document_type","document_type","Документ іншого типу.")
        return issues
    company,suppliers=load_reference()
    supplier,buyer=document["supplier"],document["buyer"]
    def name(value):
        return re.sub(r"[^\w]+","",str(value or "").casefold())
    for label,party in (("supplier",supplier),("buyer",buyer)):
        if not party["name"]:
            issue(label+".name","required","Назву не розпізнано.")
        if not valid_code(party["code"]):
            issue(label+".code","code_checksum","Код відсутній або має неправильний контрольний розряд.")
    if buyer["code"]!=company["code"] or name(buyer["name"])!=name(company["name"]):
        issue("buyer","buyer","Покупець не збігається з довідником.")
    matched=next((x for x in suppliers if x["code"]==supplier["code"]),None)
    iban=re.sub(r"\s+","",supplier["iban"] or "").upper()
    if not re.fullmatch(r"UA[0-9]{27}",iban):
        issue("supplier.iban","iban_format","Неправильний формат українського IBAN.")
    elif int(iban[4:]+"3010"+iban[2:4]) % 97 != 1:
        issue("supplier.iban","iban_checksum","Контрольне число IBAN не збігається.")
    if not matched or matched["iban"]!=iban or name(matched["name"])!=name(supplier["name"]):
        issue("supplier","iban_registry","Постачальник або його IBAN не збігається з довідником.")

    if not (document["number"] or "").strip():
        issue("number","required","Номер рахунку не розпізнано.")
    issued=None
    for field in ("date","valid_until"):
        if field=="valid_until" and not document[field]:
            continue
        try:
            actual=date.fromisoformat(document[field] or "")
            if field=="date":
                issued=actual
                if issued>date.today(): raise ValueError
            elif issued and actual<issued:
                raise ValueError
        except ValueError:
            issue(field,"date","Некоректна дата або порядок дат.")

    tolerance=Decimal("0.01")
    amounts=[]
    if not document["items"]:
        issue("items","required","Позицій рахунку немає.")
    for i,item in enumerate(document["items"]):
        quantity,price,amount=(money(item[x]) for x in ("quantity","price","amount"))
        if quantity is None or price is None or amount is None or not item["name"] or not item["unit"]:
            issue(f"items[{i}]","required","Позицію вилучено не повністю.")
        if amount is not None:
            amounts.append(amount)
        if None not in (quantity,price,amount) and abs(quantity*price-amount)>tolerance:
            issue(f"items[{i}].amount","arithmetic_line","Кількість × ціна не збігається із сумою.")
    net,vat,total=(money(document[x]) for x in ("total_without_vat","vat","total"))
    if None in (net,vat,total):
        issue("total","required","Підсумкові суми відсутні або некоректні.")
    else:
        if len(amounts)==len(document["items"]) and abs(sum(amounts)-net)>tolerance:
            issue("total_without_vat","arithmetic_subtotal","Сума рядків не збігається з підсумком.")
        if matched and abs(vat-net*(Decimal(".20") if matched["vat_payer"] else 0))>tolerance:
            issue("vat","arithmetic_vat","ПДВ не збігається з розрахунком.")
        if abs(net+vat-total)>tolerance:
            issue("total","arithmetic_total","Підсумок включно з ПДВ не збігається.")
    return issues
