"""Порівняння OCR на розмічених навчальних рахунках."""
import argparse
import copy
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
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


def summarize(rows):
    critical = {".number", ".date", ".buyer.code", ".supplier.code", ".supplier.iban", ".total"}
    for side in sorted({row["side"] for row in rows}):
        size_rows = [row for row in rows if row["side"] == side]
        for folder in dict.fromkeys(row["file"].split("/")[0] for row in size_rows):
            batch = [row for row in size_rows if row["file"].startswith(folder + "/")]
            decisions = Counter(row.get("decision", f"http_{row.get('status')}") for row in batch)
            exact = sum(row.get("decision") == row["expected_decision"] for row in batch)
            fields = Counter(state for row in batch for state in row.get("field_results", {}).values())
            critical_fields = Counter(state for row in batch
                                      for path, state in row.get("field_results", {}).items() if path in critical)
            silent = sum(len(row.get("silent_errors", [])) for row in batch)
            print(f"{side} {folder}: рішення {exact}/{len(batch)} {dict(decisions)}, "
                  f"поля {dict(fields)}, критичні {dict(critical_fields)}, тихі помилки {silent}")


def evaluate_sample(file, expected, side):
    row = {"file": file, "side": side, "expected_decision": expected["expected_decision"],
           "model": os.getenv("LLM_MODEL")}
    try:
        result = extraction.process((samples / file).read_bytes())
        known = fields(expected["fields"])
        fields_report = compare_fields(fields(result.document), known)
        row.update(decision=result.decision, usage=result.usage, elapsed=result.elapsed,
                   image=result.image, model=result.model, field_results=fields_report,
                   mismatches=[path for path, state in fields_report.items() if state != "correct"],
                   fields_checked=len(known), issues=[issue.rule for issue in result.issues])
        row["silent_errors"] = row["mismatches"] if result.decision == "auto" else []
    except (llm.LLMError, ImageError) as exc:
        row.update(status=exc.status, error=str(exc))
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules-only", action="store_true", help="Перевірити чисту розмітку без моделі.")
    parser.add_argument("--side", nargs="+", type=int, default=[1600, 900])
    parser.add_argument("--files", nargs="+", help="Шляхи до вибраних файлів відносно samples.")
    parser.add_argument("--out", type=Path, default=samples/"results.json")
    parser.add_argument("--summary", type=Path, help="Підсумувати збережений JSON без викликів моделі.")
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers має бути ≥ 1")
    if args.summary:
        summarize(json.loads(args.summary.read_text(encoding="utf-8")))
        return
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
    phone_samples = ("own/phone-02-public.jpg", "own/phone-02.jpg")
    for phone_name in phone_samples:
        if (samples / phone_name).is_file() and (not args.files or phone_name in args.files):
            truth[phone_name] = copy.deepcopy(truth["clean/rahunok-02.png"])
            if not args.files:
                break
    files = args.files or list(truth)
    if unknown := set(files) - truth.keys():
        parser.error("Немає розмічених зразків: " + ", ".join(sorted(unknown)))
    rows = []
    for side in args.side:
        os.environ["IMAGE_MAX_SIDE"] = str(side)
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            batch = pool.map(lambda file: evaluate_sample(file, truth[file], side), files)
            for row in batch:
                rows.append(row)
                temporary = args.out.with_suffix(".tmp")
                temporary.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                temporary.replace(args.out)
                print(row["file"], side, row.get("decision", row.get("status")), flush=True)
    summarize(rows)

if __name__=="__main__":
    main()
