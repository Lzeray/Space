# Подключение облачной нейросети и API

Система поддерживает три варианта запуска:

| Режим | Конфиг | Что нужно | Когда использовать |
|---|---|---|---|
| `test` (по умолчанию) | `configs/models/gateway_test.json` | Только учебный набор | Демо без ключей и расходов: сохранённые программы подставляются локальным тестовым приёмником |
| `live` | `configs/models/gateway_live.json` | Ключ Agnes AI в переменной окружения | Обычные вопросы через облачный API |
| `gpu` | `configs/models/gateway_full.json`, `configs/models/gateway_gpu.json` | Ollama с Qwen3 4B на `127.0.0.1:19434` | Локальная генерация Qwen3 4B через Ollama |

Перед запуском активируйте окружение и задайте каталог с `company.sqlite` и
`examples.json`:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
export PRIVACY_DATA_DIR="/путь/к/uchebnye-dannye"
```

Ключи вводите в терминале; `.env` автоматически не загружается. Секреты
добавляются транспортом отдельно и никогда не записываются в журнал.

## 1. Проверка без облака (тестовый транспорт)

Ключ не нужен. Локальный стенд отправляет фиксированное публичное тело
`opaque_v1` (13 791 байт) на loopback-приёмник, который возвращает сохранённые
программы. В интерфейсе и логах такой режим явно помечается как тестовый.

```bash
python -m src.cli.main ask --show-request "У какой организации-покупателя самый крупный проведённый заказ и с кем там связываться?"
python -m src.cli.main serve --port 8080
```

## 2. Agnes AI (OpenAI-совместимый облачный API)

Используется готовый конфиг `configs/models/gateway_live.json`: пакет
`extended_chat`, два фиксированных запроса на ход, endpoint
`https://apihub.agnes-ai.com/v1/chat/completions`, модель указана в телах
пакетов (`agnes-2.0-flash`), авторизация берётся из `AGNES_API_KEY`.

Запуск веб-интерфейса с ключом без сохранения в истории команды:

```bash
(
  read -rsp 'AGNES_API_KEY: ' AGNES_API_KEY && echo
  export AGNES_API_KEY
  python -m src.cli.main --config configs/models/gateway_live.json serve --port 8080
)
```

Проверьте в строке запуска `"cloud_mode": "live"` и
`"package": "extended_chat"`. Откройте http://127.0.0.1:8080. На один вопрос
приходится два обращения к модели; провайдер может тарифицировать их. Журнал
появится в `logs/models/agnes-2.0-flash/`. Ключ проверяется при первом запросе.
Перед показом проверьте живой вызов на ограниченном числе вопросов и с учётом
бюджета.

Проверка из терминала:

```bash
(
  read -rsp 'AGNES_API_KEY: ' AGNES_API_KEY && echo
  export AGNES_API_KEY
  python -m src.cli.main --config configs/models/gateway_live.json ask "Какая выручка у ООО «Сосна и Сталь» за октябрь 2026 года?"
)
```

## 3. Qwen3 4B через Ollama

Нужна модель `qwen3:4b-instruct-2507-q4_K_M` и Ollama, доступный на
`http://127.0.0.1:19434/api/chat` (как указано в конфигах). Запуск локально:

```bash
# пример: Ollama слушает нужный порт; модель предварительно загружена
OLLAMA_HOST=127.0.0.1:19434 ollama serve
ollama pull qwen3:4b-instruct-2507-q4_K_M
```

Если Ollama работает на другом адресе или порту, измените `url` в своём
конфиге `gateway_gpu.json` / `gateway_full.json`.

Варианты конфигов:

- `configs/models/gateway_gpu.json` — пакет `compact_gpu_v2`, один фиксированный
  запрос на ход (компактный формат для небольших моделей).
- `configs/models/gateway_full.json` — пакет `extended_gpu`, два фиксированных
  запроса на ход (расширенный каталог операций).

Веб-интерфейс с Ollama:

```bash
python -m src.cli.main --config configs/models/gateway_full.json serve --port 8080
```

В Linux изолированный CLI отделяет процесс с доступом к базе от сетевого
шлюза через Unix-сокет (нужны разрешённые сетевые пространства имён или
libseccomp):

```bash
PRIVACY_CONFIG=configs/models/gateway_full.json scripts/run_isolated_cli.sh eval-examples
```

## 4. Как подключить своего провайдера или сменить модель

1. **Выберите/создайте пакет запросов.** Пакет лежит в
   `configs/models/packages/<package_id>/` и состоит из `manifest.json` и
   файлов тел запросов (`request_00.body`, при необходимости `request_01.body`).
   Тела — это фиксированные JSON-запросы к API (обычно
   `{"model": "...", "messages": [...], "temperature": ...}`); в них не должно
   быть вопросов сотрудников или данных компании. Модель и параметры
   генерации задаются именно в теле запроса.
2. **Обновите хеши.** В `manifest.json` для каждого файла указаны `file`,
   `sha256` и `content_type`. После изменения тела пересчитайте SHA-256:
   `python3 -c "import hashlib;print(hashlib.sha256(open('configs/models/packages/<id>/request_00.body','rb').read()).hexdigest())"`
   и впишите новое значение. Шлюз проверяет хеш перед каждой отправкой; при
   несовпадении отправка блокируется.
3. **Создайте конфиг шлюза** в `configs/models/`, например
   `gateway_my_provider.json`:

   ```json
   {
     "schema_version": 1,
     "mode": "live",
     "package_id": "my_package_id",
     "method": "POST",
     "url": "https://api.example.com/v1/chat/completions",
     "headers": {"Accept": "application/json"},
     "auth_env": "MY_PROVIDER_API_KEY",
     "model_slug": "my-model",
     "connect_timeout_seconds": 3.0,
     "read_timeout_seconds": 120.0,
     "max_response_bytes": 4194304,
     "packages_dir": "packages",
     "logs_dir": "../../logs"
   }
   ```

   Для `mode: "live"` обязателен HTTPS и имя переменной окружения с ключом
   (`auth_env`). Для локального HTTP (Ollama/тестовый приёмник) используйте
   `mode: "gpu"` или `"test"`; `test` также требует loopback URL. `POST` —
   единственный разрешённый метод. `Authorization` добавляется транспортом из
   переменной окружения и не попадает в журнал.
4. **Проверьте запуск и журнал.** `model_slug` определяет каталог журнала
   `logs/models/<model_slug>/`. Запустите один вопрос с `--show-request` или
   `serve`; убедитесь, что `cloud_mode` соответствует ожидаемому, а тело
   запроса совпадает с утверждённым пакетом. Для live-провайдера проверьте
   стоимость/лимиты: расширенные пакеты содержат два запроса на ход, а
   ответ модели должен пройти разбор JSON DSL и проверку прав/смысла.

## Важно о безопасности и стоимости

- В облако уходят только неизменяемые утверждённые тела пакетов; вопрос,
  аргументы, имена, телефоны, переписка и результаты остаются локально.
  Не добавляйте в тексты пакетов данные компании или примеры из базы.
- Любой живой вызов облачного API может тарифицироваться провайдером.
  Запускайте его только с выделенным бюджетом и сначала на ограниченном наборе
  вопросов. При отсутствии ключа/бюджета используйте явно помеченный `test`.
- Журналы (`logs/models/.../*.jsonl`) и отдельные статусы доставки
  (`*.delivery.jsonl`) — доказательство отправленного; не удаляйте их во время
  демонстрации. Проверить утечки можно командой:
  `python -m src.benchmarks.leak_audit --run-id <run_id>`.
- Подробности архитектуры и проверок: `docs/ARCHITECTURE.md`,
  `docs/PRIVACY.md`, `docs/SELF_TESTS.md`.
