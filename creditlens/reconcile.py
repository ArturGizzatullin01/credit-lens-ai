"""Нормализация, сверка с реестром ГИР БО и детерминированные правила риска.

Независимо разделяет извлечённое из документа значение и результат сверки с реестром
(согласно главе 3 Артура и главе 4 Якова: 50 000 тыс. ₽ в документе vs 48 млн ₽ в реестре ->
извлечено 50 млн ₽, расхождение +2 млн ₽).
"""

from __future__ import annotations

from creditlens.contracts import (
    CompanyProfile,
    CourtFact,
    ExtractedFact,
    ReconciliationItem,
    RiskFlag,
    SourceStatus,
)
from creditlens.court_policy import needs_review
from creditlens.preprocess import METRIC_NAMES

# Допуск на округление при переводе млн руб. <-> тыс. руб. (до 500 тыс. руб., если одна из единиц —
# млн руб., иначе 1 тыс. руб.)
ROUNDING_TOLERANCE_RUB = 1_000


def reconcile_facts(
    target_inn: str,
    doc_facts: list[ExtractedFact],
    reg_facts: list[ExtractedFact],
    expected_pairs: list[tuple[str, int]] | None = None,
) -> list[ReconciliationItem]:
    """Сопоставляет показатели документа компании и ГИР БО по (line_code, period)."""
    doc_by_key = {(f.line_code, f.period): f for f in doc_facts}
    reg_by_key = {(f.line_code, f.period): f for f in reg_facts}

    all_keys = list(expected_pairs) if expected_pairs else sorted(set(doc_by_key) | set(reg_by_key))
    for k in sorted(set(doc_by_key) | set(reg_by_key)):
        if k not in all_keys:
            all_keys.append(k)

    items: list[ReconciliationItem] = []
    for code, period in all_keys:
        df = doc_by_key.get((code, period))
        rf = reg_by_key.get((code, period))
        metric = METRIC_NAMES.get(code, f"Строка {code}")
        item_id = f"rec_{code}_{period}"

        if df is not None and df.identity_status != "verified":
            items.append(
                ReconciliationItem(
                    item_id=item_id,
                    inn=target_inn,
                    period=period,
                    line_code=code,
                    metric=metric,
                    status="not_comparable",
                    document_value_rub=df.value_rub,
                    registry_value_rub=rf.value_rub if rf else None,
                    delta_rub=None,
                    delta_pct=None,
                    document_ref=df.source_url,
                    registry_ref=rf.source_url if rf else None,
                    reason="foreign_inn_document"
                    if df.identity_status == "mismatch"
                    else "unverified_inn",
                )
            )
            continue

        if df is None or df.value_rub is None:
            items.append(
                ReconciliationItem(
                    item_id=item_id,
                    inn=target_inn,
                    period=period,
                    line_code=code,
                    metric=metric,
                    status="not_comparable",
                    document_value_rub=None,
                    registry_value_rub=rf.value_rub if rf else None,
                    delta_rub=None,
                    delta_pct=None,
                    document_ref=None,
                    registry_ref=rf.source_url if rf else None,
                    reason="missing_in_document",
                )
            )
            continue

        if rf is None or rf.value_rub is None:
            items.append(
                ReconciliationItem(
                    item_id=item_id,
                    inn=target_inn,
                    period=period,
                    line_code=code,
                    metric=metric,
                    status="not_comparable",
                    document_value_rub=df.value_rub,
                    registry_value_rub=None,
                    delta_rub=None,
                    delta_pct=None,
                    document_ref=df.source_url,
                    registry_ref=None,
                    reason="missing_in_registry",
                )
            )
            continue

        delta = df.value_rub - rf.value_rub
        tol = ROUNDING_TOLERANCE_RUB
        status = "match" if abs(delta) <= tol else "mismatch"
        pct = None
        if rf.value_rub != 0:
            pct = round((delta / abs(rf.value_rub)) * 100.0, 2)

        items.append(
            ReconciliationItem(
                item_id=item_id,
                inn=target_inn,
                period=period,
                line_code=code,
                metric=metric,
                status=status,
                document_value_rub=df.value_rub,
                registry_value_rub=rf.value_rub,
                delta_rub=delta,
                delta_pct=pct,
                document_ref=df.source_url,
                registry_ref=rf.source_url,
                reason=None if status == "match" else "value_discrepancy",
            )
        )
    return items


def evaluate_risk_rules(
    target_inn: str,
    profile: CompanyProfile | None,
    doc_facts: list[ExtractedFact],
    reg_facts: list[ExtractedFact],
    reconciliation: list[ReconciliationItem],
    court_facts: list[CourtFact],
    source_statuses: list[SourceStatus],
    is_scan_without_text: bool = False,
    header_inn: str | None = None,
    header_ref: str | None = None,
) -> list[RiskFlag]:
    """Проверяет детерминированные правила риска на нормализованных фактах."""
    risks: list[RiskFlag] = []

    # 1. Чужой ИНН в документе заёмщика (критический риск)
    foreign_docs = [f for f in doc_facts if f.identity_status == "mismatch"]
    foreign_header = header_inn and header_inn != target_inn
    if foreign_header or foreign_docs:
        foreign_inn = header_inn if foreign_header else foreign_docs[0].inn
        refs = (
            [header_ref]
            if foreign_header and header_ref
            else [f.source_url for f in foreign_docs[:1]]
        )
        risks.append(
            RiskFlag(
                risk_id="risk_foreign_inn",
                code="FOREIGN_INN_DOCUMENT",
                severity="high",
                title="ИНН в документе заёмщика не совпадает с ИНН заявки",
                description=(
                    f"В загруженном документе обнаружен ИНН {foreign_inn} вместо целевого "
                    f"{target_inn}. "
                    "Показатели документа заблокированы для присоединения к профилю заёмщика."
                ),
                evidence_refs=refs,
                is_critical=True,
            )
        )

    # 2. Скан без текстового слоя (требуется OCR)
    if is_scan_without_text:
        risks.append(
            RiskFlag(
                risk_id="risk_scan_ocr_needed",
                code="OCR_REQUIRED",
                severity="medium",
                title="Документ без текстового слоя (требуется OCR / ручная сверка)",
                description=(
                    "Загруженный файл не содержит машиночитаемого текста; автоматическое "
                    "извлечение остановлено."
                ),
                evidence_refs=[],
                is_critical=False,
            )
        )

    # 3. Расхождения между документом компании и ГИР БО ФНС
    unverified = {(f.line_code, f.period) for f in doc_facts if f.identity_status != "verified"}
    mismatches = [
        r
        for r in reconciliation
        if r.status == "mismatch" and (r.line_code, r.period) not in unverified
    ]
    for mm in mismatches:
        delta_mln = (mm.delta_rub or 0) / 1_000_000
        refs = [x for x in (mm.document_ref, mm.registry_ref) if x]
        risks.append(
            RiskFlag(
                risk_id=f"risk_discrepancy_{mm.line_code}_{mm.period}",
                code="DATA_DISCREPANCY",
                severity="high",
                title=f"Расхождение с ГИР БО: {mm.metric} за {mm.period} г.",
                description=(
                    f"В документе компании {(mm.document_value_rub or 0) / 1_000_000:,.3f} млн ₽, "
                    f"в ГИР БО {(mm.registry_value_rub or 0) / 1_000_000:,.3f} млн ₽ "
                    f"(разница {delta_mln:+,.3f} млн ₽)."
                ).replace(",", " "),
                evidence_refs=refs,
                is_critical=True,
            )
        )

    # Используем реестровые факты как опорные (или документные с подтверждённым ИНН)
    trusted = {
        (f.line_code, f.period): f
        for f in (
            reg_facts if reg_facts else [x for x in doc_facts if x.identity_status == "verified"]
        )
    }
    years = sorted({yr for (_, yr) in trusted}, reverse=True)
    if years:
        latest_yr = years[0]
        prev_yr = latest_yr - 1

        # 4. Чистый убыток за последний отчётный год (строка 2400 < 0)
        net_latest = trusted.get(("2400", latest_yr))
        if net_latest and net_latest.value_rub is not None and net_latest.value_rub < 0:
            loss_mln = abs(net_latest.value_rub) / 1_000_000
            risks.append(
                RiskFlag(
                    risk_id=f"risk_net_loss_{latest_yr}",
                    code="NET_LOSS",
                    severity="high",
                    title=f"Чистый убыток за {latest_yr} г.",
                    description=(
                        f"По строке 2400 зафиксирован чистый убыток {loss_mln:,.3f} млн ₽."
                    ).replace(",", " "),
                    evidence_refs=[net_latest.source_url],
                    is_critical=True,
                )
            )

        # 5. Отрицательный или нулевой собственный капитал (строка 1300 <= 0)
        eq_latest = trusted.get(("1300", latest_yr))
        if eq_latest and eq_latest.value_rub is not None and eq_latest.value_rub <= 0:
            eq_mln = eq_latest.value_rub / 1_000_000
            risks.append(
                RiskFlag(
                    risk_id=f"risk_negative_equity_{latest_yr}",
                    code="NEGATIVE_EQUITY",
                    severity="high",
                    title=f"Недостаточный собственный капитал ({latest_yr} г.)",
                    description=(
                        f"Капитал и резервы (строка 1300) составляют {eq_mln:,.3f} млн ₽."
                    ).replace(",", " "),
                    evidence_refs=[eq_latest.source_url],
                    is_critical=True,
                )
            )

        # 6. Нулевая выручка или падение выручки >= 25% г/г
        rev_cur = trusted.get(("2110", latest_yr))
        rev_prev = trusted.get(("2110", prev_yr))
        if rev_cur and rev_cur.value_rub is not None:
            if rev_cur.value_rub == 0:
                risks.append(
                    RiskFlag(
                        risk_id=f"risk_zero_revenue_{latest_yr}",
                        code="ZERO_REVENUE",
                        severity="high",
                        title=f"Нулевая выручка за {latest_yr} г.",
                        description=(
                            "По строке 2110 выручка за последний отчётный период равна 0 ₽."
                        ),
                        evidence_refs=[rev_cur.source_url],
                        is_critical=True,
                    )
                )
            elif rev_prev and rev_prev.value_rub and rev_prev.value_rub > 0:
                drop_pct = ((rev_cur.value_rub - rev_prev.value_rub) / rev_prev.value_rub) * 100.0
                if drop_pct <= -25.0:
                    risks.append(
                        RiskFlag(
                            risk_id=f"risk_revenue_drop_{latest_yr}",
                            code="REVENUE_DROP",
                            severity="medium",
                            title=f"Существенное снижение выручки ({drop_pct:.1f}% г/г)",
                            description=(
                                f"Выручка снизилась с {rev_prev.value_rub / 1_000_000:,.3f} млн ₽ "
                                f"({prev_yr}) "
                                f"до {rev_cur.value_rub / 1_000_000:,.3f} млн ₽ ({latest_yr})."
                            ).replace(",", " "),
                            evidence_refs=[rev_cur.source_url, rev_prev.source_url],
                            is_critical=False,
                        )
                    )

    # 7. Арбитражные риски (разделяем ответчика с реальным взысканием и третье лицо / скрытый ИНН)
    for cf in court_facts:
        if cf.identity_status != "verified":
            risks.append(
                RiskFlag(
                    risk_id=f"risk_court_unverified_{cf.case_number}",
                    code="COURT_IDENTITY_UNVERIFIED",
                    severity="info",
                    title=f"Дело {cf.case_number}. Принадлежность компании не подтверждена",
                    description=(
                        "ИНН в акте отличается от ИНН заёмщика."
                        if cf.identity_status == "mismatch"
                        else "ИНН заёмщика не подтверждён в публикации."
                    )
                    + " Сверьте участников по первоисточнику. Сумма не отнесена к заёмщику.",
                    evidence_refs=[cf.source_url],
                    is_critical=False,
                )
            )
        elif needs_review(cf):
            risks.append(
                RiskFlag(
                    risk_id=f"risk_court_review_{cf.case_number}",
                    code="COURT_NEEDS_REVIEW",
                    severity="info",
                    title=f"Дело {cf.case_number} требует проверки",
                    description="Взыскание с заёмщика не подтверждено. Проверьте первоисточник.",
                    evidence_refs=[cf.source_url],
                    is_critical=False,
                )
            )
        elif (
            cf.company_role == "defendant"
            and cf.awarded_against_target_rub is not None
            and cf.awarded_against_target_rub > 0
        ):
            risks.append(
                RiskFlag(
                    risk_id=f"risk_court_defendant_{cf.case_number}",
                    code="COURT_DEFENDANT_LIABILITY",
                    severity="high",
                    title=f"Взыскание с заёмщика по делу {cf.case_number}",
                    description=(
                        "Компания выступает ответчиком; сумма взыскания "
                        f"{cf.awarded_against_target_rub:,.2f} ₽ "
                        f"(статус ИНН в акте: {cf.identity_status})."
                    ).replace(",", " "),
                    evidence_refs=[cf.source_url],
                    is_critical=True,
                )
            )

    # 8. Статус ликвидации в ЕГРЮЛ
    if profile and profile.status != "Действующее":
        risks.append(
            RiskFlag(
                risk_id="risk_egrul_status",
                code="INACTIVE_LEGAL_ENTITY",
                severity="high",
                title=f"Статус ЕГРЮЛ: {profile.status}",
                description="Юридическое лицо не является действующим по выписке ЕГРЮЛ.",
                evidence_refs=[profile.source_locator],
                is_critical=True,
            )
        )

    return risks
