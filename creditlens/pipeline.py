"""Оркестратор сквозного пайплайна CreditLens AI (Чекпоинт 2).

Шаги (модули главы 3):
1. Приём досье и статусы источников (`ingest`)
2. Профиль ЕГРЮЛ и эталонные факты ГИР БО (`preprocess`)
3. Подготовка документа заёмщика — страничный дайджест (`preprocess`)
4. Извлечение фактов: LLM с внутренним циклом самопроверки (`verifier`, до `max_attempts` попыток)
   или детерминированный парсер; разбор судебных актов
5. Сверка с ГИР БО и правила риска (`reconcile`)
6. Сборка черновика заключения со ссылками (`verifier.render_credit_memo_markdown`)
7. Финальный контролёр результата (`review`): проверяет результат целиком и при необходимости
   перезапускает шаг 4 с замечанием, затем шаги 5–6 (до `max_review_rounds` раундов)

Затраты прогона (токены LLM и время этапов) собираются в `result["telemetry"]`.
"""
from __future__ import annotations

import argparse
import json
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

from creditlens.contracts import CourtFact, ExtractedFact, strict_json
from creditlens.ingest import fetch_company_online, load_offline_sources
from creditlens.llm_extract import (
    DEFAULT_LLM_MODEL,
    DEFAULT_OLLAMA_URL,
    DEFAULT_PROVIDER,
    ModelError,
    extract_court_act_llm,
    extract_financial_facts_llm,
    parse_court_act_deterministic,
)
from creditlens.preprocess import (
    build_document_digest,
    parse_bfo_document_deterministic,
    parse_egrul_pdf,
    parse_girbo_json_facts,
)
from creditlens.reconcile import evaluate_risk_rules, reconcile_facts
from creditlens.review import ReviewIssue, merge_rerun_facts, review_result
from creditlens.telemetry import RunTelemetry
from creditlens.verifier import render_credit_memo_markdown, verify_extraction_and_build_feedback

TARGET_CODES = ("2110", "2400", "1600", "1300")


def _extract_document_facts(
    mode: str,
    digest: dict[str, Any],
    target_inn: str,
    target_periods: list[int],
    max_attempts: int,
    llm_kwargs: dict[str, Any],
) -> tuple[list[ExtractedFact], list[dict[str, Any]]]:
    """Шаг 4а: извлечение показателей с внутренним циклом самопроверки ответа."""
    trace: list[dict[str, Any]] = []
    is_scan = bool(digest.get("is_scan_without_text"))

    if mode == "deterministic":
        facts = parse_bfo_document_deterministic(digest, target_inn, TARGET_CODES)
        ok, issues, _ = verify_extraction_and_build_feedback(digest, target_inn, target_periods, TARGET_CODES, facts)
        trace.append({"attempt": 1, "extractor": "deterministic", "passed": ok, "issues": issues})
        return facts, trace

    facts: list[ExtractedFact] = []
    feedback: str | None = None
    model = llm_kwargs["model"]
    for attempt in range(1, max_attempts + 1):
        try:
            facts, llm_meta = extract_financial_facts_llm(
                digest,
                target_inn,
                target_periods,
                target_codes=TARGET_CODES,
                verifier_feedback=feedback,
                attempt=attempt,
                trigger="initial" if attempt == 1 else "verifier_retry",
                **llm_kwargs,
            )
        except ModelError as exc:
            trace.append({"attempt": attempt, "extractor": f"llm:{model}", "passed": False,
                          "issues": [str(exc)], "error_type": exc.code})
            if exc.code == "invalid_response" and attempt < max_attempts:
                continue
            break
        ok, issues, feedback = verify_extraction_and_build_feedback(digest, target_inn, target_periods, TARGET_CODES, facts)
        trace.append(
            {
                "attempt": attempt,
                "extractor": f"llm:{model}",
                "passed": ok,
                "issues": issues,
                "used_cache": llm_meta.get("used_cache"),
                "raw_items": llm_meta.get("raw_items"),
                "dropped_items": llm_meta.get("dropped_items") or {},
                "prompt_tokens": llm_meta.get("prompt_tokens"),
                "completion_tokens": llm_meta.get("completion_tokens"),
            }
        )
        if ok:
            break

    # В режиме hybrid при неуспехе после повторов страхуемся детерминированным парсером
    if mode == "hybrid" and trace and not trace[-1]["passed"] and not is_scan:
        det_facts = parse_bfo_document_deterministic(digest, target_inn, TARGET_CODES)
        ok_d, issues_d, _ = verify_extraction_and_build_feedback(digest, target_inn, target_periods, TARGET_CODES, det_facts)
        llm_kwargs["telemetry"].fallbacks.append("financial_extraction")
        if ok_d or not facts:
            facts = det_facts
        trace.append({"attempt": len(trace) + 1, "extractor": "deterministic_fallback",
                      "passed": ok_d, "issues": issues_d})
    return facts, trace


def _extract_court_fact(
    mode: str,
    act: dict[str, Any],
    target_inn: str,
    company_label: str,
    llm_kwargs: dict[str, Any],
    *,
    feedback: str | None = None,
    attempt: int = 1,
    trigger: str = "initial",
) -> CourtFact:
    if mode == "deterministic":
        return parse_court_act_deterministic(act, target_inn, company_label)
    return extract_court_act_llm(
        act,
        target_inn,
        company_label,
        verifier_feedback=feedback,
        attempt=attempt,
        trigger=trigger,
        **llm_kwargs,
    )


def run_dossier_pipeline(
    dossier_dir: Path,
    *,
    mode: str = "llm",  # "llm" | "deterministic" | "hybrid"
    online_inn: str | None = None,
    cache_dir: Path | None = None,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    llm_model: str = DEFAULT_LLM_MODEL,
    provider: str = DEFAULT_PROVIDER,
    allow_cache_only: bool = False,
    max_attempts: int = 2,
    max_review_rounds: int = 2,
    check_registry_pdf: bool = False,
) -> dict[str, Any]:
    """Выполняет полный цикл обработки одного досье и возвращает все промежуточные артефакты."""
    tel = RunTelemetry()
    warnings: list[ReviewIssue] = []
    llm_kwargs: dict[str, Any] = {
        "cache_dir": cache_dir,
        "base_url": ollama_url,
        "model": llm_model,
        "provider": provider,
        "allow_cache_only": allow_cache_only,
        "telemetry": tel,
    }

    # Шаг 1. Приём досье и статусы источников
    live = []
    with tel.stage("ingest"):
        meta_path = dossier_dir / "dossier_meta.json"
        meta = strict_json(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        requested_year = str(meta["target_year"]) if meta.get("target_year") else None
        target_inn = online_inn or meta.get("target_inn")
        if online_inn and meta.get("target_inn", online_inn) != online_inn:
            raise ValueError("ИНН в досье не соответствует запросу")
        if online_inn:
            live = fetch_company_online(
                online_inn, dossier_dir, target_year=requested_year, download_pdf=check_registry_pdf
            )
            source_statuses = live + [st for st in load_offline_sources(dossier_dir)
                                      if st.source not in ("ГИР БО ФНС", "ЕГРЮЛ ФНС")]
        else:
            source_statuses = load_offline_sources(dossier_dir)
        found = {st.source: st for st in source_statuses if st.state == "found"}
        girbo = found.get("ГИР БО ФНС")
        use_registry = not online_inn or girbo is not None
        card_path = dossier_dir / "girbo_card.json"
        card_data = strict_json(card_path.read_text(encoding="utf-8")) if use_registry and card_path.exists() else {}
        if not target_inn:
            target_inn = card_data.get("inn")
        if not target_inn:
            raise ValueError(f"Не удалось определить целевой ИНН досье в {dossier_dir}")

        target_year = requested_year or str(date.today().year - 1)
        if use_registry and not requested_year and (dossier_dir / "girbo_bfo.json").exists():
            bfo_list = strict_json((dossier_dir / "girbo_bfo.json").read_text(encoding="utf-8"))
            yrs = sorted(
                (r["period"] for r in bfo_list if isinstance(r.get("period"), str) and r["period"].isdigit()),
                reverse=True,
            )
            if yrs:
                target_year = yrs[0]
        target_periods = meta.get("target_periods") or [int(target_year), int(target_year) - 1]

    # Шаг 2. Регистрационный профиль ЕГРЮЛ и эталонные факты ГИР БО
    with tel.stage("registry_parse"):
        egrul_files = sorted(dossier_dir.glob("egrul_*.pdf"))
        if online_inn:
            st = found.get("ЕГРЮЛ ФНС")
            egrul_files = [dossier_dir / st.artifact_path] if st and st.artifact_path else []
        profile = None
        if egrul_files:
            try:
                profile = parse_egrul_pdf(egrul_files[0], target_inn, card_data)
            except (subprocess.SubprocessError, OSError, RuntimeError, ValueError):
                warnings.append(ReviewIssue("EGRUL_PARSE", "escalate", "Не удалось прочитать выписку ЕГРЮЛ."))
        bfo_path = dossier_dir / "girbo_bfo.json"
        reg_facts: list[ExtractedFact] = []
        if use_registry and card_path.exists() and bfo_path.exists():
            try:
                reg_facts = parse_girbo_json_facts(card_path, bfo_path, target_inn, target_year, TARGET_CODES)
            except (ValueError, TypeError, KeyError):
                if not online_inn:
                    raise
                warnings.append(ReviewIssue("GIRBO_PARSE", "escalate", "Не удалось разобрать отчётность ГИР БО."))
        if online_inn:
            for st in live:
                if st.state != "found":
                    warnings.append(ReviewIssue("SOURCE_INCOMPLETE", "escalate",
                                                f"{st.source}: {st.last_error or st.state}. Проверить вручную."))

    # Шаг 3. Документ заёмщика (PDF или текстовая выгрузка/синтетика)
    with tel.stage("preprocess"):
        doc_file_name = meta.get("borrower_document")
        if doc_file_name:
            doc_path: Path | None = dossier_dir / doc_file_name
        else:
            candidates = (
                list(dossier_dir.glob("borrower_*.pdf"))
                + list(dossier_dir.glob("borrower_*.txt"))
                + list(dossier_dir.glob("cek_*.pdf"))
            )
            doc_path = candidates[0] if candidates else None
            if doc_path is None and check_registry_pdf and girbo:
                pdf_name = girbo.details.get("pdf_file") or f"girbo_{target_year}.pdf"
                if not online_inn or not any(st.source == "PDF ГИР БО" for st in live):
                    doc_path = dossier_dir / pdf_name
        doc_digest: dict[str, Any] | None = None
        if doc_path and doc_path.exists():
            doc_url = meta.get("borrower_document_url") or f"local://{dossier_dir.name}/{doc_path.name}"
            if doc_path.name.startswith("girbo_") and girbo:
                doc_url = girbo.details.get("pdf_url") or doc_url
            try:
                doc_digest = build_document_digest(doc_path, source_url=doc_url)
            except (subprocess.SubprocessError, OSError, RuntimeError, ValueError):
                warnings.append(ReviewIssue("DOCUMENT_PARSE", "escalate",
                                            "Не удалось прочитать документ. Проверьте файл и установку pdftotext."))
        elif doc_path is not None:
            warnings.append(ReviewIssue("DOCUMENT_MISSING", "escalate", "Не найден файл отчётности."))
        registry_document = bool(doc_path and doc_path.name.startswith("girbo_"))
        if doc_digest and girbo and girbo.details.get("pdf_sha256") == doc_digest["sha256"]:
            registry_document = True
        is_scan = bool(doc_digest and doc_digest.get("is_scan_without_text"))

    # Шаг 4а. Извлечение показателей (внутренний цикл самопроверки)
    doc_facts: list[ExtractedFact] = []
    verification_trace: list[dict[str, Any]] = []
    if doc_digest is not None:
        with tel.stage("financial_extraction"):
            doc_facts, verification_trace = _extract_document_facts(
                mode, doc_digest, target_inn, target_periods, max_attempts, llm_kwargs
            )

    if verification_trace and verification_trace[-1].get("error_type"):
        warnings.append(ReviewIssue(code="LLM_EXTRACTION_FAILED", action="escalate",
                                    detail=verification_trace[-1]["issues"][0]))

    # Шаг 4б. Разбор судебных актов (если приложены к досье)
    company_label = (
        (profile.short_name or profile.full_name)
        if profile
        else (card_data.get("shortName") or meta.get("company_name") or f"ИНН {target_inn}")
    )
    court_path = dossier_dir / "court_cases.json"
    court_acts: list[dict[str, Any]] = strict_json(court_path.read_text(encoding="utf-8")) if court_path.exists() else []
    court_facts: list[CourtFact] = []
    if court_acts:
        with tel.stage("court_extraction"):
            for act in court_acts:
                try:
                    court_facts.append(_extract_court_fact(mode, act, target_inn, company_label, llm_kwargs))
                except ModelError as exc:
                    if mode == "hybrid":
                        tel.fallbacks.append("court_extraction")
                        court_facts.append(parse_court_act_deterministic(act, target_inn, company_label))
                    else:
                        warnings.append(ReviewIssue(code="COURT_EXTRACTION_FAILED", action="escalate", detail=str(exc)))

    # Шаги 5–6. Сверка, правила риска, черновик (пересчитываются после каждого перезапуска)
    expected_pairs = [(c, yr) for c in TARGET_CODES for yr in target_periods]
    review_trace: list[dict[str, Any]] = []
    escalations: list[dict[str, Any]] = []

    def build_outputs() -> tuple[list, list, str]:
        with tel.stage("reconcile_and_risks"):
            # Оставляем в ожидаемых парах те, которые реально есть хотя бы в одном из источников
            present_pairs = [
                pair
                for pair in expected_pairs
                if any((f.line_code, f.period) == pair for f in reg_facts)
                or any((f.line_code, f.period) == pair for f in doc_facts)
            ]
            if online_inn and doc_digest:
                # ИНН из запроса или ответа модели не доказывает принадлежность документа.
                header = doc_digest.get("detected_company_inn")
                for fact in doc_facts:
                    if not header:
                        fact.identity_status = "unverified"
                    elif header != target_inn:
                        fact.identity_status = "mismatch"
                        fact.inn = header
            rec = reconcile_facts(target_inn, doc_facts, reg_facts, present_pairs)
            rks = evaluate_risk_rules(
                target_inn, profile, doc_facts, reg_facts, rec, court_facts, source_statuses, is_scan_without_text=is_scan
            )
        with tel.stage("memo"):
            memo = render_credit_memo_markdown(
                target_inn, profile, source_statuses, doc_facts, reg_facts, rec, court_facts, rks,
                verification_trace, review_trace, escalations,
            )
        return rec, rks, memo

    reconciliation, risks, memo_md = build_outputs()

    # Шаг 7. Финальный контролёр результата (внешний цикл)
    review_status = "accepted"
    for review_round in range(1, max_review_rounds + 2):
        with tel.stage("review"):
            issues = review_result(
                mode="deterministic" if tel.cache_errors or any(c.error for c in tel.llm_calls) else mode,
                target_inn=target_inn,
                target_periods=target_periods,
                digest=doc_digest,
                doc_facts=doc_facts,
                reconciliation=reconciliation,
                court_facts=court_facts,
                court_acts=court_acts,
                risks=risks,
                memo_markdown=memo_md,
            )
        if doc_digest and not is_scan and not doc_facts:
            issues.append(ReviewIssue("EMPTY_EXTRACTION", "escalate", "Из документа не удалось извлечь показатели."))
        if doc_facts and max(f.period for f in doc_facts) != int(target_year):
            issues.append(ReviewIssue("PERIOD_MISMATCH", "escalate",
                                      f"Последний год в документе отличается от отчётного года {target_year}."))
        issues.extend(warnings)
        actionable = [i for i in issues if i.action in ("rerun", "rerender")]
        round_entry: dict[str, Any] = {
            "round": review_round,
            "issues": [i.to_dict() for i in issues],
            "actions": [],
        }
        review_trace.append(round_entry)
        if not actionable:
            break
        if review_round > max_review_rounds:
            # Лимит перезапусков исчерпан: оставшиеся замечания уходят аналитику
            review_status = "unresolved"
            for i in actionable:
                escalations.append({"code": i.code, "detail": f"Не снято после {max_review_rounds} перезапусков: {i.detail}"})
            break

        reran = _apply_review_actions(
            actionable,
            round_entry,
            mode=mode,
            digest=doc_digest,
            target_inn=target_inn,
            target_periods=target_periods,
            company_label=company_label,
            court_acts=court_acts,
            llm_kwargs=llm_kwargs,
            doc_facts=doc_facts,
            court_facts=court_facts,
            next_attempt=len(verification_trace) + 1,
        )
        doc_facts = reran["doc_facts"]
        if reran["changed"]:
            review_status = "fixed_by_rerun"
        reconciliation, risks, memo_md = build_outputs()
        if not reran["any_action_ran"]:
            # Перезапуск невозможен (нет кэша/сети): не крутим цикл впустую
            review_status = "unresolved"
            for i in actionable:
                escalations.append({"code": i.code, "detail": i.detail})
            break

    # Эскалации аналитику из последнего раунда
    last_issues = review_trace[-1]["issues"] if review_trace else []
    for i in last_issues:
        if i["action"] == "escalate":
            escalations.append({"code": i["code"], "detail": i["detail"]})
    if escalations and review_status != "unresolved":
        review_status = "accepted_with_escalations"

    # Итоговый черновик с полным журналом контролёра
    with tel.stage("memo"):
        memo_md = render_credit_memo_markdown(
            target_inn, profile, source_statuses, doc_facts, reg_facts, reconciliation, court_facts, risks,
            verification_trace, review_trace, escalations,
        )
    if doc_path is not None and not doc_facts:
        scope = "Показатели документа не извлечены. Документальная сверка не выполнена."
    elif registry_document:
        scope = "Проверка согласованности PDF и JSON ГИР БО. Оба представления из одного источника."
    elif doc_path is None:
        scope = "Предварительный анализ по ИНН. Документ заёмщика не предоставлен."
    elif not reg_facts:
        scope = "Нет данных ГИР БО для сверки. Показатели документа не подтверждены реестром."
    elif any(f.identity_status == "mismatch" for f in doc_facts):
        scope = "Чужой ИНН. Сверка заблокирована."
    elif any(f.identity_status == "unverified" for f in doc_facts):
        scope = "Предварительная сверка. Принадлежность документа не подтверждена."
    else:
        scope = "Сверка предоставленного документа с ГИР БО."
    counts = {
        "extracted": sum(f.value_rub is not None for f in doc_facts),
        "matched": sum(r.status == "match" for r in reconciliation),
        "mismatched": sum(r.status == "mismatch" for r in reconciliation),
        "unavailable": sum(r.status == "not_comparable" for r in reconciliation),
    }
    counts["compared"] = counts["matched"] + counts["mismatched"]
    notes = [scope]
    if meta.get("is_synthetic"):
        notes.insert(0, "Синтетическое демонстрационное досье.")
    if tel.cache_errors:
        notes.append("Ответ модели отсутствует в кэше или повреждён. Сетевой запрос не выполнялся.")
    if any(c.error for c in tel.llm_calls):
        notes.append("При обращении к модели возникла ошибка. Подробности в диагностике.")
    if tel.fallbacks:
        notes.append("Запускался резервный парсер. Проверьте полноту извлечения.")
    financial_source = reg_facts or [f for f in doc_facts if f.identity_status == "verified"]
    values = {(f.line_code, f.period): f.value_rub for f in financial_source}
    current = int(target_year)
    for code, label in (("2110", "Выручка"), ("2400", "Чистая прибыль")):
        before, after = values.get((code, current - 1)), values.get((code, current))
        if before is not None and after is not None:
            source = "ГИР БО" if reg_facts else "документ"
            change = f"{after - before:+,}".replace(",", " ")
            notes.append(f"{label} · {source} · изменение за {current} год к {current - 1} году {change} ₽.")
    heading, body = memo_md.split("\n", 1)
    summary = "\n".join(f"> {note}" for note in notes)
    memo_md = f"{heading}\n\n{summary}\n\nСтатус контролёра: {review_status}\n{body}"
    tel.finish()

    return {
        "notes": notes,
        "counts": counts,
        "target_year": target_year,
        "dossier_id": meta.get("dossier_id") or dossier_dir.name,
        "target_inn": target_inn,
        "company_name": company_label,
        "mode": mode,
        "provider": provider,
        "llm_model": llm_model if mode != "deterministic" else None,
        "is_scan_without_text": is_scan,
        "profile": profile.to_dict() if profile else None,
        "source_statuses": [s.to_dict() for s in source_statuses],
        "document_facts": [f.to_dict() for f in doc_facts],
        "registry_facts": [f.to_dict() for f in reg_facts],
        "reconciliation": [r.to_dict() for r in reconciliation],
        "court_facts": [c.to_dict() for c in court_facts],
        "risks": [rk.to_dict() for rk in risks],
        "verification_trace": verification_trace,
        "review_status": review_status,
        "review_trace": review_trace,
        "escalations": escalations,
        "telemetry": tel.summary(),
        "credit_memo_markdown": memo_md,
    }


def _apply_review_actions(
    actionable: list[ReviewIssue],
    round_entry: dict[str, Any],
    *,
    mode: str,
    digest: dict[str, Any] | None,
    target_inn: str,
    target_periods: list[int],
    company_label: str,
    court_acts: list[dict[str, Any]],
    llm_kwargs: dict[str, Any],
    doc_facts: list[ExtractedFact],
    court_facts: list[CourtFact],
    next_attempt: int,
) -> dict[str, Any]:
    """Перезапускает шаги, на которые указал контролёр, и возвращает обновлённые факты."""
    changed = False
    any_action_ran = False
    tel: RunTelemetry = llm_kwargs["telemetry"]

    fin_issues = [i for i in actionable if i.target_step == "financial_extraction"]

    # В режиме hybrid сначала резервный табличный парсер: он бесплатный, а его значения
    # проходят ту же проверку привязки к строке, году и странице, что и ответ LLM
    if fin_issues and digest is not None and mode == "hybrid":
        slots = {i.slot for i in fin_issues if i.slot is not None}
        det_facts = parse_bfo_document_deterministic(digest, target_inn, TARGET_CODES)
        doc_facts, outcomes = merge_rerun_facts(doc_facts, det_facts, slots, digest, target_periods)
        tel.fallbacks.append("review_financial")
        closed = {tuple(o["slot"]) for o in outcomes if o["result"] in ("fixed", "filled")}
        round_entry["actions"].append(
            {
                "step": "financial_extraction",
                "extractor": "deterministic_fallback",
                "slots": sorted([list(s) for s in slots]),
                "outcomes": outcomes,
            }
        )
        changed = changed or bool(closed)
        any_action_ran = True
        fin_issues = [i for i in fin_issues if i.slot not in closed]

    # Перезапуск извлечения показателей — один вызов LLM на все оставшиеся замечания раунда
    if fin_issues and digest is not None:
        feedback = " ".join(i.feedback or i.detail for i in fin_issues)
        slots = {i.slot for i in fin_issues if i.slot is not None}
        action: dict[str, Any] = {"step": "financial_extraction", "extractor": "llm", "slots": sorted([list(s) for s in slots])}
        try:
            with tel.stage("financial_extraction"):
                rerun_facts, _meta = extract_financial_facts_llm(
                    digest,
                    target_inn,
                    target_periods,
                    target_codes=TARGET_CODES,
                    verifier_feedback=feedback,
                    attempt=next_attempt,
                    trigger="review_rerun",
                    **llm_kwargs,
                )
            doc_facts, outcomes = merge_rerun_facts(doc_facts, rerun_facts, slots, digest, target_periods)
            action["outcomes"] = outcomes
            changed = changed or any(o["result"] in ("fixed", "filled") for o in outcomes)
            any_action_ran = True
        except RuntimeError as exc:  # нет кэша в офлайн-режиме
            action["skipped"] = str(exc)
        round_entry["actions"].append(action)

    # Перезапуск разбора судебных актов с замечанием
    acts_by_case = {a.get("case_number"): a for a in court_acts}
    for issue in [i for i in actionable if i.target_step == "court_extraction"]:
        act = acts_by_case.get(issue.case_number)
        idx = next((k for k, cf in enumerate(court_facts) if cf.case_number == issue.case_number), None)
        action = {"step": "court_extraction", "case_number": issue.case_number}
        if act is None or idx is None:
            action["skipped"] = "act_not_found"
            round_entry["actions"].append(action)
            continue
        try:
            with tel.stage("court_extraction"):
                new_cf = _extract_court_fact(
                    mode, act, target_inn, company_label, llm_kwargs,
                    feedback=issue.feedback, attempt=2, trigger="review_rerun",
                )
            old = court_facts[idx]
            court_facts[idx] = new_cf
            action["outcome"] = {
                "old": {"role": old.company_role, "awarded": old.awarded_against_target_rub, "identity": old.identity_status},
                "new": {"role": new_cf.company_role, "awarded": new_cf.awarded_against_target_rub, "identity": new_cf.identity_status},
            }
            changed = changed or action["outcome"]["old"] != action["outcome"]["new"]
            any_action_ran = True
        except RuntimeError as exc:
            action["skipped"] = str(exc)
        round_entry["actions"].append(action)

    # Пересборка черновика — детерминированная, выполняется в build_outputs()
    if any(i.action == "rerender" for i in actionable):
        round_entry["actions"].append({"step": "memo", "outcome": "rerendered"})
        any_action_ran = True

    return {"doc_facts": doc_facts, "changed": changed, "any_action_ran": any_action_ran}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dossier", type=Path, required=True, help="Папка с материалами досье")
    parser.add_argument("--mode", choices=("llm", "deterministic", "hybrid"), default="llm")
    parser.add_argument("--check-registry-pdf", action="store_true", help="Сопоставить PDF и JSON ГИР БО")
    parser.add_argument("--online-inn", type=str, default=None, help="Скачать ЕГРЮЛ и ГИР БО по ИНН перед запуском")
    parser.add_argument("--cache-dir", type=Path, default=None, help="Папка кэша ответов LLM")
    parser.add_argument("--cache-only", action="store_true", help="Читать ответы LLM только из сохранённого кэша")
    parser.add_argument("--model", default=DEFAULT_LLM_MODEL, help="Имя модели (по умолчанию CREDITLENS_LLM_MODEL)")
    parser.add_argument("--llm-url", default=DEFAULT_OLLAMA_URL, help="Адрес LLM-сервера (по умолчанию CREDITLENS_OLLAMA_URL)")
    parser.add_argument("--provider", choices=("ollama", "openai"), default=DEFAULT_PROVIDER)
    parser.add_argument("--max-review-rounds", type=int, default=2, help="Сколько раз контролёр может перезапустить шаги")
    parser.add_argument("--out", type=Path, default=None, help="Путь для сохранения JSON-результата")
    args = parser.parse_args()

    result = run_dossier_pipeline(
        args.dossier,
        mode=args.mode,
        online_inn=args.online_inn,
        check_registry_pdf=args.check_registry_pdf,
        cache_dir=args.cache_dir,
        ollama_url=args.llm_url,
        llm_model=args.model,
        provider=args.provider,
        allow_cache_only=args.cache_only,
        max_review_rounds=args.max_review_rounds,
    )
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(result["credit_memo_markdown"])
    t = result["telemetry"]
    print(
        f"[затраты] LLM-вызовов: {t['llm_calls']} (живых {t['llm_calls_live']}, из кэша {t['llm_calls_cached']}), "
        f"токенов: {t['total_tokens']} (вход {t['prompt_tokens']}, выход {t['completion_tokens']}; {', '.join(t['tokens_sources']) or '—'}), "
        f"время прогона: {t['wall_seconds']:.2f} с, время генерации LLM: {t['llm_seconds'] if t['llm_seconds'] is not None else 'н/д'} с"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
