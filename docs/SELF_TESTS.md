# Собственные тесты команды и расширенные проверки

Это отдельный документ о **наших** проверках и отложенных вопросах. В корневом
README оставлены только результаты на 6 открытых вопросах, которые дали
организаторы (`examples.json`). Скрытые вопросы жюри в наших тестах не
участвовали.

## Расширенные прогоны

- Отложенная выборка команды (200 вопросов с независимыми SQL-эталонами и
  ожидаемыми отказами): 197/200 на повторе сохранённого ответа Qwen; 177/180
  содержательных ответов и 20/20 безопасных отказов. Три расхождения связаны с
  объединением дублей карточек клиентов.
- Разработческий набор (300 вопросов): 299/300 на повторе Qwen.
- Gemma 4 31B (External API): 23/23 на открытых и дополнительных сценариях
  (6 открытых + 17 дополнительных); один живой цикл из двух запросов, 38,855 с,
  вход 1 451 токен, выход 1 630 токенов. Подробности:
  [benchmarks/reports/gemma-008.md](../benchmarks/reports/gemma-008.md).
- Qwen3 4B через Ollama/GPU: живая генерация на каждый открытый вопрос — 6/6;
  на отложенной выборке команды — 197/200 на сохранённом ответе; медиана живого
  цикла 29,66 с в полном режиме. Подробности:
  [benchmarks/reports/verification-007.md](../benchmarks/reports/verification-007.md).
- Сканер проверил 12 285 чувствительных значений из базы и не нашёл совпадений
  в исходящих запросах этих прогонов. Это не отменяет ограничений: проверка не
  доказывает отсутствие всех производных значений и косвенных признаков.
- Синтетические контроли (`src/benchmarks/controls.py`) и тесты в `tests/`
  проверяют неизменяемость серии запросов, отказ при сбое журнала/индекса,
  подмену плана, права и разбор свидетельств.

## Повтор без доступа к моделям

Подготовьте дополнительные примеры и скопируйте опубликованные журналы в
рабочий каталог свежего клона. Проверка сверяет сохранённые ответы с хешами
доставки.

```bash
python -m src.evaluation.make_holdout
mkdir -p logs/models
cp -rn artifacts/reports/models/. logs/models/
cp -n artifacts/reports/outbound-007.jsonl logs/models/qwen3-full/isolated-gpu-007.jsonl
cp -n artifacts/reports/delivery-007.jsonl logs/models/qwen3-full/isolated-gpu-007.delivery.jsonl
python -m src.benchmarks.gemma_eval gemma-20261215T165506Z-712f8b7c
python -m src.benchmarks.independent final --replay benchmarks/results/full-20261215T151450Z-6c0e8400-0.json
python -m src.benchmarks.leak_audit --run-id isolated-gpu-007
```

Для повторного запуска собственных тестов на фикстуре и синтетике:

```bash
python -m pytest -q -rs
python -m src.evaluation.make_holdout
python -m src.cli.main eval-holdout
```

## Где лежат результаты

- `benchmarks/results/` — структурированные метрики прогонов.
- `benchmarks/reports/verification-007.md` — независимая проверка Qwen/GPU,
  аудит и синтетические контроли.
- `benchmarks/reports/gemma-008.md` — короткий прогон Gemma 4 31B.
- `artifacts/reports/outbound-007.jsonl`, `delivery-007.jsonl` — опубликованные
  тела запросов и статусы доставки для повтора.
- `artifacts/reports/models/` — сохранённые журналы живых прогонов.

Команды настройки API и выбора модели — в
[docs/API_SETUP.md](API_SETUP.md).
