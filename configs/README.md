# configs · конфигурации шлюза и пакеты запросов

- [models/](models/README.md) — JSON-конфиги шлюза (`gateway_test.json`,
  `gateway_live.json`, `gateway_gpu.json`, `gateway_full.json`,
  `gateway_gemma_schema.json`) и каталог неизменяемых пакетов
  `models/packages/`.
- [models/packages/](models/packages/README.md) — утверждённые публичные тела
  запросов, манифесты с SHA-256 и тестовый ответ для `opaque_v1`.

Секретов в конфигах нет: имена переменных окружения (`AGNES_API_KEY`,
`PROVIDER_API_KEY`) только указывают, откуда транспорт возьмёт ключ. Как
выбрать/подключить API — [docs/API_SETUP.md](../docs/API_SETUP.md).
