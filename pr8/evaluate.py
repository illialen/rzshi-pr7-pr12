"""Прогін питань магазину зі скиданням стану перед кожним прикладом."""
import argparse
import json
from dataclasses import asdict
from pathlib import Path

from app import assistant
from app.provider import LLMError
from shop import service


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("eval/run.local.json"))
    args = parser.parse_args()
    questions = json.loads(Path("eval/questions.json").read_text(encoding="utf-8"))
    results = []
    for case in questions:
        service.reset()
        row = {"id": case["id"], "expected": case["expect"]}
        try:
            result = assistant.answer(case["question"], case["customer"])
            row["result"] = asdict(result)
            row["executed"] = [call.name for call in result.calls if call.status == "ok"]
        except (LLMError, ValueError) as error:
            row["error"] = str(error)
        results.append(row)
        args.out.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(case["id"], row.get("executed", row.get("error")), flush=True)


if __name__ == "__main__":
    main()
