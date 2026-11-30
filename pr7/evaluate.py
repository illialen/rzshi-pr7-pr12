"""Порівняння OCR на розмічених навчальних рахунках."""
import argparse
import copy
import json
import os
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


def comparable(value):
    return " ".join(str(value).split()).casefold()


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
                row.update(decision=result.decision, usage=result.usage, elapsed=result.elapsed,
                           mismatches=[k for k,v in known.items() if comparable(v)!=comparable(seen.get(k))],
                           fields_checked=len(known), issues=[i.rule for i in result.issues])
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
