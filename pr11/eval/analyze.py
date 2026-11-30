"""Аналіз журналу: повільні, невдалі й повторні виклики, витрати, кеш.

Запуск із папки pr11:

    python eval/analyze.py                       # logs/app.jsonl, усі розділи
    python eval/analyze.py logs/app.jsonl --since 2026-10-23 --section slow

Читання файлу, відбір за датою і допоміжні функції готові. Розділи
звіту — заготовки: поля, за якими вони працюють, — ваші, бо назви
подій і полів ви обрали, коли писали записи в шлюзі й фонових задачах.
`summary` працює на будь-якому журналі й показує, що в ньому взагалі є.

Орієнтир для кожного розділу — питання, на яке він відповідає; воно в
докстрінгу. Відповідь — числа й кілька рядків журналу, а не переказ.
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path


def load(path: Path, since: str | None = None) -> list[dict]:
    """Прочитати JSON lines. Рядки, які не розбираються, рахуються й
    пропускаються; `since` — дата або час у форматі ISO, від якого брати
    записи (порівнюється з полем `ts` як рядок)."""
    records: list[dict] = []
    broken = 0
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                broken += 1
                continue
            if since and str(record.get("ts", "")) < since:
                continue
            records.append(record)
    if broken:
        print(f"(пропущено рядків, що не розбираються: {broken})", file=sys.stderr)
    return records


def percentile(values: list[float], p: float) -> float | None:
    """p-й процентиль (0 ≤ p ≤ 1) за найближчим рангом; `None` для
    порожнього списку."""
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * p)))
    return ordered[index]


def group(records: list[dict], key: str) -> dict:
    """Згрупувати записи за значенням поля."""
    groups: dict = defaultdict(list)
    for record in records:
        groups[record.get(key)].append(record)
    return groups


def summary(records: list[dict]) -> None:
    """Що взагалі є в журналі: скільки записів, за який час, яких подій і
    рівнів скільки. Працює на будь-якому журналі."""
    if not records:
        print("записів немає")
        return
    stamps = [r.get("ts", "") for r in records]
    print(f"записів: {len(records)}; від {min(stamps)} до {max(stamps)}")
    print("рівні:", dict(Counter(r.get("level") for r in records)))
    print("події:")
    for event, count in Counter(r.get("event") for r in records).most_common():
        print(f"  {count:>6}  {event}")


def slow(records: list[dict]) -> None:
    """Які виклики найповільніші й що таке «повільно» в цих числах?

    Розподіл тривалості звертань до провайдера (медіана, p95, максимум),
    а не середнє; десятка найдовших із ідентифікаторами, провайдером,
    моделлю, спробою; де пройшов час — у черзі, до першого фрагмента чи
    в генерації; розріз за провайдером і годиною.
    """
    calls = [r for r in records if r.get("event") == "provider_attempt"]
    for provider, rows in group(calls, "provider").items():
        times = [r["total_s"] for r in rows if isinstance(r.get("total_s"), (int, float))]
        first = [r["first_token_s"] for r in rows if isinstance(r.get("first_token_s"), (int, float))]
        if times:
            print(f"{provider}: n={len(times)} p50={percentile(times, .5):.3f} с, "
                  f"p95={percentile(times, .95):.3f} с, max={max(times):.3f} с, перший фрагмент p50={percentile(first,.5)}")
    for row in sorted(calls, key=lambda x: x.get("total_s") or 0, reverse=True)[:10]:
        print(row.get("ts"), row.get("request_id"), row.get("provider"), row.get("model"),
              row.get("attempt"), row.get("total_s"), row.get("first_token_s"))


def failed(records: list[dict]) -> None:
    """Що й чому не вдалося?

    Невдалі спроби за видом збою; остаточні збої чернеток; частка
    чернеток із невдалою першою спробою, які все ж завершилися успіхом
    (чи окупилися повтори); вартість спроб, які нічого не дали.
    """
    calls = [r for r in records if r.get("event") == "provider_attempt"]
    errors = [r for r in calls if r.get("status") == "error"]
    outcomes = {r.get("draft_id"): r.get("status") for r in records if r.get("event") == "draft_terminal"}
    first = {r.get("draft_id") for r in errors if r.get("attempt") == 1}
    recovered = sum(outcomes.get(draft) == "done" for draft in first)
    print("спроби зі збоєм:", dict(Counter(r.get("error_kind") for r in errors)))
    print("результати чернеток:", dict(Counter(outcomes.values())))
    print(f"відновлено після першого збою: {recovered}/{len(first)}")
    print(f"витрати на невдалі спроби: ${sum(r.get('cost_usd') or 0 for r in errors):.6f}")


def repeated(records: list[dict]) -> None:
    """Що ми робили двічі?

    Той самий ключ кешу кілька разів за короткий час (кандидати на кеш
    і питання «чому»); чернетки з кількома спробами (повтори шлюзу);
    клієнти з серіями замовлень за хвилину.
    """
    lookups = [r for r in records if r.get("event") == "cache"]
    attempts = [r for r in records if r.get("event") == "provider_attempt"]
    print("повтори ключів кешу:", [(key, n) for key, n in Counter(r.get("cache_key") for r in lookups).most_common(10) if n > 1])
    print("повтори спроб у чернетках:", {key: len(rows) for key, rows in group(attempts, "draft_id").items() if len(rows) > 1})
    by_minute = Counter((r.get("client"), r.get("ts", "")[:16]) for r in lookups)
    print("серії клієнтів за хвилину:", [(key, n) for key, n in by_minute.most_common(10) if n > 1])


def spend(records: list[dict]) -> None:
    """Скільки це коштувало?

    Вартість і токени за день, за модель, за клієнта; середня вартість
    чернетки; частка вартості, яка припала на спроби зі збоєм і на
    запасний варіант; скільки записів без вартості або з оцінкою.
    """
    calls = [{**r, "day": r.get("ts", "")[:10]} for r in records if r.get("event") == "provider_attempt"]
    for field in ("day", "model", "client"):
        for key, rows in group(calls, field).items():
            tokens = sum(sum((r.get("usage") or {}).get(k) or 0 for k in ("prompt_tokens", "completion_tokens")) for r in rows)
            print(f"{field}={key}: {tokens} токенів, ${sum(r.get('cost_usd') or 0 for r in rows):.6f}")
    for label, rows in (("усі", calls), ("зі збоєм", [r for r in calls if r.get("status") == "error"]),
                        ("запасні", [r for r in calls if r.get("fallback")])):
        print(f"{label}: ${sum(r.get('cost_usd') or 0 for r in rows):.6f}")
    print("оцінено:", sum(bool(r.get("estimated")) for r in calls),
          "без ціни:", sum(r.get("cost_usd") is None for r in calls))


def cache_report(records: list[dict]) -> None:
    """Що дав кеш?

    Влучання, промахи, обходи (`fresh`) і частка влучань; скільки
    звертань до провайдера й грошей заощаджено; які звернення
    повторювалися найчастіше.
    """
    rows = [r for r in records if r.get("event") == "cache"]
    hits = [r for r in rows if r.get("cache_hit")]
    fresh = sum(bool(r.get("fresh")) for r in rows)
    hit_rate = len(hits) / (len(rows) - fresh) if len(rows) > fresh else 0
    print(f"влучання: {len(hits)}; промахи: {len(rows)-len(hits)-fresh}; обхід: {fresh}; частка: {hit_rate:.1%}")
    print(f"викликів уникнуто: {len(hits)}, оцінка економії: ${sum(r.get('avoided_cost_usd') or 0 for r in hits):.6f}")
    print("найчастіші ключі:", Counter(r.get("cache_key") for r in rows).most_common(5))


SECTIONS = {
    "summary": summary,
    "slow": slow,
    "failed": failed,
    "repeated": repeated,
    "spend": spend,
    "cache": cache_report,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("log", nargs="?", default="logs/app.jsonl")
    parser.add_argument("--since", help="брати записи від цієї дати/часу (ISO), наприклад 2026-10-23")
    parser.add_argument("--section", choices=["all", *SECTIONS], default="all")
    args = parser.parse_args()

    path = Path(args.log)
    if not path.exists():
        print(f"журналу немає: {path}", file=sys.stderr)
        return 1
    records = load(path, args.since)

    names = list(SECTIONS) if args.section == "all" else [args.section]
    for name in names:
        print(f"\n=== {name}")
        try:
            SECTIONS[name](records)
        except NotImplementedError as exc:
            print(f"(заготовка: {exc})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
