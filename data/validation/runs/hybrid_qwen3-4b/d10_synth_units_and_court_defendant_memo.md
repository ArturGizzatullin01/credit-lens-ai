# Черновик кредитного заключения: ИНН 7800000010 (ИНН 7800000010)

> **Дисклеймер:** Документ сформирован учебным пайплайном CreditLens AI. Все выводы содержат ссылки на первоисточники. Кредитное решение остаётся за аналитиком.

## 1. Регистрационный профиль (ЕГРЮЛ / ГИР БО)
- Регистрационный профиль из ЕГРЮЛ не загружен (`not_checked` / `unavailable`).

## 2. Статус проверки источников
| Источник | Статус | Артефакт / Детали |
|---|---|---|
| ГИР БО ФНС | `found` | girbo_bfo.json (`95ecb90388…`) |
| ЕГРЮЛ ФНС | `not_checked` | — |
| КАД Арбитр | `found` | court_cases.json (`ae5d537844…`) |
| ФССП | `unavailable` | Публичный контур недоступен (HTTP 474); не означает отсутствие ИП |
| ЕФРСБ / Федресурс | `unavailable` | Требуется авторизация API (HTTP 401) |
| Реестр залогов ФНП | `unavailable` | Доступ ограничен (HTTP 403); не означает отсутствие залогов |

## 3. Финансовые показатели и сверка с ГИР БО ФНС
| Показатель (код) | Период | Документ заёмщика | ГИР БО ФНС | Разница | Статус | Ссылки |
|---|---:|---:|---:|---:|---|---|
| Выручка (`2110`) | 2025 | 180.000 млн ₽ | 180.000 млн ₽ | +0.000 млн ₽ | `match` | [док](local://d10_synth_units_and_court_defendant/borrower_report.txt#page=3), [реестр](https://bo.nalog.gov.ru/organizations-card/9000010) |
| Выручка (`2110`) | 2024 | н/д | 165.000 млн ₽ | missing_in_document | `not_comparable` | [реестр](https://bo.nalog.gov.ru/organizations-card/9000010) |
| Чистая прибыль (убыток) (`2400`) | 2025 | -12.000 млн ₽ | -12.000 млн ₽ | +0.000 млн ₽ | `match` | [док](local://d10_synth_units_and_court_defendant/borrower_report.txt#page=3), [реестр](https://bo.nalog.gov.ru/organizations-card/9000010) |
| Чистая прибыль (убыток) (`2400`) | 2024 | 5.000 млн ₽ | 5.000 млн ₽ | +0.000 млн ₽ | `match` | [док](local://d10_synth_units_and_court_defendant/borrower_report.txt#page=3), [реестр](https://bo.nalog.gov.ru/organizations-card/9000010) |
| Активы всего (Баланс) (`1600`) | 2025 | 120.000 млн ₽ | 120.000 млн ₽ | +0.000 млн ₽ | `match` | [док](local://d10_synth_units_and_court_defendant/borrower_report.txt#page=2), [реестр](https://bo.nalog.gov.ru/organizations-card/9000010) |
| Активы всего (Баланс) (`1600`) | 2024 | 95.000 млн ₽ | 95.000 млн ₽ | +0.000 млн ₽ | `match` | [док](local://d10_synth_units_and_court_defendant/borrower_report.txt#page=2), [реестр](https://bo.nalog.gov.ru/organizations-card/9000010) |
| Капитал и резервы (`1300`) | 2025 | -4.000 млн ₽ | -4.000 млн ₽ | +0.000 млн ₽ | `match` | [док](local://d10_synth_units_and_court_defendant/borrower_report.txt#page=2), [реестр](https://bo.nalog.gov.ru/organizations-card/9000010) |
| Капитал и резервы (`1300`) | 2024 | н/д | 8.000 млн ₽ | missing_in_document | `not_comparable` | [реестр](https://bo.nalog.gov.ru/organizations-card/9000010) |

## 4. Правовые и судебные факты
- **Дело А56-88412/2025** (первая инстанция): роль компании — `defendant`, общая сумма спора н/д, **взыскано с заёмщика: 6 450 000.00 ₽**. Исход: взыскано с ответчика. Статус ИНН: `verified`. Источник: [kad_A56-88412-2025_synth.txt](local://d10_synth_units_and_court_defendant/kad_A56-88412-2025_synth.txt) (А56-88412/2025).

## 5. Выявленные маркеры риска и вопросы к заёмщику
- **[HIGH] Чистый убыток за 2025 г.** (`NET_LOSS`): По строке 2400 зафиксирован чистый убыток 12.000 млн ₽. *(Подтверждение: `https://bo.nalog.gov.ru/organizations-card/9000010`)*
- **[HIGH] Недостаточный собственный капитал (2025 г.)** (`NEGATIVE_EQUITY`): Капитал и резервы (строка 1300) составляют -4.000 млн ₽. *(Подтверждение: `https://bo.nalog.gov.ru/organizations-card/9000010`)*
- **[HIGH] Взыскание с заёмщика по делу А56-88412/2025** (`COURT_DEFENDANT_LIABILITY`): Компания выступает ответчиком; сумма взыскания 6 450 000.00 ₽ (статус ИНН в акте: verified). *(Подтверждение: `local://d10_synth_units_and_court_defendant/kad_A56-88412-2025_synth.txt`)*
- **Вопрос аналитику / запрос документов:** контуры (ФССП, ЕФРСБ / Федресурс, Реестр залогов ФНП) вернули `unavailable`/`needs_review` — необходимо запросить справки об отсутствии исполнительных производств, залогов и проверить карточку КАД вручную.

## 6. Журнал цикла самопроверки (Verifier Loop)
- Попытка 1 (`llm:qwen3:4b`): статус `OK`

## 7. Финальная проверка результата (контролёр)
- Раунд 1: замечаний 4 (`MISSING_PRESENT_VALUE, MISSING_PRESENT_VALUE, MISSING_PRESENT_VALUE, EMPTY_CELL_CONFIRMED`)
  - Перезапуск извлечения показателей: 1600/2024: filled, 2110/2024: not_returned, 2400/2024: not_returned
- Раунд 2: замечаний 3 (`MISSING_PRESENT_VALUE, MISSING_PRESENT_VALUE, EMPTY_CELL_CONFIRMED`)
  - Перезапуск извлечения показателей: 2110/2024: not_returned, 2400/2024: filled
- Раунд 3: замечаний 2 (`MISSING_PRESENT_VALUE, EMPTY_CELL_CONFIRMED`)
- Подтверждено: Строка 1300 за 2024: в документе прочерк, значение не подставлено.
- **Требует решения аналитика:**
  - `MISSING_PRESENT_VALUE`: Не снято после 2 перезапусков: Строка 2110 за 2024 есть в документе (стр. [3]), но не извлечена.
