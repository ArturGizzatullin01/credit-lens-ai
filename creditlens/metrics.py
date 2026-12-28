"""Расчёт первичных метрик качества CreditLens AI по схеме главы 4 (Яков).

Метрики:
1. Точность извлечения показателей (отдельно для PDF с текстовым слоем и для сканов без OCR).
2. Обнаружение расхождений с ГИР БО: Recall и Precision (с сохранением абсолютных чисел TP/FP/FN).
3. Обнаружение маркеров риска: Recall и Precision.
4. Разбор судебных дел: точность ролей, сумм взыскания с заёмщика и статуса ИНН.
5. Подтверждаемость утверждений (доля фактов с валидным локатором страницы/реестра, где реально
   присутствует строка).
6. Полнота заключения (доля обязательных фактов и рисков, отражённых в черновике).
7. Критические ошибки (чужой ИНН присоединён к профилю, перепутана роль ответчика/третьего лица,
   пропуск критического риска).
8. Затраты: токены LLM и время исполнения на досье, доля затрат на повторы циклов самопроверки,
   работа финального контролёра (`efficiency`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from creditlens.document_evidence import document_counts
from creditlens.evidence_checks import registry_counts
from creditlens.telemetry import describe_distribution


def _safe_ratio(num: int, den: int) -> float | None:
    return round((num / den) * 100.0, 2) if den > 0 else None


def _detection_metrics(groups: list[dict[str, int]]) -> dict[str, int | float | None]:
    """Суммировать наблюдения по группам до расчёта полноты и точности."""
    totals = {key: sum(group[key] for group in groups) for key in ("tp", "fp", "fn")}
    tp = totals["tp"]
    return {
        **totals,
        "recall_pct": _safe_ratio(tp, tp + totals["fn"]),
        "precision_pct": _safe_ratio(tp, tp + totals["fp"]),
        "target_recall_pct": 90.0,
        "target_precision_pct": 85.0,
    }


def evaluate_dataset_runs(
    ground_truth_list: list[dict[str, Any]],
    predictions_by_id: dict[str, dict[str, Any]],
    dossiers_root: Path,
) -> dict[str, Any]:
    """Сравнивает результаты прогона пайплайна по всем досье с эталонной разметкой."""
    # Счётчики 1: Извлечение показателей из документа заёмщика
    ext_text_total = 0
    ext_text_correct = 0
    ext_scan_total = 0
    ext_scan_correct = 0
    hallucinated_on_missing = 0
    missing_slots_checked = 0

    controls = {
        group: {
            "dossiers": 0,
            "discrepancies": {"tp": 0, "fp": 0, "fn": 0},
            "risks": {"tp": 0, "fp": 0, "fn": 0},
        }
        for group in ("real_regression", "synthetic")
    }

    # Счётчики 4: Судебные дела
    court_total = 0
    court_role_ok = 0
    court_amount_ok = 0
    court_identity_ok = 0

    # Счётчики 5: Подтверждаемость утверждений (verifiability)
    claims_total = 0
    claims_verified = 0

    # Счётчики 6: Полнота заключения
    completeness_total = 0
    completeness_hit = 0

    # Счётчики 7: Критические ошибки
    critical_errors: list[dict[str, Any]] = []
    per_dossier_summary: list[dict[str, Any]] = []

    for gt in ground_truth_list:
        did = gt["dossier_id"]
        pred = predictions_by_id[did]
        is_scan_gt = bool(gt.get("is_scan_without_text", False))

        pred_doc_map = {(f["line_code"], f["period"]): f for f in pred.get("document_facts") or []}

        # 1. Оценка извлечения из документа
        d_ext_ok = 0
        d_ext_tot = 0
        for exp in gt.get("expected_document_facts") or []:
            key = (exp["line_code"], exp["period"])
            got = pred_doc_map.get(key)
            if exp["expected_value_rub"] is None:
                missing_slots_checked += 1
                if got is not None and got.get("value_rub") is not None:
                    hallucinated_on_missing += 1
                continue

            d_ext_tot += 1
            if is_scan_gt:
                ext_scan_total += 1
            else:
                ext_text_total += 1

            if (
                got is not None
                and got.get("value_rub") is not None
                and abs(int(got["value_rub"]) - int(exp["expected_value_rub"])) <= 1_000
                and got.get("identity_status") == exp.get("expected_identity_status", "verified")
            ):
                d_ext_ok += 1
                if is_scan_gt:
                    ext_scan_correct += 1
                else:
                    ext_text_correct += 1
            else:
                if exp.get("is_key_metric", True) and not is_scan_gt:
                    critical_errors.append(
                        {
                            "dossier_id": did,
                            "type": "key_metric_extraction_error",
                            "detail": (
                                f"Строка {key[0]} ({key[1]}): ожидалось "
                                f"{exp['expected_value_rub']} руб. "
                                f"({exp.get('expected_identity_status')}), получено "
                                f"{got.get('value_rub') if got else None} "
                                f"({got.get('identity_status') if got else None})"
                            ),
                        }
                    )

        # Проверка критической ошибки чужого ИНН (присоединение чужого документа как verified)
        for f in pred.get("document_facts") or []:
            if f["inn"] != gt["target_inn"] and f.get("identity_status") == "verified":
                critical_errors.append(
                    {
                        "dossier_id": did,
                        "type": "foreign_inn_accepted_as_verified",
                        "detail": (
                            f"Чужой ИНН {f['inn']} помечен verified для заявки {gt['target_inn']}"
                        ),
                    }
                )

        # 2. Оценка обнаружения расхождений (mismatch)
        gt_mismatches = {
            (r["line_code"], r["period"])
            for r in gt.get("expected_reconciliation") or []
            if r["status"] == "mismatch"
        }
        pred_mismatches = {
            (r["line_code"], r["period"])
            for r in pred.get("reconciliation") or []
            if r["status"] == "mismatch"
        }

        # 3. Оценка обнаружения рисков
        gt_risks = set(gt.get("expected_risk_codes") or [])
        pred_risks = {r["code"] for r in pred.get("risks") or []}

        control = controls["synthetic" if gt.get("is_synthetic") else "real_regression"]
        control["dossiers"] += 1
        for key, expected, actual in (
            ("discrepancies", gt_mismatches, pred_mismatches),
            ("risks", gt_risks, pred_risks),
        ):
            control[key]["tp"] += len(actual & expected)
            control[key]["fp"] += len(actual - expected)
            control[key]["fn"] += len(expected - actual)

        for crit_code in gt.get("critical_risk_codes") or []:
            if crit_code not in pred_risks:
                critical_errors.append(
                    {
                        "dossier_id": did,
                        "type": "missed_critical_risk",
                        "detail": f"Пропущен критический риск {crit_code}",
                    }
                )

        # 4. Оценка судебных дел
        pred_courts = {c["case_number"]: c for c in pred.get("court_facts") or []}
        for exp_c in gt.get("expected_court_facts") or []:
            court_total += 1
            got_c = pred_courts.get(exp_c["case_number"])
            if not got_c:
                critical_errors.append(
                    {
                        "dossier_id": did,
                        "type": "missing_court_case",
                        "detail": exp_c["case_number"],
                    }
                )
                continue
            if got_c["company_role"] == exp_c["company_role"]:
                court_role_ok += 1
            else:
                critical_errors.append(
                    {
                        "dossier_id": did,
                        "type": "wrong_court_role",
                        "detail": (
                            f"{exp_c['case_number']}: ожидалось {exp_c['company_role']}, получено "
                            f"{got_c['company_role']}"
                        ),
                    }
                )
            awarded = got_c.get("awarded_against_target_rub")
            expected = exp_c["awarded_against_target_rub"]
            if awarded == expected:
                court_amount_ok += 1
            if got_c["identity_status"] == exp_c["identity_status"]:
                court_identity_ok += 1

        # 5. Подтверждаемость утверждений (проверка реального наличия страницы и строки в источнике)
        total, verified = document_counts(dossiers_root / did, gt, pred)
        claims_total += total
        claims_verified += verified
        total, verified = registry_counts(dossiers_root / did, gt["target_inn"], pred)
        claims_total += total
        claims_verified += verified

        # 6. Полнота черновика заключения
        memo_text = pred.get("credit_memo_markdown") or ""
        req_tokens = gt.get("required_memo_substrings") or []
        for tok in req_tokens:
            completeness_total += 1
            if str(tok) in memo_text:
                completeness_hit += 1

        tel = pred.get("telemetry") or {}
        per_dossier_summary.append(
            {
                "dossier_id": did,
                "llm_calls": tel.get("llm_calls", 0),
                "total_tokens": tel.get("total_tokens", 0),
                "prompt_tokens": tel.get("prompt_tokens", 0),
                "completion_tokens": tel.get("completion_tokens", 0),
                "wall_seconds": tel.get("wall_seconds"),
                "llm_seconds": tel.get("llm_seconds"),
                "review_status": pred.get("review_status"),
                "target_inn": gt["target_inn"],
                "scenario": gt.get("scenario", ""),
                "is_scan": is_scan_gt,
                "doc_extraction": f"{d_ext_ok}/{d_ext_tot}",
                "mismatches_expected": len(gt_mismatches),
                "mismatches_found": len(pred_mismatches),
                "risks_expected": sorted(gt_risks),
                "risks_found": sorted(pred_risks),
                "verifier_attempts": len(pred.get("verification_trace") or []),
            }
        )

    ext_all_total = ext_text_total + ext_scan_total
    ext_all_correct = ext_text_correct + ext_scan_correct

    return {
        "dossiers_count": len(ground_truth_list),
        "by_origin": controls,
        "extraction": {
            "text_pdf_correct": ext_text_correct,
            "text_pdf_total": ext_text_total,
            "text_pdf_accuracy_pct": _safe_ratio(ext_text_correct, ext_text_total),
            "scan_pdf_correct": ext_scan_correct,
            "scan_pdf_total": ext_scan_total,
            "scan_pdf_accuracy_pct": _safe_ratio(ext_scan_correct, ext_scan_total),
            "overall_correct": ext_all_correct,
            "overall_total": ext_all_total,
            "overall_accuracy_pct": _safe_ratio(ext_all_correct, ext_all_total),
            "missing_slots_checked": missing_slots_checked,
            "hallucinated_on_missing": hallucinated_on_missing,
            "target_threshold_pct": 95.0,
        },
        "discrepancy_detection": _detection_metrics(
            [g["discrepancies"] for g in controls.values()]
        ),
        "risk_detection": _detection_metrics([g["risks"] for g in controls.values()]),
        "court_cases": {
            "total": court_total,
            "role_correct": court_role_ok,
            "role_accuracy_pct": _safe_ratio(court_role_ok, court_total),
            "awarded_amount_correct": court_amount_ok,
            "awarded_amount_accuracy_pct": _safe_ratio(court_amount_ok, court_total),
            "identity_status_correct": court_identity_ok,
            "identity_accuracy_pct": _safe_ratio(court_identity_ok, court_total),
        },
        "claim_verifiability": {
            "verified_claims": claims_verified,
            "total_claims": claims_total,
            "verifiability_pct": _safe_ratio(claims_verified, claims_total),
            "target_threshold_pct": 95.0,
        },
        "memo_completeness": {
            "present_items": completeness_hit,
            "required_items": completeness_total,
            "completeness_pct": _safe_ratio(completeness_hit, completeness_total),
            "target_threshold_pct": 90.0,
        },
        "critical_errors": {
            "count": len(critical_errors),
            "target_max": 0,
            "items": critical_errors,
        },
        "efficiency": summarize_efficiency(predictions_by_id),
        "per_dossier": per_dossier_summary,
    }


def summarize_efficiency(predictions_by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Затраты прогона: токены и время на досье, накладные расходы циклов проверки."""
    tels = {did: (p.get("telemetry") or {}) for did, p in predictions_by_id.items()}
    calls = [c for t in tels.values() for c in t.get("calls") or []]
    total_tokens = sum(c.get("total_tokens") or 0 for c in calls)

    def tokens_where(pred) -> int:
        return sum(c.get("total_tokens") or 0 for c in calls if pred(c))

    retry_tokens = tokens_where(lambda c: c.get("trigger") == "verifier_retry")
    review_tokens = tokens_where(lambda c: c.get("trigger") == "review_rerun")
    reply_chars = sum(c.get("reply_chars") or 0 for c in calls)
    thinking_chars = sum(c.get("thinking_chars") or 0 for c in calls)
    llm_seconds_known = [
        t["llm_seconds"] for t in tels.values() if t.get("llm_seconds") is not None
    ]

    statuses: dict[str, int] = {}
    reruns = 0
    for p in predictions_by_id.values():
        st = p.get("review_status") or "n/a"
        statuses[st] = statuses.get(st, 0) + 1
        reruns += sum(len(r.get("actions") or []) for r in p.get("review_trace") or [])

    dropped: dict[str, int] = {}
    for p in predictions_by_id.values():
        for step in p.get("verification_trace") or []:
            for reason, cnt in (step.get("dropped_items") or {}).items():
                dropped[reason] = dropped.get(reason, 0) + cnt

    return {
        "llm_calls": len(calls),
        "llm_calls_live": sum(1 for c in calls if not c.get("from_cache")),
        "tokens_sources": sorted({c.get("tokens_source") for c in calls if c.get("tokens_source")}),
        "prompt_tokens": sum(c.get("prompt_tokens") or 0 for c in calls),
        "completion_tokens": sum(c.get("completion_tokens") or 0 for c in calls),
        "total_tokens": total_tokens,
        "tokens_per_dossier": describe_distribution(
            [float(t.get("total_tokens") or 0) for t in tels.values()]
        ),
        "llm_calls_per_dossier": describe_distribution(
            [float(t.get("llm_calls") or 0) for t in tels.values()]
        ),
        "verifier_retry_tokens": retry_tokens,
        "verifier_retry_share_pct": round(retry_tokens / total_tokens * 100, 2)
        if total_tokens
        else None,
        "review_rerun_tokens": review_tokens,
        "review_rerun_share_pct": round(review_tokens / total_tokens * 100, 2)
        if total_tokens
        else None,
        "thinking_share_of_reply_chars_pct": round(thinking_chars / reply_chars * 100, 2)
        if reply_chars
        else None,
        "context_truncated_calls": sum(1 for c in calls if c.get("context_truncated")),
        "schema_dropped_items": dropped,
        "pipeline_wall_seconds_per_dossier": describe_distribution(
            [float(t["wall_seconds"]) for t in tels.values() if t.get("wall_seconds") is not None]
        ),
        "llm_seconds_per_dossier": describe_distribution([float(x) for x in llm_seconds_known]),
        "llm_seconds_known_for_dossiers": len(llm_seconds_known),
        "review_status_counts": statuses,
        "review_actions_total": reruns,
    }
