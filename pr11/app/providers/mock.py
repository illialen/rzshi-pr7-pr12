"""Підставний провайдер: поводиться як справжній, але без мережі й
ключа — і збоїть тоді, коли ви просите.

Навіщо він потрібен:

* застосунок запускається й демонструється без ключа і без доступу до
  провайдера — у поїзді, на захисті, в автоматичних тестах;
* збої відтворюються на вимогу. Дочекатися справжнього 429 чи обриву
  посеред streaming можна довго; тут вони стаються за налаштуванням;
* безкоштовний ліміт ключа не витрачається на перевірку кнопок.

Поводитися він має так само, як справжній: ті самі `Result`, `Chunk`,
`ProviderError`; фрагменти — із затримкою, а не всі одразу, інакше
сторінка не покаже, як виглядає streaming. Текст відповіді не мусить
бути розумним — досить правдоподібного: у `samples/requests.json` для
кожного звернення є `reply_example`, а яке саме звернення зараз
обробляється, видно з `Request.metadata`.

Клас нижче — заготовка. Рішення з розділу 2 практичної роботи:

* звідки текст: `reply_example` за `metadata["request_id"]`, щось
  складене з останнього повідомлення користувача чи сталий рядок — і
  що робити, коли звернення невідоме;
* як відтворити кожен вид збою з `MOCK_FAILURE_KIND`: `timeout` —
  мовчати довше за таймаут чи одразу підняти `ProviderError("timeout")`?
  Перше чесніше, бо перевіряє ваш таймаут, а не лише обробку помилки;
  `rate_limit` — з яким `retry_after`; `mid_stream` — обрив після
  кількох фрагментів, коли частину тексту вже показано;
* випадковість: `MOCK_FAILURE_RATE=0.3` дає різні прогони — зручно для
  демонстрації, незручно для тестів. Чи потрібен спосіб зробити збій
  детермінованим (наприклад, через `metadata`);
* чи має підставний провайдер поважати скасування: якщо споживач
  перестав читати фрагменти, затримки мають припинитися.

Значення нижче читаються з `.env`; їхній зміст описано в
`.env.example`.
"""

import os
from typing import Iterator

from dotenv import load_dotenv

from .base import Chunk, ProviderError, Request, Result

load_dotenv()

FIRST_DELAY_MS = int(os.getenv("MOCK_FIRST_DELAY_MS", "600"))
DELAY_MS = int(os.getenv("MOCK_DELAY_MS", "40"))
FAILURE_RATE = float(os.getenv("MOCK_FAILURE_RATE", "0"))
FAILURE_KIND = os.getenv("MOCK_FAILURE_KIND", "unavailable")


import random
from time import sleep
from .. import samples


class MockProvider:
    name = "mock"
    model = "mock-1"

    def complete(self,request):
        return Result("".join(chunk.text for chunk in self.stream(request)),self.name,self.model)

    def stream(self,request):
        sample=samples.get(request.metadata.get("request_id"))
        text=request.metadata.get("mock_reply") or (sample or {}).get("reply_example") or "Дякуємо за звернення. Передаємо його оператору."
        failure=request.metadata.get("mock_failure") or (FAILURE_KIND if random.random()<FAILURE_RATE else None)
        sleep(max(0,FIRST_DELAY_MS)/1000)
        if failure=="timeout":
            sleep(float(os.getenv("LLM_TIMEOUT","20"))+.2)
        elif failure and failure!="mid_stream":
            raise ProviderError(failure,"Демонстраційний збій.",
                retryable=failure in {"rate_limit","timeout","unavailable"},retry_after=.2 if failure=="rate_limit" else None)
        for offset in range(0,len(text),24):
            if failure=="mid_stream" and offset>=48:
                raise ProviderError("unavailable","Потік обірвався.",retryable=True)
            sleep(max(0,DELAY_MS)/1000)
            yield Chunk(text[offset:offset+24])
        yield Chunk("",finish_reason="stop")
