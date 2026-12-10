# Черновик кредитного заключения: ИНН 7700000009 (ИНН 7700000009)

> **Дисклеймер:** Документ сформирован учебным пайплайном CreditLens AI. Все выводы содержат ссылки на первоисточники. Кредитное решение остаётся за аналитиком.

## 1. Регистрационный профиль (ЕГРЮЛ / ГИР БО)
- Регистрационный профиль из ЕГРЮЛ не загружен (`not_checked` / `unavailable`).

## 2. Статус проверки источников
| Источник | Статус | Артефакт / Детали |
|---|---|---|
| ГИР БО ФНС | `found` | girbo_bfo.json (`2ac58d103a…`) |
| ЕГРЮЛ ФНС | `not_checked` | — |
| КАД Арбитр | `unavailable` | Автопоиск закрыт антибот-защитой; используются приложенные акты |
| ФССП | `unavailable` | Публичный контур недоступен (HTTP 474); не означает отсутствие ИП |
| ЕФРСБ / Федресурс | `unavailable` | Требуется авторизация API (HTTP 401) |
| Реестр залогов ФНП | `unavailable` | Доступ ограничен (HTTP 403); не означает отсутствие залогов |

## 3. Финансовые показатели и сверка с ГИР БО ФНС
| Показатель (код) | Период | Документ заёмщика | ГИР БО ФНС | Разница | Статус | Ссылки |
|---|---:|---:|---:|---:|---|---|
| Выручка (`2110`) | 2025 | 50.000 млн ₽ | 48.000 млн ₽ | +2.000 млн ₽ | `mismatch` | [док](local://d09_synth_discrepancy/borrower_report.txt#page=3), [реестр](https://bo.nalog.gov.ru/organizations-card/9000009) |
| Выручка (`2110`) | 2024 | 41.000 млн ₽ | 41.000 млн ₽ | +0.000 млн ₽ | `match` | [док](local://d09_synth_discrepancy/borrower_report.txt#page=3), [реестр](https://bo.nalog.gov.ru/organizations-card/9000009) |
| Чистая прибыль (убыток) (`2400`) | 2025 | 4.100 млн ₽ | 2.500 млн ₽ | +1.600 млн ₽ | `mismatch` | [док](local://d09_synth_discrepancy/borrower_report.txt#page=3), [реестр](https://bo.nalog.gov.ru/organizations-card/9000009) |
| Чистая прибыль (убыток) (`2400`) | 2024 | 1.900 млн ₽ | 1.900 млн ₽ | +0.000 млн ₽ | `match` | [док](local://d09_synth_discrepancy/borrower_report.txt#page=3), [реестр](https://bo.nalog.gov.ru/organizations-card/9000009) |
| Активы всего (Баланс) (`1600`) | 2025 | 42.000 млн ₽ | 42.000 млн ₽ | +0.000 млн ₽ | `match` | [док](local://d09_synth_discrepancy/borrower_report.txt#page=2), [реестр](https://bo.nalog.gov.ru/organizations-card/9000009) |
| Активы всего (Баланс) (`1600`) | 2024 | 38.000 млн ₽ | 38.000 млн ₽ | +0.000 млн ₽ | `match` | [док](local://d09_synth_discrepancy/borrower_report.txt#page=2), [реестр](https://bo.nalog.gov.ru/organizations-card/9000009) |
| Капитал и резервы (`1300`) | 2025 | 14.000 млн ₽ | 14.000 млн ₽ | +0.000 млн ₽ | `match` | [док](local://d09_synth_discrepancy/borrower_report.txt#page=2), [реестр](https://bo.nalog.gov.ru/organizations-card/9000009) |
| Капитал и резервы (`1300`) | 2024 | 11.500 млн ₽ | 11.500 млн ₽ | +0.000 млн ₽ | `match` | [док](local://d09_synth_discrepancy/borrower_report.txt#page=2), [реестр](https://bo.nalog.gov.ru/organizations-card/9000009) |

## 4. Правовые и судебные факты
- Загруженных судебных актов в досье нет; автоматический поиск КАД имеет статус `unavailable` (требуется ручная проверка аналитиком).

## 5. Выявленные маркеры риска и вопросы к заёмщику
- **[HIGH] Расхождение с ГИР БО: Выручка за 2025 г.** (`DATA_DISCREPANCY`): В документе компании 50.000 млн ₽  в ГИР БО 48.000 млн ₽ (разница +2.000 млн ₽). *(Подтверждение: `local://d09_synth_discrepancy/borrower_report.txt#page=3`, `https://bo.nalog.gov.ru/organizations-card/9000009`)*
- **[HIGH] Расхождение с ГИР БО: Чистая прибыль (убыток) за 2025 г.** (`DATA_DISCREPANCY`): В документе компании 4.100 млн ₽  в ГИР БО 2.500 млн ₽ (разница +1.600 млн ₽). *(Подтверждение: `local://d09_synth_discrepancy/borrower_report.txt#page=3`, `https://bo.nalog.gov.ru/organizations-card/9000009`)*
- **Вопрос аналитику / запрос документов:** контуры (КАД Арбитр, ФССП, ЕФРСБ / Федресурс, Реестр залогов ФНП) вернули `unavailable`/`needs_review` — необходимо запросить справки об отсутствии исполнительных производств, залогов и проверить карточку КАД вручную.

## 6. Журнал цикла самопроверки (Verifier Loop)
- Попытка 1 (`llm:qwen3:4b`): статус `RETRY`, замечания: `missing_present_line:1600, missing_present_line:1300`
- Попытка 2 (`llm:qwen3:4b`): статус `RETRY`, замечания: `missing_present_line:1600, missing_present_line:1300`

## 7. Финальная проверка результата (контролёр)
- Раунд 1: замечаний 6 (`DISCREPANCY_CONFIRMED, DISCREPANCY_CONFIRMED, MISSING_PRESENT_VALUE, MISSING_PRESENT_VALUE, MISSING_PRESENT_VALUE, MISSING_PRESENT_VALUE`)
  - Перезапуск извлечения показателей: 1300/2024: filled, 1300/2025: filled, 1600/2024: filled, 1600/2025: filled
- Раунд 2: замечаний 2 (`DISCREPANCY_CONFIRMED, DISCREPANCY_CONFIRMED`)
- Подтверждено: Строка 2110 за 2025: значение 50000 тыс. руб. стоит в документе на стр. 3, расхождение с ГИР БО — свойство документа, а не ошибка чтения.
- Подтверждено: Строка 2400 за 2025: значение 4100 тыс. руб. стоит в документе на стр. 3, расхождение с ГИР БО — свойство документа, а не ошибка чтения.
