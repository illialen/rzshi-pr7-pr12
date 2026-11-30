"""Схема вилучення реквізитів, яка дозволяє явно позначити невідоме."""
import json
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
    return value
