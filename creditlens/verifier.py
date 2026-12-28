"""Проверка извлечённых показателей и сборка черновика заключения.

При ошибке извлечения формируем замечание для повторного запроса к модели.
"""

from __future__ import annotations

import re
from typing import Any

from creditlens.contracts import (
    CompanyProfile,
    CourtFact,
    ExtractedFact,
    ReconciliationItem,
    RiskFlag,
    SourceStatus,
)
from creditlens.court_policy import needs_review
from creditlens.girbo import render_history


def verify_extraction_and_build_feedback(
    digest: dict[str, Any],
    expected_inn: str,
    target_periods: list[int],
    target_codes: tuple[str, ...],
    doc_facts: list[ExtractedFact],
) -> tuple[bool, list[str], str | None]:
    """Проверяет полноту, ссылки на страницы и ловушку ИНН аудитора в результатах извлечения.

    Возвращает:
      (is_ok, issues_list, retry_feedback_prompt)
    """
    if digest.get("is_scan_without_text"):
        return True, ["scan_without_text_layer"], None

    issues: list[str] = []
    feedback_parts: list[str] = []

    all_inns = digest.get("all_detected_inns") or []
    header_company_inn = digest.get("detected_company_inn")

    # Проверка 1: Не схватил ли экстрактор ИНН аудитора вместо ИНН компании
    if doc_facts:
        extracted_inn = doc_facts[0].inn
        if (
            header_company_inn == expected_inn
            and extracted_inn != expected_inn
            and extracted_inn in all_inns
        ):
            issues.append(f"auditor_inn_confused:{extracted_inn}")
            feedback_parts.append(
                f"Ты указал ИНН {extracted_inn} (это ИНН аудитора в нижней части страницы 1), "
                f"тогда как отчитывающаяся организация в шапке имеет ИНН {header_company_inn}."
            )

    # Проверка 2: Валидность ссылок на страницы (#page=N) и присутствие кода строки на указанной
    # странице
    pages_by_num = {p["page"]: p["text"] for p in digest.get("relevant_pages") or []}
    for fact in doc_facts:
        m_page = re.search(r"#page=(\d+)$", fact.source_url)
        if not m_page:
            issues.append(f"missing_page_anchor:{fact.fact_id}")
            feedback_parts.append(f"Для {fact.line_code} ({fact.period}) не указан номер страницы.")
            continue
        pnum = int(m_page.group(1))
        ptext = pages_by_num.get(pnum, "")
        if fact.line_code not in ptext:
            # Найдём, на какой странице реально есть этот код
            real_pages = [
                n for n, txt in pages_by_num.items() if re.search(rf"\b{fact.line_code}\b", txt)
            ]
            issues.append(f"wrong_page_locator:{fact.fact_id}:got={pnum}:real={real_pages}")
            feedback_parts.append(
                f"Для строки {fact.line_code} ({fact.period}) указана стр. {pnum}, "
                f"где нет кода {fact.line_code}. Проверь стр. {real_pages}."
            )

    # Проверка 3: Пропущенные коды, которые явно присутствуют в тексте документа с числовыми
    # значениями
    extracted_keys = {(f.line_code, f.period) for f in doc_facts}
    full_doc_text = "\n".join(pages_by_num.values())
    for code in target_codes:
        if re.search(rf"\b{code}\b\s+[(\-\d]", full_doc_text):
            missing_yrs = [yr for yr in target_periods if (code, yr) not in extracted_keys]
            # Если код вообще ни за один год не извлечён, хотя строка с числом в документе есть
            if len(missing_yrs) == len(target_periods):
                issues.append(f"missing_present_line:{code}")
                feedback_parts.append(
                    f"Строка {code} присутствует в таблицах документа, но не была извлечена ни за "
                    f"один год ({target_periods})."
                )

    if not feedback_parts:
        return True, [], None
    if header_company_inn and header_company_inn != expected_inn:
        feedback_parts.append(
            "Извлеки данные документа даже при несовпадении ИНН. Укажи ИНН из шапки документа. "
            "Проверка принадлежности выполняется отдельно, после извлечения."
        )
    return False, issues, " ".join(feedback_parts)


def render_credit_memo_markdown(
    target_inn: str,
    profile: CompanyProfile | None,
    source_statuses: list[SourceStatus],
    doc_facts: list[ExtractedFact],
    reg_facts: list[ExtractedFact],
    reconciliation: list[ReconciliationItem],
    court_facts: list[CourtFact],
    risks: list[RiskFlag],
    verification_trace: list[dict[str, Any]],
    review_trace: list[dict[str, Any]] | None = None,
    escalations: list[dict[str, Any]] | None = None,
    girbo_history: dict[str, Any] | None = None,
) -> str:
    """Формирует проверяемый черновик кредитного заключения со ссылками на источники."""
    lines: list[str] = []
    title_name = profile.short_name or profile.full_name if profile else f"ИНН {target_inn}"
    lines.append(f"# Черновик кредитного заключения: {title_name} (ИНН {target_inn})")
    lines.append("")
    lines.append(
        "> **Дисклеймер:** Документ сформирован учебным пайплайном CreditLens AI. Все выводы "
        "содержат ссылки на первоисточники. Кредитное решение остаётся за аналитиком."
    )
    lines.append("")

    # 1. Профиль заёмщика
    lines.append("## 1. Регистрационный профиль (ЕГРЮЛ / ГИР БО)")
    if profile:
        lines.append(f"- **Полное наименование:** {profile.full_name}")
        if profile.short_name:
            lines.append(f"- **Краткое наименование:** {profile.short_name}")
        lines.append(
            f"- **ИНН / ОГРН:** `{profile.inn}` / `{profile.ogrn or 'н/д'}` (тождество: "
            f"`{profile.identity_status}`)"
        )
        lines.append(
            f"- **Статус:** {profile.status} (дата регистрации: "
            f"{profile.registration_date or 'н/д'})"
        )
        if profile.director_name:
            lines.append(
                f"- **Единоличный исполнительный орган:** {profile.director_name} "
                f"({profile.director_title or 'руководитель'})"
            )
        if profile.okved_code:
            lines.append(f"- **Основной ОКВЭД:** {profile.okved_code} — {profile.okved_name or ''}")
        if profile.authorized_capital_rub is not None:
            lines.append(
                f"- **Уставный капитал:** {profile.authorized_capital_rub:,} ₽".replace(",", " ")
            )
        lines.append(
            f"- **Источник профиля:** `{profile.source_locator}` (`sha256:{profile.sha256[:12]}…`)"
        )
    else:
        lines.append("- Регистрационный профиль из ЕГРЮЛ не загружен.")
    lines.append("")

    # 2. Статусы источников
    lines.append("## 2. Статус проверки источников")
    lines.append("| Источник | Статус | Артефакт / Детали |")
    lines.append("|---|---|---|")
    for st in source_statuses:
        detail = st.last_error or st.artifact_path or "—"
        if st.details.get("mode") == "uploaded_acts":
            detail = "Только приложенные акты, поиск не выполнялся"
        if st.sha256:
            detail += f" (`{st.sha256[:10]}…`)"
        lines.append(f"| {st.source} | `{st.state}` | {detail} |")
    lines.append("")

    # 3. Финансовые показатели и сверка
    lines.append("## 3. Финансовые показатели и сверка с ГИР БО ФНС")
    if reconciliation:
        lines.append(
            "| Показатель (код) | Период | Документ | ГИР БО ФНС | Разница | Статус | Ссылки |"
        )
        lines.append("|---|---:|---:|---:|---:|---|---|")
        for r in reconciliation:
            doc_s = (
                f"{r.document_value_rub / 1_000_000:,.3f} млн ₽".replace(",", " ")
                if r.document_value_rub is not None
                else "н/д"
            )
            reg_s = (
                f"{r.registry_value_rub / 1_000_000:,.3f} млн ₽".replace(",", " ")
                if r.registry_value_rub is not None
                else "н/д"
            )
            del_s = (
                f"{r.delta_rub / 1_000_000:+,.3f} млн ₽".replace(",", " ")
                if r.delta_rub is not None
                else (r.reason or "—")
            )
            refs = []
            if r.document_ref:
                refs.append(f"[док]({r.document_ref})")
            if r.registry_ref:
                refs.append(f"[реестр]({r.registry_ref})")
            lines.append(
                f"| {r.metric} (`{r.line_code}`) | {r.period} | {doc_s} | {reg_s} | {del_s} | "
                f"`{r.status}` | {', '.join(refs) or '—'} |"
            )
    else:
        lines.append("- Сопоставимых финансовых показателей не получено.")
    lines.append("")

    if girbo_history:
        lines.extend(render_history(girbo_history))

    # 4. Арбитражные дела
    lines.append("## 4. Правовые и судебные факты")
    if court_facts:
        for cf in court_facts:
            if needs_review(cf):
                lines.append(
                    f"- **Дело {cf.case_number}** ({cf.instance}): требуется проверка аналитиком. "
                    "Сумма взыскания с заёмщика не подтверждена. Источник: "
                    f"[{cf.source_id}]({cf.source_url})."
                )
                continue
            claim_s = (
                f"{cf.claim_amount_rub:,.2f} ₽".replace(",", " ")
                if cf.claim_amount_rub is not None
                else "н/д"
            )
            aw_s = (
                f"{cf.awarded_against_target_rub:,.2f} ₽".replace(",", " ")
                if cf.awarded_against_target_rub is not None
                else "н/д"
            )
            lines.append(
                f"- **Дело {cf.case_number}** ({cf.instance}): роль компании — "
                f"`{cf.company_role}`, "
                f"заявлено {claim_s}, **взыскано с заёмщика: {aw_s}**. "
                f"Исход: {cf.outcome}. Статус ИНН: `{cf.identity_status}`. Источник: "
                f"[{cf.source_id}]({cf.source_url}) ({cf.locator})."
            )
    else:
        lines.append(
            "- Загруженных судебных актов в досье нет; автоматический поиск КАД не подключён "
            "(требуется ручная проверка аналитиком)."
        )
    lines.append("")

    # 5. Выявленные риски и вопросы к заёмщику
    lines.append("## 5. Выявленные маркеры риска и вопросы к заёмщику")
    if risks:
        for rk in risks:
            refs_s = (
                ", ".join(f"`{u}`" for u in rk.evidence_refs)
                if rk.evidence_refs
                else "статус контура"
            )
            lines.append(
                f"- **[{rk.severity.upper()}] {rk.title}** (`{rk.code}`): {rk.description} "
                f"*(Подтверждение: {refs_s})*"
            )
    else:
        lines.append(
            "- По имеющимся данным правила риска не сработали. Полнота проверки зависит от "
            "источников."
        )

    manual = [
        s.source
        for s in source_statuses
        if s.state in ("unavailable", "needs_review", "not_integrated")
    ]
    if manual:
        lines.append(f"- **Проверить вручную:** {', '.join(manual)}.")
    lines.append("")

    # 6. Журнал самопроверки пайплайна
    lines.append("## 6. Журнал цикла самопроверки (Verifier Loop)")
    for step in verification_trace:
        lines.append(
            f"- Попытка {step['attempt']} (`{step['extractor']}`): статус "
            f"`{'OK' if step['passed'] else 'RETRY'}`"
            + (f", замечания: `{', '.join(step['issues'])}`" if step.get("issues") else "")
        )
    lines.append("")

    # 7. Финальная проверка результата (внешний цикл контролёра)
    if review_trace is not None:
        lines.append("## 7. Финальная проверка результата (контролёр)")
        if not review_trace:
            lines.append("- Проверка ещё не выполнялась.")
        for rnd in review_trace:
            issue_codes = [i["code"] for i in rnd.get("issues") or []]
            lines.append(
                f"- Раунд {rnd['round']}: замечаний {len(issue_codes)}"
                + (f" (`{', '.join(issue_codes)}`)" if issue_codes else " — результат принят")
            )
            for act in rnd.get("actions") or []:
                if act.get("skipped"):
                    lines.append(f"  - Перезапуск `{act['step']}` не выполнен: {act['skipped']}")
                elif act["step"] == "financial_extraction":
                    res = ", ".join(
                        f"{o['slot'][0]}/{o['slot'][1]}: {o['result']}"
                        for o in act.get("outcomes") or []
                    )
                    how = (
                        "Резервный табличный парсер"
                        if act.get("extractor") == "deterministic_fallback"
                        else "Перезапуск извлечения показателей"
                    )
                    lines.append(f"  - {how}: {res or 'без изменений'}")
                elif act["step"] == "court_extraction":
                    lines.append(
                        f"  - Перезапуск разбора дела {act.get('case_number')}: "
                        f"{act.get('outcome')}"
                    )
                else:
                    lines.append(f"  - Пересборка черновика: {act.get('outcome')}")
        infos = [
            i for rnd in review_trace[-1:] for i in rnd.get("issues") or [] if i["action"] == "info"
        ]
        for i in infos:
            lines.append(f"- Подтверждено: {i['detail']}")
        if escalations:
            lines.append("- **Требует решения аналитика:**")
            for e in escalations:
                lines.append(f"  - `{e['code']}`: {e['detail']}")

    return "\n".join(lines) + "\n"
