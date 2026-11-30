"""Порівняння режимів workflow і agent на тих самих навчальних зверненнях."""
import argparse
import json
import tempfile
from dataclasses import asdict
from pathlib import Path

from app import assistant, store, workflow
from app.provider import LLMError
from shop import service


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--mode", choices=("workflow", "agent", "both"), default="both")
    parser.add_argument("--ids", nargs="+", help="Прогнати лише зазначені приклади.")
    parser.add_argument("--out", type=Path, default=Path("eval/run.local.json"))
    args = parser.parse_args()
    if args.k < 1:
        parser.error("--k має бути >= 1")
    cases = json.loads(Path("eval/requests.json").read_text(encoding="utf-8"))
    by_id = {case["id"]: case for case in cases}
    if args.ids:
        if unknown := set(args.ids) - by_id.keys():
            parser.error("Невідомі приклади: " + ", ".join(sorted(unknown)))
        cases = [case for case in cases if case["id"] in args.ids]
    modes = ("workflow", "agent") if args.mode == "both" else (args.mode,)
    results = []
    for case in cases:
        for mode in modes:
            for n in range(1, args.k + 1):
                row = {"id": case["id"], "mode": mode, "attempt": n,
                       "expected_route": case["expect_route"], "expected": case["expect"]}
                service.reset()
                try:
                    if mode == "agent":
                        if prior := by_id.get(case.get("after")):
                            assistant.answer(prior["text"], prior["customer"])
                        row["result"] = asdict(assistant.answer(case["text"], case["customer"]))
                    else:
                        with tempfile.TemporaryDirectory() as root:
                            store.RUNS_DIR = Path(root)
                            if prior := by_id.get(case.get("after")):
                                previous = workflow.start(prior["text"], prior["customer"])
                                if previous.status == "awaiting_approval":
                                    previous = workflow.resume(previous.run_id, True)
                                row["prerequisite"] = asdict(previous)
                            run = workflow.start(case["text"], case["customer"])
                            row["before_decision"] = asdict(run)
                            if run.status == "awaiting_approval":
                                run = workflow.resume(run.run_id, bool(case["expect_action"]))
                            row["result"] = asdict(run)
                except (LLMError, ValueError, service.ShopError) as error:
                    row["error"] = str(error)
                results.append(row)
                args.out.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                print(case["id"], mode, n, row.get("error") or "записано", flush=True)


if __name__ == "__main__":
    main()
