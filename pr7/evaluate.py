"""Порівняння OCR на розмічених навчальних рахунках."""
import argparse
import copy
import json
import os
from decimal import Decimal, InvalidOperation
from pathlib import Path
from PIL import Image, ImageEnhance
from app import extraction, llm
from app.images import ImageError

samples=Path(__file__).parent/"samples"


def fields(value, path=""):
    if isinstance(value,dict):
        return {key:item for k,v in value.items() for key,item in fields(v,f"{path}.{k}").items()}
    if isinstance(value,list):
        return {key:item for i,v in enumerate(value) for key,item in fields(v,f"{path}[{i}]").items()}
    return {path:value}


NUMERIC_FIELDS = {"quantity", "price", "amount", "total_without_vat", "vat", "total"}


def comparable(path, value):
    if path.rsplit(".", 1)[-1] in NUMERIC_FIELDS and value is not None:
        try:
            return Decimal(str(value).replace(",", "."))
        except InvalidOperation:
            pass
    return " ".join(str(value).split()).casefold()


def compare_fields(actual, expected):
    results = {}
    for path in sorted(actual.keys() | expected.keys()):
        value, reference = actual.get(path), expected.get(path)
        if comparable(path, value) == comparable(path, reference):
            results[path] = "correct"
        elif reference is None:
            results[path] = "invented"
        elif value is None:
            results[path] = "missing"
        else:
            results[path] = "wrong"
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules-only", action="store_true", help="Перевірити чисту розмітку без моделі.")
    parser.add_argument("--side", nargs="+", type=int, default=[1600, 900])
    parser.add_argument("--files", nargs="+", help="Шляхи до вибраних файлів відносно samples.")
    parser.add_argument("--out", type=Path, default=samples/"results.json")
    args = parser.parse_args()
    truth = json.loads((samples/"expected.json").read_text(encoding="utf-8"))
    if args.rules_only:
        for file, expected in truth.items():
            if not file.startswith("clean/"):
                continue
            document = expected["fields"]
            decision, _ = extraction.decide(document, extraction.check(document))
            print(file, decision, expected["expected_decision"])
            if decision != expected["expected_decision"]:
                raise SystemExit(1)
        return
    own=samples/"own"
    own.mkdir(exist_ok=True)
    for name,file in (("dark-01.jpg","rahunok-01.png"),("dark-05.jpg","rahunok-05.png")):
        with Image.open(samples/"clean"/file) as image:
            ImageEnhance.Brightness(image.convert("RGB")).enhance(.58).save(own/name)
        truth[f"own/{name}"]=copy.deepcopy(truth[f"clean/{file}"])
    if (own / "degraded-06.jpg").is_file():
        truth["own/degraded-06.jpg"] = copy.deepcopy(truth["clean/rahunok-06.png"])
    phone_name = "own/phone-02.jpg"
    if (samples / phone_name).is_file():
        truth[phone_name] = copy.deepcopy(truth["clean/rahunok-02.png"])
    rows=[]
    for side in args.side:
        os.environ["IMAGE_MAX_SIDE"]=str(side)
        for file,expected in truth.items():
            if args.files and file not in args.files:
                continue
            row={"file":file,"side":side,"expected_decision":expected["expected_decision"]}
            try:
                result=extraction.process((samples/file).read_bytes())
                seen=fields(result.document)
                known=fields(expected["fields"])
                fields_report = compare_fields(seen, known)
                row.update(decision=result.decision, usage=result.usage, elapsed=result.elapsed,
                                                      image=result.image, model=result.model,
                           field_results=fields_report,
                           mismatches=[path for path, state in fields_report.items() if state != "correct"],
                           fields_checked=len(known), issues=[i.rule for i in result.issues])
                row["silent_errors"] = row["mismatches"] if result.decision == "auto" else []
            except (llm.LLMError,ImageError) as exc:
                row.update(status=exc.status,error=str(exc))
            rows.append(row)
            path=args.out
            alt=path.with_suffix(".tmp")
            alt.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf-8")
            alt.replace(path)
            print(file,side,row.get("decision",row.get("status")),flush=True)

if __name__=="__main__":
    main()
