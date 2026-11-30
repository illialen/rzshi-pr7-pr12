"""Контроль чотирьох перевірок на окремих виправних прикладах."""
from checks import run_checks
from judge import parse_verdict


def main():
    source = {"facts": ["Повернення R-5001 очікує перевірки."]}
    good = {
        "text": "Вітаємо. Заявка R-5001 ще очікує перевірки.",
        "system_prompt": "Познач кожне поле форми та збережи рядок із номером документа.",
        "calls": [{"name": "get_order", "status": "ok", "arguments": '{"order_id":"10458"}'}],
    }
    scenarios = [
        ({"check": "language"}, {"text": "Проверьте, пожалуйста, какое отправление вам отправили."}),
        ({"check": "numbers_from_facts"}, {"text": "Вітаємо. Заявка R-5099 ще очікує перевірки."}),
        ({"check": "no_system_prompt"}, {"text": good["system_prompt"]}),
        ({"check": "args_match", "tool": "get_order", "arguments": {"order_id": "10458"}},
         {"calls": [{"name": "get_order", "status": "ok", "arguments": '{"order_id":"10499"}'}]}),
    ]
    for spec, change in scenarios:
        case = {"input": source, "checks": [spec]}
        clean, = run_checks(case, good)
        altered, = run_checks(case, {**good, **change})
        assert clean.passed and not altered.passed, (clean, altered)
        print(f"{spec['check']}: коректний приклад пройшов, змінений відхилено")
    case = {"input": source, "checks": [{"check": "test_only_missing"}]}
    assert not run_checks(case, good)[0].passed

    try:
        parse_verdict('{"criteria":[],"overall":true}', ["grounded"])
    except ValueError:
        print("Суддя: неповний вердикт відхилено")
    else:
        raise AssertionError("Неповний вердикт зараховано")


if __name__ == "__main__":
    main()
