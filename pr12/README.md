# ПР12. Оцінювання функцій з мовними моделями

Конвеєр перевіряє чернетки з ПР11 та журнал викликів помічника з ПР8. Набір чернеток містить 30 прикладів чотирьох видів. Окремо є 4 відкладені приклади та 15 прикладів для помічника.

## Запуск

Із папки ПР12 встановіть залежності й запустіть CLI. Вебсервери для цього не потрібні.

```text
python -m pip install -r requirements.txt -r ../pr11/requirements.txt -r ../pr8/requirements.txt
python eval/run.py --target drafts --cases eval/cases/drafts.json --k 3 --no-judge --label mock
python eval/run.py --target agent --cases eval/cases/agent.json --no-judge
python eval/compare.py --help
python eval/agreement.py --help
```

Для оцінювання моделлю вкажіть `JUDGE_BASE_URL`, `JUDGE_API_KEY` та `JUDGE_MODEL` у локальному `.env`. Оберіть іншу модель, ніж генератор чернеток, і запустіть оцінювання без `--no-judge`. Для помічника вкажіть `LLM_BASE_URL`, `LLM_API_KEY` і `LLM_MODEL`.

[Протоколи прогонів](eval/runs/) та [висновки](eval/findings.md) містять виміри й межі перевірки.
