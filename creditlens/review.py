"""Проверка досье после извлечения и сверки.

Внутренний цикл проверяет отдельный ответ модели. Контролёр оценивает досье целиком,
включая ссылки на источники, риски и черновик заключения.

- `rerun` повторяет извлечение показателей или разбор дела с замечанием.
- `rerender` заново собирает заключение без вызова модели.
- `escalate` передаёт вопрос аналитику, например при несовпадении ИНН.
- `info` сохраняет пояснение, например о подтверждённом расхождении.

Контролёр не показывает модели значения из ГИР БО: при перезапуске она перечитывает документ
сама, иначе сверка перестала бы быть независимой. Правильность числа проверяется по тексту
страницы — число должно стоять в строке с этим кодом и в колонке нужного года.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from creditlens.contracts import CourtFact, ExtractedFact, ReconciliationItem, RiskFlag
from creditlens.financial_table import financial_cells

REVIEW_ACTIONS = ("rerun", "rerender", "escalate", "info")
MEMO_REQUIRED_HEADERS = ("## 1.", "## 2.", "## 3.", "## 4.", "## 5.")


@dataclass
class ReviewIssue:
    """Замечание контролёра к результату прогона."""

    code: str
    action: str
    detail: str
    target_step: str | None = None
    slot: tuple[str, int] | None = None
    case_number: str | None = None
    feedback: str | None = None

    def __post_init__(self) -> None:
        if self.action not in REVIEW_ACTIONS:
            raise ValueError(f"Недопустимое действие контролёра: {self.action!r}")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.slot is not None:
            data["slot"] = list(self.slot)
        return data


def _page_of(fact: ExtractedFact) -> int | None:
    m = re.search(r"#page=(\d+)$", fact.source_url or "")
    return int(m.group(1)) if m else None


def check_fact_grounding(
    fact: ExtractedFact,
    digest: dict[str, Any],
    target_periods: list[int],
) -> str:
    """Сверяет год по заголовку исходной таблицы, в том числе при перестановке колонок."""
    page = _page_of(fact)
    if page is None:
        return "no_page_anchor"
    if not digest.get("detected_unit") or fact.unit != digest["detected_unit"]:
        return "unit_unverified"
    cells, issues = financial_cells(digest, (fact.line_code,), target_periods)
    for code, slot, _ in issues:
        if slot == (fact.line_code, fact.period):
            return code.lower()
    values = {year: c.value for (_, year), rows in cells.items() for c in rows if c.page == page}
    if not values:
        return "code_not_on_page"
    if (
        fact.period in target_periods
        and fact.value is not None
        and values.get(fact.period) == fact.value
    ):
        return "grounded"
    if fact.value in values.values():
        return "wrong_column"
    return "value_not_in_row"


def slot_presence(
    digest: dict[str, Any], line_code: str, period: int, target_periods: list[int]
) -> tuple[str, list[int]]:
    """Есть ли в документе однозначное значение или явный прочерк в колонке года."""
    cells, _ = financial_cells(digest, (line_code,), target_periods)
    rows = cells.get((line_code, period))
    if not rows or not digest.get("detected_unit"):
        return "absent", []
    return ("dash" if rows[0].value is None else "value"), [c.page for c in rows]


def review_result(
    *,
    mode: str,
    target_inn: str,
    target_periods: list[int],
    digest: dict[str, Any] | None,
    doc_facts: list[ExtractedFact],
    reconciliation: list[ReconciliationItem],
    court_facts: list[CourtFact],
    court_acts: list[dict[str, Any]],
    risks: list[RiskFlag],
    memo_markdown: str,
) -> list[ReviewIssue]:
    """Проверяет собранный результат досье и возвращает замечания с решением по каждому."""
    issues: list[ReviewIssue] = []
    can_rerun_llm = mode in ("llm", "hybrid")
    is_scan = bool(digest and digest.get("is_scan_without_text"))

    if not any(
        r.registry_value_rub is not None or r.document_value_rub is not None for r in reconciliation
    ) and not any(f.value_rub is not None for f in doc_facts):
        issues.append(
            ReviewIssue(
                "NO_FINANCIAL_DATA",
                "escalate",
                "Финансовые показатели отсутствуют. Запросить отчётность и проверить источники.",
            )
        )
    if any(f.identity_status == "unverified" for f in doc_facts):
        issues.append(
            ReviewIssue(
                "UNVERIFIED_INN",
                "escalate",
                "Принадлежность документа не подтверждена. Сверка заблокирована.",
            )
        )

    # 1. Документ не относится к заёмщику — перезапуск не поможет.
    # ИНН берём из фактов, а если фактов нет — с титульного листа (парсер мог не прочитать таблицы)
    header_inn = (digest or {}).get("detected_company_inn")
    foreign = next((f.inn for f in doc_facts if f.identity_status == "mismatch"), None)
    if foreign is None and not doc_facts and header_inn and header_inn != target_inn:
        foreign = header_inn
    if foreign is not None:
        issues.append(
            ReviewIssue(
                code="FOREIGN_INN_DOCUMENT",
                action="escalate",
                detail=(
                    f"Документ принадлежит ИНН {foreign}, а не {target_inn}: запросить у заёмщика "
                    "его отчётность."
                ),
            )
        )

    # 2. Скан без текстового слоя — до подключения OCR извлекать нечего
    if is_scan:
        issues.append(
            ReviewIssue(
                code="OCR_REQUIRED",
                action="escalate",
                detail=(
                    "Документ без текстового слоя: запросить текстовую версию отчётности или "
                    "проверить вручную."
                ),
            )
        )

    # 3. Каждое извлечённое число должно стоять на указанной странице в строке своего кода
    rec_by_slot = {(r.line_code, r.period): r for r in reconciliation}
    # Документ чужой компании не перечитываем: его числа к заёмщику не относятся
    if digest and not is_scan and foreign is None:
        for f in doc_facts:
            if f.identity_status == "mismatch":
                continue
            grounding = check_fact_grounding(f, digest, target_periods)
            rec = rec_by_slot.get((f.line_code, f.period))
            page = _page_of(f)
            if grounding == "grounded":
                if f.identity_status == "verified" and rec is not None and rec.status == "mismatch":
                    issues.append(
                        ReviewIssue(
                            code="DISCREPANCY_CONFIRMED",
                            action="info",
                            detail=(
                                f"Строка {f.line_code} за {f.period}: значение {f.value} {f.unit} "
                                "стоит в документе "
                                f"на стр. {page}, расхождение с ГИР БО — свойство документа, а не "
                                "ошибка чтения."
                            ),
                            slot=(f.line_code, f.period),
                        )
                    )
                continue
            issues.append(
                ReviewIssue(
                    code=f"UNGROUNDED_VALUE:{grounding}",
                    action="rerun" if can_rerun_llm else "escalate",
                    target_step="financial_extraction",
                    slot=(f.line_code, f.period),
                    detail=(
                        f"Строка {f.line_code} за {f.period}: значение {f.value} не "
                        f"подтверждается текстом стр. {page} ({grounding})."
                    ),
                    feedback=(
                        f"Для строки {f.line_code} за {f.period} год ты указал значение {f.value} "
                        f"на стр. {page}, "
                        f"но в строке {f.line_code} этой страницы в колонке {f.period} года "
                        "такого числа нет. "
                        f"Перечитай строку {f.line_code} и колонку {f.period} года и укажи "
                        "страницу, где стоит строка."
                    ),
                )
            )

        # 4. Пропущенные значения: строка с числом есть в документе, а факта нет
        extracted = {(f.line_code, f.period) for f in doc_facts}
        for rec in reconciliation:
            slot = (rec.line_code, rec.period)
            if rec.reason != "missing_in_document" or slot in extracted or rec.period is None:
                continue
            presence, pages = slot_presence(digest, rec.line_code, rec.period, target_periods)
            if presence == "value":
                issues.append(
                    ReviewIssue(
                        code="MISSING_PRESENT_VALUE",
                        action="rerun" if can_rerun_llm else "escalate",
                        target_step="financial_extraction",
                        slot=slot,
                        detail=(
                            f"Строка {rec.line_code} за {rec.period} есть в документе (стр. "
                            f"{sorted(set(pages))}), но не извлечена."
                        ),
                        feedback=(
                            f"Строка {rec.line_code} за {rec.period} год есть в таблице на стр. "
                            f"{sorted(set(pages))}, "
                            f"но ты её не вернул. Извлеки значение из колонки {rec.period} года."
                        ),
                    )
                )
            elif presence == "dash":
                issues.append(
                    ReviewIssue(
                        code="EMPTY_CELL_CONFIRMED",
                        action="info",
                        slot=slot,
                        detail=(
                            f"Строка {rec.line_code} за {rec.period}: в документе прочерк, "
                            "значение не подставлено."
                        ),
                    )
                )

    # 5. Судебные факты: роль и взыскание должны быть согласованы, статус ИНН — подтверждаться
    # текстом
    acts_by_case = {a.get("case_number"): a for a in court_acts}
    for cf in court_facts:
        if cf.amount_conflicts:
            for check in cf.amount_conflicts:
                issues.append(
                    ReviewIssue(
                        "COURT_AMOUNT_CONFLICT",
                        "escalate",
                        f"Дело {cf.case_number}, абзац {check['paragraph']}. "
                        f"Указано {check['stated_total_rub']:.2f} ₽, сумма компонентов "
                        f"{check['components_total_rub']:.2f} ₽. Разница "
                        f"{check['difference_rub']:+.2f} ₽. "
                        "Проверьте резолюцию вручную.",
                        case_number=cf.case_number,
                    )
                )
            continue  # Перезапуск модели не устраняет противоречие в источнике.
        if cf.extraction_mode == "unavailable":
            continue  # Ошибка вызова уже передана аналитику в pipeline.
        if cf.extraction_mode == "llm":
            if cf.evidence_errors:
                detail = "; ".join(cf.evidence_errors)
                issues.append(
                    ReviewIssue(
                        "COURT_FACT_INCONSISTENT",
                        "rerun" if can_rerun_llm else "escalate",
                        f"Дело {cf.case_number}: {detail}",
                        target_step="court_extraction",
                        case_number=cf.case_number,
                        feedback=f"Проверь выводы и цитаты заново. {detail}",
                    )
                )
            elif cf.review_required:
                issues.append(
                    ReviewIssue(
                        "COURT_NEEDS_REVIEW",
                        "escalate",
                        f"Дело {cf.case_number}: проверьте принадлежность акта, роль, исход и "
                        "сумму взыскания.",
                        case_number=cf.case_number,
                    )
                )
            continue
        if cf.review_required:
            issues.append(
                ReviewIssue(
                    "COURT_NEEDS_REVIEW",
                    "escalate",
                    f"Дело {cf.case_number}. Проверьте участника и основание суммы по тексту "
                    "решения.",
                    case_number=cf.case_number,
                )
            )
            continue
        act_text = str(acts_by_case.get(cf.case_number, {}).get("text", ""))
        problems: list[str] = []
        if cf.company_role != "defendant" and (cf.awarded_against_target_rub or 0) > 0:
            problems.append(
                f"роль «{cf.company_role}», но указано взыскание с заёмщика "
                f"{cf.awarded_against_target_rub:.2f} ₽ — "
                "с истца или третьего лица взыскание с заёмщика должно быть 0"
            )
        inn_in_text = target_inn in act_text
        if cf.identity_status == "verified" and not inn_in_text:
            problems.append(f"статус ИНН verified, но ИНН {target_inn} в тексте акта отсутствует")
        if cf.identity_status != "verified" and inn_in_text:
            problems.append(
                f"ИНН {target_inn} явно указан в тексте акта, а статус ИНН — {cf.identity_status}"
            )
        if problems:
            issues.append(
                ReviewIssue(
                    code="COURT_FACT_INCONSISTENT",
                    action="rerun" if can_rerun_llm else "escalate",
                    target_step="court_extraction",
                    case_number=cf.case_number,
                    detail=f"Дело {cf.case_number}: " + "; ".join(problems) + ".",
                    feedback="Предыдущий ответ противоречив: "
                    + "; ".join(problems)
                    + ". Перечитай акт и исправь.",
                )
            )

    # 6. У каждого существенного риска должна быть ссылка на подтверждение
    for rk in risks:
        if rk.is_critical and not rk.evidence_refs:
            issues.append(
                ReviewIssue(
                    code="RISK_WITHOUT_EVIDENCE",
                    action="escalate",
                    detail=f"Риск {rk.code} не имеет ссылки на источник.",
                )
            )

    # 7. Черновик должен содержать все разделы, риски и расхождения
    missing_bits = [h for h in MEMO_REQUIRED_HEADERS if h not in memo_markdown]
    missing_bits += [rk.code for rk in risks if rk.code not in memo_markdown]
    missing_bits += [
        f"{r.line_code}/{r.period}"
        for r in reconciliation
        if r.status == "mismatch" and f"`{r.line_code}`" not in memo_markdown
    ]
    if missing_bits:
        issues.append(
            ReviewIssue(
                code="MEMO_INCOMPLETE",
                action="rerender",
                target_step="memo",
                detail="В черновике нет: " + ", ".join(missing_bits),
            )
        )

    return issues


def merge_rerun_facts(
    current: list[ExtractedFact],
    rerun: list[ExtractedFact],
    target_slots: set[tuple[str, int]],
    digest: dict[str, Any],
    target_periods: list[int],
) -> tuple[list[ExtractedFact], list[dict[str, Any]]]:
    """Принимает из перезапуска только целевые слоты и только подтверждённые текстом значения.

    Остальные факты не трогаются: перезапуск не должен испортить то, что уже прошло проверку.
    """
    by_slot = {(f.line_code, f.period): f for f in current}
    rerun_by_slot = {(f.line_code, f.period): f for f in rerun}
    outcomes: list[dict[str, Any]] = []
    for slot in sorted(target_slots):
        new = rerun_by_slot.get(slot)
        old = by_slot.get(slot)
        if new is None:
            outcomes.append({"slot": list(slot), "result": "not_returned"})
            continue
        grounding = check_fact_grounding(new, digest, target_periods)
        if grounding != "grounded":
            outcomes.append(
                {"slot": list(slot), "result": f"still_ungrounded:{grounding}", "value": new.value}
            )
            continue
        by_slot[slot] = new
        outcomes.append(
            {
                "slot": list(slot),
                "result": "fixed" if old is not None else "filled",
                "old_value": old.value if old else None,
                "new_value": new.value,
            }
        )
    order = {(f.line_code, f.period): i for i, f in enumerate(current)}
    merged = sorted(by_slot.values(), key=lambda f: order.get((f.line_code, f.period), len(order)))
    return merged, outcomes
