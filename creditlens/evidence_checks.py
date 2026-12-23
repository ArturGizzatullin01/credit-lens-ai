"""Проверка ссылок на оригинальные файлы при оценке валидационной выборки."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from creditlens.contracts import SourceError, strict_json
from creditlens.ingest import select_girbo_report


def registry_evidence(directory: Path, inn: str) -> set[tuple[Any, ...]]:
    """Независимо от расчёта дельт восстановить допустимые ссылки и суммы из JSON."""
    path = directory / "girbo_bfo.json"
    if not path.exists():
        return set()
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    data = strict_json(raw.decode("utf-8"))
    card = strict_json((directory / "girbo_card.json").read_text(encoding="utf-8"))
    synthetic = strict_json((directory / "dossier_meta.json").read_text(encoding="utf-8")).get("is_synthetic")
    evidence = set()
    for row in data:
        period = row["period"]
        try:
            _, corr, _ = select_girbo_report(card, data, inn, period)
        except SourceError:
            continue
        ident = corr["id"]
        url = (f"local://girbo_bfo.json#period={period}" if synthetic
               else f"https://bo.nalog.gov.ru/download/bfo/pdf/{ident}")
        for code in ("2110", "2400", "1300", "1600"):
            form = corr.get("balance" if code.startswith("1") else "financialResult") or {}
            for column, year in (("current", int(period)), ("previous", int(period) - 1)):
                value = form.get(column + code)
                if value is not None:
                    locator = f"period={period}, correctionVersion={corr.get('correctionVersion')}, {column}{code}"
                    evidence.add((inn, code, year, int(value) * 1000, sha, url, f"{path.name}:bfo_id={ident}", locator))
    return evidence


def registry_counts(directory: Path, inn: str, prediction: dict[str, Any]) -> tuple[int, int]:
    history = prediction.get("girbo_history") or {}
    fields = ("inn", "line_code", "period", "value_rub", "sha256", "source_url", "source_id", "locator")
    claims = {
        tuple(f.get(field) for field in fields)
        for f in [*prediction.get("registry_facts", []), *history.get("annual_facts", [])]
    }
    if not claims:
        return 0, 0
    return len(claims), len(claims & registry_evidence(directory, inn))
