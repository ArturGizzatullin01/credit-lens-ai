"""Два годовых отчёта ГИР БО и независимая сверка их пересекающегося периода."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from creditlens.contracts import ExtractedFact, SourceError, SourceStatus, strict_json
from creditlens.ingest import GIRBO_BASE, latest_girbo_year, select_girbo_report
from creditlens.preprocess import METRIC_NAMES, parse_girbo_correction


def read_registry(
    directory: Path,
    source: SourceStatus,
    target_year: str | None,
    expected_inn: str | None,
) -> tuple[dict[str, Any], Any, str | None]:
    """Игнорирует старые файлы после сетевого отказа, сверяет хэш читаемой выгрузки."""
    card: dict[str, Any] = {}
    if source.state != "found":
        return card, [], target_year
    try:
        card_path = directory / "girbo_card.json"
        if not card_path.exists():
            raise SourceError("not_checked", "missing_card", "Нет карточки для проверки ИНН")
        try:
            raw_card = strict_json(card_path.read_bytes())
        except (OSError, ValueError) as exc:
            raise SourceError(
                "needs_review", "invalid_card", "Не удалось прочитать карточку ГИР БО"
            ) from exc
        if not isinstance(raw_card, dict) or not raw_card.get("inn"):
            raise SourceError("needs_review", "invalid_card", "Некорректная карточка ГИР БО")
        if expected_inn and raw_card["inn"] != expected_inn:
            raise SourceError("needs_review", "inn_mismatch", "ИНН карточки не совпал с запросом")
        card = raw_card
        raw = (directory / "girbo_bfo.json").read_bytes()
        checksum = hashlib.sha256(raw).hexdigest()
        if source.sha256 and source.sha256 != checksum:
            raise SourceError(
                "needs_review", "checksum_mismatch", "Содержимое ГИР БО изменилось после выгрузки"
            )
        source.sha256 = checksum
        bfo = strict_json(raw)
        return card, bfo, target_year or latest_girbo_year(bfo)
    except SourceError as exc:
        source.state, source.error_code, source.last_error = exc.state, exc.code, str(exc)
    except (OSError, ValueError):
        source.state, source.error_code = "needs_review", "invalid_bfo"
        source.last_error = "Не удалось прочитать выгрузку ГИР БО"
    return card, [], target_year


def girbo_history(
    card: dict[str, Any],
    bfo: Any,
    source: SourceStatus,
    inn: str,
    year: int,
    codes: tuple[str, ...],
    *,
    synthetic: bool = False,
) -> tuple[list[ExtractedFact], dict[str, Any]]:
    """Сверка документа использует колонки отчёта Y. Сверка публикаций идёт отдельно."""
    reports: list[dict[str, Any]] = []
    annual_facts: list[ExtractedFact] = []
    primary: list[ExtractedFact] = []
    for period in (year, year - 1):
        report: dict[str, Any] = {
            "year": period,
            "state": source.state,
            "source_url": None,
            "correction_id": None,
            "correction_version": None,
            "knd": None,
            "error_code": source.error_code,
            "last_error": source.last_error,
        }
        reports.append(report)
        if source.state != "found":
            report["last_error"] = source.last_error or "Нет выгрузки ГИР БО для проверки"
            continue
        try:
            if not card:
                raise SourceError("not_checked", "missing_card", "Нет карточки для проверки ИНН")
            _, correction, _ = select_girbo_report(card, bfo, inn, str(period))
            if period != year and correction["id"] == reports[0]["correction_id"]:
                raise SourceError(
                    "needs_review", "duplicate_id", "Годовые отчёты имеют одинаковый ID"
                )
            facts = parse_girbo_correction(
                card,
                correction,
                str(period),
                "girbo_bfo.json",
                source.sha256 or "",
                codes,
                include_previous=period == year,
            )
        except SourceError as exc:
            report.update(state=exc.state, error_code=exc.code, last_error=str(exc))
            continue
        url = (
            f"local://girbo_bfo.json#period={period}"
            if synthetic
            else f"{GIRBO_BASE}/download/bfo/pdf/{correction['id']}"
        )
        report.update(
            state="found",
            correction_id=correction["id"],
            correction_version=correction.get("correctionVersion"),
            knd=correction.get("knd"),
            source_url=url,
        )
        for fact in facts:
            fact.source_url = url
            if fact.period == period:
                annual_facts.append(fact)
        if period == year:
            primary = facts

    comparative = {f.line_code: f.value_rub for f in primary if f.period == year - 1}
    annual = {f.line_code: f.value_rub for f in annual_facts if f.period == year - 1}
    comparisons = []
    for code in codes:
        a, b = annual.get(code), comparative.get(code)
        delta = b - a if a is not None and b is not None else None
        comparisons.append(
            {
                "line_code": code,
                "metric": METRIC_NAMES[code],
                "period": year - 1,
                "annual_value_rub": a,
                "comparative_value_rub": b,
                "delta_rub": delta,
                "status": "not_comparable" if delta is None else "mismatch" if delta else "match",
            }
        )
    return primary, {
        "reports": reports,
        "annual_facts": [f.to_dict() for f in annual_facts],
        "comparisons": comparisons,
    }


def history_findings(history: dict[str, Any]) -> list[tuple[str, str]]:
    """Задания аналитику, без приписывания заёмщику расхождений внутри ГИР БО."""
    findings = []
    for report in history["reports"]:
        if report["state"] != "found":
            findings.append(
                ("GIRBO_REPORT_UNAVAILABLE", f"ГИР БО {report['year']} — {report['last_error']}")
            )
    missing = []
    for row in history["comparisons"]:
        if row["status"] == "mismatch":
            findings.append(
                (
                    "GIRBO_COMPARATIVE_DIFFERENCE",
                    f"ГИР БО за {row['period']} год, строка {row['line_code']}. "
                    "Уточнить причину различия между двумя публикациями реестра.",
                )
            )
        elif row["status"] == "not_comparable":
            missing.append(row["line_code"])
    if missing and not any(r["state"] != "found" for r in history["reports"]):
        findings.append(
            (
                "GIRBO_INCOMPLETE",
                "Для межгодовой сверки не хватает данных по строкам " + ", ".join(missing),
            )
        )
    return findings


def render_history(history: dict[str, Any]) -> list[str]:
    def rubles(amount: int | None) -> str:
        return "н/д" if amount is None else f"{amount:,}".replace(",", " ")

    current, previous = history["reports"]
    lines = [
        "### 3.1. Сверка двух годовых отчётов ГИР БО",
        "",
        f"Документ выше сверяется с колонками отчёта за {current['year']} год. "
        "Ниже сопоставлены две публикации реестра. Разница сама по себе не означает ошибку "
        "заёмщика.",
        "",
    ]
    for report in history["reports"]:
        if report["state"] == "found":
            version = report["correction_version"]
            details = (
                f"[отчёт {report['correction_id']}]({report['source_url']}), "
                f"версия {version if version is not None else 'н/д'}, КНД {report['knd'] or 'н/д'}"
            )
        else:
            details = f"`{report['state']}` — {report['last_error']}"
        lines.append(f"- {report['year']} — {details}")
    lines.extend(
        [
            "",
            f"| Строка | Отчёт {previous['year']}, ₽ | За {previous['year']} в отчёте "
            f"{current['year']}, ₽ | Разница, ₽ | Статус |",
            "|---|---:|---:|---:|---|",
        ]
    )
    for row in history["comparisons"]:
        lines.append(
            f"| {row['line_code']} {row['metric']} | {rubles(row['annual_value_rub'])} | "
            f"{rubles(row['comparative_value_rub'])} | {rubles(row['delta_rub'])} | "
            f"`{row['status']}` |"
        )
    return lines + [""]
