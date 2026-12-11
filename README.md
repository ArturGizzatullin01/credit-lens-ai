# CreditLens AI — Помощник кредитного аналитика (Чекпоинт 2: Рабочий пайплайн)

Учебный проект ИТМО. Система принимает **ИНН заёмщика** и **документы компании** (бухгалтерская отчётность БФО в PDF/тексте, судебные акты), собирает данные из открытых государственных источников (**ЕГРЮЛ**, **ГИР БО ФНС**), извлекает показатели через LLM с **циклом самопроверки (Verifier Loop)**, сверяет данные с реестром, выявляет маркеры риска и формирует **проверяемый черновик кредитного заключения** с точными ссылками на страницы и хеши документов. В конце **финальный контролёр результата** проверяет черновик целиком и при необходимости перезапускает шаги пайплайна. Каждый прогон считает **затраты: токены LLM и время исполнения**.

> **Границы прототипа:** Кредитное решение остаётся за аналитиком; скоринг и расчёт лимита в прототип не входят. Используются только публичные и синтетические данные (без клиентских ПДн и платных API-ключей).

---

## Быстрый старт (без внешних Python-зависимостей и платных ключей)

Требования: **Python 3.11+** и системный `pdftotext` (Poppler, для чтения PDF). Все ответы LLM (`qwen3:30b-a3b`) по валидационному набору закэшированы в `data/validation/llm_cache/`, поэтому проверяющий может воспроизвести все прогоны, тесты и веб-интерфейс локально и офлайн за 1–2 секунды.

### 1. Запуск автотестов
```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

### 2. Воспроизведение валидации и расчёт метрик (12 досье)
```bash
# Офлайн-прогон по сохранённым выгрузкам и кэшу ответов LLM (Qwen3-30B-A3B):
python3 scripts/run_validation.py --modes deterministic llm hybrid --cache-only

# Живой прогон на локальном/удалённом сервере Ollama (по умолчанию CREDITLENS_OLLAMA_URL=http://127.0.0.1:11434, CREDITLENS_NUM_CTX=16384):
python3 scripts/run_validation.py --modes llm hybrid

# Аудит-трейс живых вызовов LLM пишется в ~/.cache/creditlens/llm_usage_trace.jsonl (или CREDITLENS_LLM_TRACE_PATH).

# Живой прогон на локальной модели с отдельными папками результатов:
ollama pull qwen3:4b
python3 scripts/run_validation.py --modes llm hybrid --model qwen3:4b --llm-url http://localhost:11434 --suffix _qwen3-4b

# OpenAI-совместимый сервер (vLLM, LM Studio, OpenRouter):
CREDITLENS_LLM_API_KEY=... python3 scripts/run_validation.py --modes llm --provider openai --llm-url https://host --model <имя> --suffix _<имя>
```
Отчёт `data/validation/metrics_report_<режим><суффикс>.json` содержит метрики качества и блок `efficiency`: токены на досье (среднее, медиана, p95), доля токенов на повторы циклов проверки, время LLM и всего прогона, вердикты финального контролёра.

### 3. Сквозной запуск пайплайна по одному досье (CLI)
```bash
# На предсобранном досье (например, ООО «ЦЭК» ИНН 7714426397 или кейс расхождения d09):
python3 -m creditlens.pipeline --dossier data/dossiers/d01_cek --mode llm --cache-dir data/validation/llm_cache --cache-only

# С живой онлайн-выгрузкой ЕГРЮЛ и ГИР БО в новую папку:
python3 -m creditlens.pipeline --dossier /tmp/new_dossier --online-inn 7714426397 --mode deterministic
```
В конце вывода — строка затрат: число вызовов LLM, токены (вход/выход) и время прогона.

### 4. Запуск веб-интерфейса аналитика (прототип UI)
```bash
python3 -m creditlens.web_ui --port 8765
# Откройте в браузере: http://127.0.0.1:8765
```

### 5. Пересчёт токенов для старого кэша
Кэш ЧП2 (Qwen3-30B-A3B) не хранил число токенов. У моделей Qwen3 общий токенизатор, поэтому точные числа можно получить у любой локальной модели семейства:
```bash
python3 scripts/recount_cached_tokens.py --model qwen3:30b-a3b --tokenizer-model qwen3:4b --llm-url http://localhost:11434
```
Новые живые вызовы сохраняют токены и время в кэш сами, пересчёт для них не нужен.

---

## Структура репозитория

```text
credit-lens-ai/
├── creditlens/                  # Основной пакет пайплайна
│   ├── contracts.py             # Схемы фактов, статусов источников, нормализация единиц к рублям
│   ├── ingest.py                # Онлайн-загрузчик ЕГРЮЛ / ГИР БО и офлайн-реестр статусов источников
│   ├── preprocess.py            # Постраничное чтение PDF (Poppler), парсеры ЕГРЮЛ PDF, ГИР БО JSON и БФО
│   ├── llm_extract.py           # Извлечение показателей БФО и параметров судебных актов через LLM + кэш
│   ├── verifier.py              # Внутренний цикл самопроверки (Verifier Loop) и генератор черновика (Markdown)
│   ├── review.py                # Финальный контролёр результата: проверки целиком, перезапуск шагов, эскалации
│   ├── telemetry.py             # Учёт затрат: токены LLM, время этапов и вызовов
│   ├── metrics.py               # Метрики качества главы 4 и блок затрат (efficiency)
│   ├── reconcile.py             # Сверка документ vs ГИР БО и детерминированные правила риска
│   ├── pipeline.py              # CLI и оркестратор сквозного конвейера (llm / deterministic / hybrid)
│   └── web_ui.py                # Веб-интерфейс рабочего места кредитного аналитика
├── data/
│   ├── dossiers/                # 12 досье валидационного набора (8 реальных компаний + 4 синтетических стресс-кейса)
│   └── validation/              # Эталонная разметка ground_truth.json, кэш LLM и отчёты метрик metrics_report_*.json
├── scripts/
│   ├── fetch_batch_public.py    # Пакетная выгрузка реальных компаний из ГИР БО и ЕГРЮЛ
│   ├── build_validation_dataset.py # Сборка 12 досье и эталонной разметки ground_truth.json
│   ├── run_validation.py        # Прогон всех режимов, метрики качества и затрат, сгенерированные заключения
│   ├── recount_cached_tokens.py # Точный пересчёт токенов для старых ответов в кэше
│   ├── build_cp2_pptx.py, md_to_docx.py # Сборка презентации и отчёта ЧП2
├── tests/
│   ├── test_pipeline.py         # Регрессионные и интеграционные тесты (контракты, парсеры, Verifier Loop, UI)
│   └── test_review_and_telemetry.py # Финальный контролёр, перезапуск шагов, учёт токенов и времени
└── docs/
    ├── checkpoint-1/            # Архитектура ЧП1 (C4 Context)
    └── checkpoint-2/report.md   # Отчёт к Чекпоинту 2 (C4 Containers, метрики, затраты, ограничения)
```

---

## Архитектура пайплайна (C4 — Containers)

```mermaid
flowchart TB
    Analyst["Кредитный аналитик"]

    subgraph CreditLens["Система CreditLens AI (MVP Чекпоинт 2)"]
        UI["Web UI & CLI\n(creditlens.web_ui / pipeline.py)\nВвод ИНН и файлов, сверка, черновик, затраты"]
        Orchestrator["Pipeline Orchestrator\n(creditlens.pipeline)\nПорядок шагов, артефакты, перезапуск по решению контролёра"]
        Ingest["Source Ingestion & Status Tracker\n(creditlens.ingest)\nfound / not_found / unavailable / needs_review"]
        Preprocess["Document Preprocessor & Parsers\n(creditlens.preprocess)\npdftotext, ЕГРЮЛ PDF, ГИР БО JSON, страничный дайджест"]
        Extractor["LLM & Deterministic Extractors\n(creditlens.llm_extract)\nСтроки БФО и роли в судах со ссылками #page=N"]
        Verifier["Extraction Verifier\n(creditlens.verifier)\nВнутренний цикл: ИНН аудитора, код на странице, пропуски"]
        Reconcile["Reconciliation & Risk Engine\n(creditlens.reconcile)\nРубли, сверка с ГИР БО, правила риска"]
        Memo["Memo Renderer\n(creditlens.verifier)\nЧерновик со ссылками"]
        Reviewer["Result Reviewer\n(creditlens.review)\nВнешний цикл: проверка результата целиком"]
        Telemetry["Telemetry\n(creditlens.telemetry)\nТокены и время этапов"]
        Storage[("Artifact & Cache Store\n(data/dossiers, llm_cache)\nPDF, JSON, SHA-256, кэш с затратами, отчёты")]
    end

    FNS["Открытые сервисы ФНС\n(egrul.nalog.ru, bo.nalog.gov.ru)"]
    ExtReg["Контуры расширения\n(КАД, ФССП, Федресурс, ФНП)"]
    LLMHost["LLM Inference API\n(Ollama / OpenAI-совместимый)"]

    Analyst -->|"ИНН + PDF/текст досье"| UI
    UI --> Orchestrator
    Orchestrator --> Ingest
    Ingest -->|"HTTPS (экспериментальный контур)"| FNS
    Ingest -.->|"Статус unavailable / ручные акты"| ExtReg
    Ingest --> Storage
    Orchestrator --> Preprocess
    Orchestrator --> Extractor
    Extractor <-->|"JSON Schema (temp=0)"| LLMHost
    Extractor --> Verifier
    Verifier -->|"Замечание, попытка 2"| Extractor
    Orchestrator --> Reconcile --> Memo --> Reviewer
    Reviewer -->|"rerun: перезапуск шага с замечанием"| Extractor
    Reviewer -->|"escalate: вопрос аналитику"| UI
    Extractor -.-> Telemetry
    Orchestrator -.-> Telemetry
    Telemetry --> Storage
```
