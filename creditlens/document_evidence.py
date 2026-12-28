"""Проверка ссылок на оригинал документа при оценке валидационной выборки."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from creditlens.contracts import ExtractedFact, strict_json, to_rubles
from creditlens.preprocess import build_document_digest
from creditlens.review import check_fact_grounding


def document_counts(
    directory: Path,
    ground_truth: dict[str, Any],
    prediction: dict[str, Any],
) -> tuple[int, int]:
    """Перечитать исходник и проверить каждый факт по странице, строке и колонке."""
    claims = prediction.get("document_facts") or []
    if not claims:
        return 0, 0
    try:
        meta = strict_json((directory / "dossier_meta.json").read_bytes())
        doc = directory / meta["borrower_document"]
        url = meta.get("borrower_document_url") or f"local://{directory.name}/{doc.name}"
        digest = build_document_digest(doc, url)
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        # При недоступном файле исходные ссылки остаются в знаменателе.
        return len(claims), 0

    expected = {
        (e["line_code"], e["period"]): e
        for e in ground_truth.get("expected_document_facts") or []
        if e.get("expected_value_rub") is not None
    }
    periods = meta.get("target_periods") or sorted({year for _, year in expected}, reverse=True)
    verified = 0
    for claim in claims:
        try:
            fact = ExtractedFact(**claim)
            ref = expected[(fact.line_code, fact.period)]
            page = ref.get("expected_page")
            if (
                type(page) is int
                and page > 0
                and fact.source_id == doc.name
                and fact.source_url == f"{url}#page={page}"
                and fact.locator == f"{doc.name}, стр. {page}, строка {fact.line_code}"
                and fact.sha256 == digest["sha256"]
                and fact.inn == digest["detected_company_inn"]
                and fact.identity_status == ref.get("expected_identity_status", "verified")
                and fact.unit == digest["detected_unit"]
                and type(fact.value) is int
                and fact.value_rub == to_rubles(fact.value, fact.unit)
                and check_fact_grounding(fact, digest, periods) == "grounded"
            ):
                verified += 1
        except (ValueError, KeyError, TypeError):
            continue
    return len(claims), verified
