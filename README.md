# CreditLens AI — Помощник кредитного аналитика

Учебный проект ИТМО. Система принимает **ИНН заёмщика** и **документы компании** (бухгалтерская отчётность БФО в PDF/тексте, судебные акты), собирает данные из открытых государственных источников (**ЕГРЮЛ**, **ГИР БО ФНС**), извлекает показатели через LLM с **циклом самопроверки (Verifier Loop)**, сверяет данные с реестром, выявляет маркеры риска и формирует **проверяемый черновик кредитного заключения** с точными ссылками на страницы и хеши документов. В конце **финальный контролёр результата** проверяет черновик целиком и при необходимости перезапускает шаги пайплайна. Каждый прогон считает **затраты: токены LLM и время исполнения**.

> **Границы прототипа:** Кредитное решение остаётся за аналитиком; скоринг и расчёт лимита в прототип не входят. Используются только публичные и синтетические данные (без клиентских ПДн и платных API-ключей).

---

## Два отчёта ГИР БО и проверка ссылок

[Результаты проверки и сценарий демонстрации](docs/checkpoint-3/validation.md). В веб-интерфейсе выберите **d06**, чтобы сравнить два отчёта, и **d09**, чтобы перейти из строки выручки к исходной странице 4. Для своего фрагмента укажите год, если он отличается от последнего в выгрузке. Веб-демо работает офлайн. Для нового ИНН без локальных данных укажите год вручную.

Поле `girbo_history` в JSON содержит версии и статусы двух публикаций, годовые факты и сопоставление за прошлый год. В `reconciliation` остаётся сверка предоставленного документа с колонками выбранного отчёта. Отсутствие годовой формы, пропуск строки и ноль учитываются раздельно.

## Демо ЧП3 без подключения к модели

Нужны Python 3.11+ и `pdftotext` из Poppler. В корне проекта выполните

```bash
python3 -m creditlens.web_ui --cp3
```

Откройте http://127.0.0.1:8765, выберите d06 и нажмите «Сформировать заключение». Для просмотра оригиналов по внешним ссылкам потребуется интернет. Вверху страницы показана сводка **LLM** на всех 12 досье. Выбор режима ниже относится к текущему досье.

```bash
python3 scripts/run_validation.py --cp3 --model qwen3:30b-a3b
python3 scripts/run_validation.py --cp3 --model qwen3.8:27b
python3 scripts/run_validation.py --cp3 --model qwen3:4b
```

Результаты сохраняются раздельно в `data/validation/checkpoint3/replay/{30b,27b,4b}/`. Для смены модели в интерфейсе запустите, например, `CREDITLENS_LLM_MODEL=qwen3:4b python3 -m creditlens.web_ui --cp3`. Используется формат ответов Ollama. Флаги `--cp3`, `--fresh`, `--cache-only` взаимоисключающие. Команды без `--cp3` ниже сохраняют прежнее поведение и путь к архиву ЧП2.

[Таблица замеров, разбор ошибок и данные ФНС](docs/checkpoint-3/replay.md)

## Быстрый старт (без внешних Python-зависимостей и платных ключей)

Требования: **Python 3.11+** и системный `pdftotext` (Poppler, для чтения PDF). Все ответы LLM (`qwen3:30b-a3b`) по валидационному набору закэшированы в `data/validation/llm_cache/`, поэтому проверяющий может воспроизвести все прогоны, тесты и веб-интерфейс локально без доступа к модели. Для старого ответа d09 при офлайн-воспроизведении восстанавливается номер исходной страницы. Поле legacy_page_map в трассировке показывает соответствие.

### 1. Запуск автотестов
```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

### 2. Воспроизведение валидации и расчёт метрик (12 досье)
```bash
# Офлайн-прогон по сохранённым выгрузкам и кэшу ответов LLM (Qwen3-30B-A3B):
python3 scripts/run_validation.py --modes deterministic llm hybrid --cache-only --output-dir /tmp/creditlens-replay

# Живой прогон на локальном/удалённом сервере Ollama (по умолчанию CREDITLENS_OLLAMA_URL=http://127.0.0.1:11434, CREDITLENS_NUM_CTX=16384):
python3 scripts/run_validation.py --modes llm hybrid --fresh --output-dir /tmp/creditlens-live

# Аудит-трейс живых вызовов LLM пишется в ~/.cache/creditlens/llm_usage_trace.jsonl (или CREDITLENS_LLM_TRACE_PATH).

# Живой прогон на локальной модели с отдельными папками результатов:
ollama pull qwen3:4b
python3 scripts/run_validation.py --modes llm hybrid --fresh --output-dir /tmp/creditlens-small --model qwen3:4b --llm-url http://localhost:11434 --suffix _qwen3-4b

# OpenAI-совместимый сервер (vLLM, LM Studio, OpenRouter):
CREDITLENS_LLM_API_KEY=... python3 scripts/run_validation.py --modes llm --fresh --output-dir /tmp/creditlens-openai --provider openai --llm-url https://host --model <имя> --suffix _<имя>
```
По умолчанию отчёт `data/validation/metrics_report_<режим><суффикс>.json` содержит метрики качества и блок `efficiency`: токены на досье (среднее, медиана, p95), доля токенов на повторы циклов проверки, время LLM и всего прогона, вердикты финального контролёра.

С флагом `--fresh` все обращения идут к модели без чтения и записи кэша. При `--cache-only` сетевые вызовы модели отключены. Без обоих флагов используются сохранённые ответы, а при их отсутствии вызывается модель. Параметр `--output-dir` задаёт папку для отчётов и подкаталога `runs/`. Встроенные в репозиторий отчёты ЧП2 остаются архивом.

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

Для проверки открытого локального веб-интерфейса в Chromium и WebKit доступен `node scripts/browser_smoke.cjs`. Для этого дополнительного теста нужны Node.js, Playwright и оба браузера. Адрес задаётся через `CREDITLENS_UI`, папка снимков — через `SCREEN_DIR`.

### Подготовка скана к ручной сверке

Дополнительно нужны Poppler (`pdfinfo`, `pdftoppm`) и Tesseract с языком `rus`. Для PDF до 15 листов выполните `python3 -m creditlens.ocr scan.pdf draft.txt`. Команда работает локально, сохраняет физические номера страниц и отказывается перезаписывать файл. Сопоставьте распознанный текст с оригиналом, включая разряды, знаки, годы и единицы. Вставьте проверенный текст в поле «Свой фрагмент документа». Ссылки в результате указывают на проверенный текст. Автоматического переноса значений OCR в досье нет.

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
