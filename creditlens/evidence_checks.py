"""Проверка ссылок на оригинальные файлы при оценке валидационной выборки."""

from __future__ import annotations

import hashlib
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from creditlens.contracts import SourceError, strict_json
from creditlens.ingest import select_girbo_report


def registry_evidence(directory: Path, inn: str, years: set[str]) -> set[tuple[Any, ...]]:
    """Независимо от расчёта дельт восстановить допустимые ссылки и суммы из JSON."""
    path = directory / "girbo_bfo.json"
    if not path.exists():
        return set()
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    data = strict_json(raw.decode("utf-8"))
    card = strict_json((directory / "girbo_card.json").read_text(encoding="utf-8"))
    synthetic = strict_json((directory / "dossier_meta.json").read_text(encoding="utf-8")).get(
        "is_synthetic"
    )
    evidence = set()
    for period in years:
        try:
            _, corr, _ = select_girbo_report(card, data, inn, period)
        except SourceError:
            continue
        ident = corr["id"]
        url = (
            f"local://girbo_bfo.json#period={period}"
            if synthetic
            else f"https://bo.nalog.gov.ru/download/bfo/pdf/{ident}"
        )
        for code in ("2110", "2400", "1300", "1600"):
            form = corr.get("balance" if code.startswith("1") else "financialResult") or {}
            for column, year in (("current", int(period)), ("previous", int(period) - 1)):
                value = form.get(column + code)
                if value is not None:
                    try:
                        amount = Decimal(str(value))
                        if (
                            not amount.is_finite()
                            or amount.adjusted() > 30
                            or amount != amount.to_integral_value()
                        ):
                            continue
                    except InvalidOperation:
                        continue
                    locator = (
                        f"period={period}, correctionVersion={corr.get('correctionVersion')}, "
                        f"{column}{code}"
                    )
                    evidence.add(
                        (
                            inn,
                            code,
                            year,
                            int(amount) * 1000,
                            sha,
                            url,
                            f"{path.name}:bfo_id={ident}",
                            locator,
                        )
                    )
    return evidence


def registry_counts(directory: Path, inn: str, prediction: dict[str, Any]) -> tuple[int, int]:
    history = prediction.get("girbo_history") or {}
    fields = (
        "inn",
        "line_code",
        "period",
        "value_rub",
        "sha256",
        "source_url",
        "source_id",
        "locator",
    )
    claims = {
        tuple(f.get(field) for field in fields)
        for f in [*prediction.get("registry_facts", []), *history.get("annual_facts", [])]
    }
    if not claims:
        return 0, 0
    try:
        meta = strict_json((directory / "dossier_meta.json").read_text(encoding="utf-8"))
        year = int(meta["target_year"])
        sources = registry_evidence(directory, inn, {str(year), str(year - 1)})
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return len(claims), 0
    return len(claims), len(claims & sources)
