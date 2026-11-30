import json
from jsonschema import validate as check

PROPERTIES={
 "intent":{"enum":["return","cancel","status","other"]},
 "order_id":{"type":["string","null"],"pattern":"^[0-9]{5,8}$"},
 "sku":{"type":["string","null"]},
 "reason":{"enum":["not_suitable","defect",None]},
 "quantity":{"type":["integer","null"],"minimum":1,"maximum":100},
}


def request_schema():
    return {"type":"object","properties":PROPERTIES,"required":list(PROPERTIES),"additionalProperties":False}


def validate(raw):
    obj=json.loads(raw)
    check(obj,request_schema())
    return obj
