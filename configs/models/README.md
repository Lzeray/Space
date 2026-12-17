# configs/models · режимы шлюза

| Конфиг | Режим | Пакет | Назначение |
|---|---|---|---|
| `gateway_test.json` | `test` | `opaque_v1` | Автономное демо и тесты: loopback-приёмник возвращает утверждённый фикстур, ключ не нужен |
| `gateway_live.json` | `live` | `extended_chat` | Agnes AI (`https://apihub.agnes-ai.com/v1/chat/completions`, `AGNES_API_KEY`), 2 фиксированных запроса на ход |
| `gateway_gemma_schema.json` | `live` | `gemma_schema` | Gemma 4 31B через External API, `PROVIDER_API_KEY`, туннель `127.0.0.1:19443` |
| `gateway_gpu.json` | `gpu` | `compact_gpu_v2` | Qwen3 4B через Ollama (`127.0.0.1:19434/api/chat`), 1 компактный запрос на ход |
| `gateway_full.json` | `gpu` | `extended_gpu` | Qwen3 4B через Ollama, 2 расширенных запроса на ход |

Поля конфига: `mode` (`test|gpu|live`), `package_id`, `method` (только POST),
`url`, несекретные `headers`, `auth_env` (имя переменной с ключом), `model_slug`
(имя папки журнала), таймауты, `packages_dir`, `logs_dir`. `live` требует
HTTPS; `test`/`gpu` — loopback HTTP. Подробная инструкция и подключение
своего провайдера: [docs/API_SETUP.md](../../docs/API_SETUP.md).
