"""Схема вилучення реквізитів, яка дозволяє явно позначити невідоме."""
import json
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from jsonschema import validate as check_schema

TEXT = {"type": ["string", "null"]}
MONEY = {"type": ["string", "number", "null"]}


def obj(fields):
    return {"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}


def output_schema():
    return obj({
        "document_type": TEXT, "number": TEXT, "date": TEXT, "valid_until": TEXT,
        "supplier": obj({"name":TEXT,"code":TEXT,"iban":TEXT}),
        "buyer": obj({"name":TEXT,"code":TEXT}),
        "items":{"type":"array","items":obj({"name":TEXT,"unit":TEXT,"quantity":MONEY,"price":MONEY,"amount":MONEY})},
        "total_without_vat": MONEY, "vat": MONEY, "total": MONEY,
    })


def validate(raw):
    value = json.loads(raw)
    check_schema(value, output_schema())
    kind = (value["document_type"] or "").strip().casefold()
    if kind in {"рахунок", "рахунок на оплату", "рахунок-фактура", "invoice"}:
        value["document_type"] = "рахунок"
    for party in ("buyer", "supplier"):
        if value[party]["code"]:
            value[party]["code"] = "".join(value[party]["code"].split())
    if value["supplier"]["iban"]:
        value["supplier"]["iban"] = "".join(value["supplier"]["iban"].split()).upper()
    for field in ("date", "valid_until"):
        date = value[field]
        if date and re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}", date.strip()):
            try:
                value[field] = datetime.strptime(date.strip(), "%d.%m.%Y").date().isoformat()
            except ValueError:
                pass
    for row, fields in [(value, ("total_without_vat", "vat", "total")),
                        *((item, ("quantity", "price", "amount")) for item in value["items"])]:
        for field in fields:
            if isinstance(row[field], str):
                compact = "".join(row[field].split()).replace(",", ".")
                try:
                    if Decimal(compact).is_finite():
                        row[field] = compact
                except InvalidOperation:
                    pass
    return value
