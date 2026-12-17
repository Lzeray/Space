# docs · документация проекта

- [ARCHITECTURE.md](ARCHITECTURE.md) — граница доверия, поток хода, DSL,
  проверки, журнал, изоляция и ограничения.
- [API_SETUP.md](API_SETUP.md) — как подключить облачный API: тестовый
  транспорт, Agnes AI, Gemma 4 31B (External API), Qwen3 4B (Ollama) и своего
  провайдера.
- [SELF_TESTS.md](SELF_TESTS.md) — собственные расширенные тесты команды,
  holdout, повторы, живые прогоны и ссылки на отчёты (не входит в результаты
  по 6 открытым вопросам в корневом README).
- [PRIVACY.md](PRIVACY.md) / [PRIVACY.html](PRIVACY.html) — одностраничное
  обоснование, что уходит в облако и почему; PDF-версия —
  `artifacts/reports/privacy.pdf`.
- [REQUIREMENTS.md](REQUIREMENTS.md) — соответствие требованиям кейса и
  проверкам.
- [EXPERIMENTS.md](EXPERIMENTS.md) — условия и метрики экспериментов.
- [PROGRESS.md](PROGRESS.md) — состояние работ и ограничения.
- [RESEARCH.md](RESEARCH.md) — разведка учебного набора и выбранных правил.
- [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) — исходный рабочий план и
  принятые решения.

Часть локальных рабочих документов (`EXPERIMENTS.md`, `PROGRESS.md`,
`IMPLEMENTATION_PLAN.md`, `REQUIREMENTS.md`, `RESEARCH.md`) исключена из Git
в `.gitignore` как рабочие заметки; в рабочем дереве они присутствуют.
