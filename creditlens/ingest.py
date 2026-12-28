"""Сетевая выгрузка и офлайн-приём источников (ЕГРЮЛ, ГИР БО, локальные досье).

Не обходит CAPTCHA, 401/403/474 и антибот-защиту; фиксирует явный SourceStatus.
"""

from __future__ import annotations

import datetime
import hashlib
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from creditlens.contracts import SourceError, SourceStatus, strict_json

GIRBO_BASE = "https://bo.nalog.gov.ru"
EGRUL_BASE = "https://egrul.nalog.ru"
MAX_BYTES = 12_000_000
SOURCE_SECONDS = 120


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


def _remaining(deadline: float) -> float:
    budget = deadline - time.monotonic()
    if budget <= 0:
        raise TimeoutError("Истёк бюджет времени источника")
    return min(20.0, budget)


def _object_value(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SourceError("needs_review", "unexpected_shape", "Ожидался JSON-объект источника")
    return value


def _object_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or any(not isinstance(x, dict) for x in value):
        raise SourceError("needs_review", "unexpected_shape", "Ожидался массив объектов источника")
    return value


def _token_value(value: Any) -> str:
    if not isinstance(value, str) or not value or not value.isascii() or not value.isalnum():
        raise SourceError("needs_review", "invalid_token", "Некорректный токен запроса сайта")
    return value


def latest_girbo_year(bfo: Any) -> str:
    """Выбирает последний год в выгрузке, не опираясь на порядок записей."""
    years = [
        row["period"]
        for row in _object_list(bfo)
        if isinstance(row.get("period"), str) and re.fullmatch(r"[1-9][0-9]{3}", row["period"])
    ]
    if not years:
        raise SourceError("not_found", "missing_period", "Не найдено годовых периодов")
    return max(years)


def select_girbo_report(
    card: Any,
    bfo: Any,
    inn: str,
    target_year: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Выбирает отчётный период и единственную опубликованную финансовую корректировку."""
    card_obj = _object_value(card)
    if card_obj.get("inn") != inn:
        raise SourceError("needs_review", "inn_mismatch", "ИНН карточки не совпал с запросом")
    rows = _object_list(bfo)
    if not rows:
        raise SourceError("not_found", "empty_bfo", "В ГИР БО нет записей отчётности")
    if target_year is None:
        target_year = latest_girbo_year(rows)
    # Ошибка формата в одной форме не должна блокировать проверку другого года.
    if any(
        type(row.get("period")) is not str and str(row.get("period")) == target_year for row in rows
    ):
        raise SourceError("needs_review", "unexpected_shape", "Некорректный тип периода отчётности")
    if not re.fullmatch(r"[1-9][0-9]{3}", target_year):
        raise SourceError("needs_review", "invalid_period", "Ожидался четырёхзначный год")

    annuals = [row for row in rows if row.get("period") == target_year]
    if not annuals:
        if any(not isinstance(row.get("period"), str) for row in rows):
            raise SourceError(
                "needs_review", "unexpected_shape", "Невозможно определить год одной из форм"
            )
        raise SourceError("not_found", "missing_period", f"Отчёт за {target_year} год не найден")
    if len(annuals) != 1:
        raise SourceError(
            "needs_review", "ambiguous_period", f"Несколько отчётов за {target_year} год"
        )
    annual = annuals[0]
    if annual.get("published", True) is not True:
        raise SourceError(
            "needs_review", "unpublished_report", f"Отчёт за {target_year} год не опубликован"
        )
    if _object_value(annual.get("organizationInfo")).get("inn") != inn:
        raise SourceError("needs_review", "inn_mismatch", "ИНН отчётности не совпал с запросом")

    corrections = []
    for item in _object_list(annual.get("typeCorrections")):
        corr = item.get("correction")
        if corr is None:
            continue
        corr_obj = _object_value(corr)
        if corr_obj.get("financialResult"):
            corrections.append(corr_obj)
    if not corrections:
        raise SourceError("not_found", "missing_financial_result", "В отчёте нет формы 0710002")
    pub_num = annual.get("publishedCorrectionNumber")
    if pub_num is not None:
        if type(pub_num) is not int or pub_num < 0:
            raise SourceError("needs_review", "invalid_version", "Некорректный номер публикации")
        corrections = [c for c in corrections if c.get("correctionVersion") == pub_num]
        if not corrections:
            raise SourceError(
                "needs_review", "unpublished_correction", "Нет опубликованной корректировки"
            )
    if len(corrections) != 1:
        raise SourceError(
            "needs_review", "ambiguous_correction", "Неоднозначная корректировка ГИР БО"
        )
    correction = corrections[0]
    version = correction.get("correctionVersion")
    if version is not None and (type(version) is not int or version < 0):
        raise SourceError("needs_review", "invalid_version", "Некорректная версия корректировки")
    _object_value(correction["financialResult"])
    if correction.get("balance") is not None:
        _object_value(correction["balance"])

    if _object_value(correction.get("bfoOrganizationInfo")).get("inn") != inn:
        raise SourceError("needs_review", "inn_mismatch", "ИНН внутри корректировки не совпал")
    if type(correction.get("id")) is not int or correction["id"] <= 0:
        raise SourceError("needs_review", "invalid_id", "Некорректный ID корректировки")
    return annual, correction, target_year


def http_request(url: str, data: bytes | None = None, *, deadline: float | None = None) -> bytes:
    deadline = deadline if deadline is not None else time.monotonic() + SOURCE_SECONDS
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "Mozilla/5.0"})
    chunks: list[bytes] = []
    size = 0
    with urllib.request.urlopen(req, timeout=_remaining(deadline)) as resp:
        header = resp.headers.get("Content-Length")
        if header is not None and (not header.isdecimal() or int(header) > MAX_BYTES):
            raise SourceError("unavailable", "invalid_length", "Недопустимый Content-Length")
        while True:
            _remaining(deadline)
            chunk = resp.read1(min(65536, MAX_BYTES + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > MAX_BYTES:
                raise SourceError(
                    "unavailable", "response_too_large", "Ответ превышает лимит 12 МБ"
                )
            if header is not None and size == int(header):
                break
        if header is not None and size != int(header):
            raise SourceError("unavailable", "incomplete_body", "Ответ получен не полностью")
    return b"".join(chunks)


def get_json_checked(url: str, data: bytes | None = None, *, deadline: float | None = None) -> Any:
    body = http_request(url, data, deadline=deadline)
    if body.lstrip().startswith(b"<"):
        raise SourceError("needs_review", "html_or_xml", "Получен HTML/XML вместо JSON")
    try:
        result = strict_json(body)
    except (ValueError, UnicodeError) as exc:
        raise SourceError("needs_review", "invalid_json", "Некорректный JSON источника") from exc
    if not isinstance(result, (dict, list)):
        raise SourceError("needs_review", "unexpected_shape", "Ожидался JSON-объект или массив")
    if isinstance(result, dict):
        if result.get("captchaRequired") is True:
            raise SourceError("needs_review", "captcha", "Сайт запросил CAPTCHA; обход запрещён")
        if (
            any(result.get(k) for k in ("ERROR", "ERRORS", "error", "errors"))
            or result.get("status") == "error"
        ):
            raise SourceError("needs_review", "provider_error", "Источник сообщил об ошибке")
    return result


def save_pdf_checked(path: Path, url: str, *, deadline: float | None = None) -> str:
    content = http_request(url, deadline=deadline)
    if not content.startswith(b"%PDF-") or not content.rstrip().endswith(b"%%EOF"):
        raise SourceError("unavailable", "incomplete_pdf", "PDF не содержит маркеров %PDF- и %%EOF")
    path.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def fetch_company_online(
    inn: str, out_dir: Path, target_year: str | None = None, *, download_pdf: bool = True
) -> list[SourceStatus]:
    """Скачивает карточку/JSON/PDF ГИР БО и PDF выписки ЕГРЮЛ по ИНН."""
    if not re.fullmatch(r"\d{10}", inn):
        raise ValueError(f"Ожидался 10-значный ИНН юрлица, получено: {inn!r}")
    out_dir.mkdir(parents=True, exist_ok=True)
    statuses: list[SourceStatus] = []

    # 1. ГИР БО
    checked_at = utc_now_iso()
    try:
        deadline = time.monotonic() + SOURCE_SECONDS
        q = urllib.parse.urlencode({"query": inn, "page": 0})
        search = _object_value(
            get_json_checked(
                f"{GIRBO_BASE}/advanced-search/organizations/search?{q}", deadline=deadline
            )
        )
        rows = _object_list(search.get("content") or [])
        if not rows and search.get("totalElements") == 0:
            raise SourceError("not_found", "company_not_found", "Поиск ГИР БО завершён: 0 записей")
        matches = []
        for row in rows:
            val = row.get("inn")
            if isinstance(val, str):
                norm = re.sub(r"</?strong>", "", val, flags=re.I)
                if norm == inn:
                    matches.append(row)
        if not matches:
            raise SourceError(
                "needs_review", "no_exact_match", "Точное совпадение ИНН не найдено в выдаче"
            )
        if len(matches) > 1:
            raise SourceError(
                "needs_review", "ambiguous_company", "Найдено несколько карточек с этим ИНН"
            )
        org_id = matches[0].get("id")
        if type(org_id) is not int or org_id <= 0:
            raise SourceError("needs_review", "invalid_id", "Некорректный ID карточки ГИР БО")

        card = _object_value(
            get_json_checked(f"{GIRBO_BASE}/nbo/organizations/{org_id}", deadline=deadline)
        )
        bfo = get_json_checked(f"{GIRBO_BASE}/nbo/organizations/{org_id}/bfo/", deadline=deadline)
        if card.get("inn") != inn or card.get("id") != org_id:
            raise SourceError(
                "needs_review", "card_mismatch", "Карточка ГИР БО не совпала с запросом"
            )
        period = target_year or latest_girbo_year(bfo)
        if not re.fullmatch(r"[1-9][0-9]{3}", period):
            raise SourceError("needs_review", "invalid_period", "Ожидался четырёхзначный год")

        (out_dir / "girbo_card.json").write_text(
            json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        bfo_path = out_dir / "girbo_bfo.json"
        bfo_path.write_text(json.dumps(bfo, ensure_ascii=False, indent=2), encoding="utf-8")

        statuses.append(
            SourceStatus(
                source="ГИР БО ФНС",
                state="found",
                checked_at=checked_at,
                artifact_path=bfo_path.name,
                sha256=sha256_file(bfo_path),
                source_url=f"{GIRBO_BASE}/organizations-card/{org_id}",
                details={"organization_id": org_id, "period": period},
            )
        )
        # Отказ одного PDF не отменяет выгрузку JSON и проверку второго года.
        for year in (period, str(int(period) - 1)) if download_pdf else ():
            label = f"ГИР БО ФНС PDF {year}"
            try:
                _, corr, _ = select_girbo_report(card, bfo, inn, year)
                pdf_path = out_dir / f"girbo_{year}.pdf"
                pdf_url = f"{GIRBO_BASE}/download/bfo/pdf/{corr['id']}"
                pdf_sha = save_pdf_checked(pdf_path, pdf_url, deadline=deadline)
                details = {
                    "period": year,
                    "correction_id": corr["id"],
                    "correction_version": corr.get("correctionVersion"),
                    "pdf_file": pdf_path.name,
                    "pdf_sha256": pdf_sha,
                    "pdf_url": pdf_url,
                }
                statuses.append(
                    SourceStatus(
                        label, "found", checked_at, pdf_path.name, pdf_sha, pdf_url, details=details
                    )
                )
                if year == period:
                    statuses[0].details.update(details)
            except Exception as exc:
                statuses.append(_exception_to_status(label, checked_at, exc))
    except Exception as exc:
        statuses.append(_exception_to_status("ГИР БО ФНС", checked_at, exc))

    # 2. ЕГРЮЛ
    checked_at = utc_now_iso()
    try:
        deadline = time.monotonic() + SOURCE_SECONDS
        body = urllib.parse.urlencode(
            {"query": inn, "region": "", "PreventChromeAutocomplete": ""}
        ).encode()
        search = _object_value(get_json_checked(f"{EGRUL_BASE}/", body, deadline=deadline))
        search_token = _token_value(search.get("t"))
        rows_egrul = None
        for attempt in range(8):
            res = _object_value(
                get_json_checked(f"{EGRUL_BASE}/search-result/{search_token}", deadline=deadline)
            )
            st = res.get("status")
            if st in ("wait", "pending"):
                if attempt < 7:
                    time.sleep(min(1.0, _remaining(deadline)))
                continue
            if "rows" in res:
                rows_egrul = _object_list(res["rows"])
                break
            raise SourceError(
                "needs_review", "unexpected_status", f"Неизвестный статус поиска ЕГРЮЛ: {st!r}"
            )
        if rows_egrul is None:
            raise SourceError(
                "unavailable", "poll_exhausted", "Поиск ЕГРЮЛ не завершился за 8 попыток"
            )
        if not rows_egrul:
            raise SourceError(
                "not_found", "company_not_found", "Поиск ЕГРЮЛ завершён без совпадений"
            )
        exact = [r for r in rows_egrul if r.get("i") == inn]
        if len(exact) != 1:
            raise SourceError(
                "needs_review", "ambiguous_company", "Неоднозначное совпадение ИНН в ЕГРЮЛ"
            )
        vyp_token = _token_value(exact[0].get("t"))
        _object_value(get_json_checked(f"{EGRUL_BASE}/vyp-request/{vyp_token}", deadline=deadline))
        saved_sha = None
        egrul_pdf = out_dir / f"egrul_{inn}.pdf"
        for attempt in range(8):
            st_obj = _object_value(
                get_json_checked(f"{EGRUL_BASE}/vyp-status/{vyp_token}", deadline=deadline)
            )
            if st_obj.get("status") == "ready":
                saved_sha = save_pdf_checked(
                    egrul_pdf, f"{EGRUL_BASE}/vyp-download/{vyp_token}", deadline=deadline
                )
                break
            if st_obj.get("status") not in ("wait", "pending"):
                raise SourceError(
                    "needs_review", "unexpected_status", "Неизвестный статус выписки ЕГРЮЛ"
                )
            if attempt < 7:
                time.sleep(min(1.0, _remaining(deadline)))
        if saved_sha is None:
            raise SourceError(
                "unavailable", "poll_exhausted", "Выписка ЕГРЮЛ не подготовлена за 8 попыток"
            )
        statuses.append(
            SourceStatus(
                source="ЕГРЮЛ ФНС",
                state="found",
                checked_at=checked_at,
                artifact_path=egrul_pdf.name,
                sha256=saved_sha,
                source_url="https://egrul.nalog.ru/",
                details={"ogrn_hint": exact[0].get("o"), "short_name_hint": exact[0].get("c")},
            )
        )
    except Exception as exc:
        statuses.append(_exception_to_status("ЕГРЮЛ ФНС", checked_at, exc))

    (out_dir / "fetch_status.json").write_text(
        json.dumps([s.to_dict() for s in statuses], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return statuses


def _exception_to_status(source: str, checked_at: str, exc: Exception) -> SourceStatus:
    if isinstance(exc, SourceError):
        return SourceStatus(
            source=source,
            state=exc.state,
            checked_at=checked_at,
            error_code=exc.code,
            last_error=str(exc),
        )
    if isinstance(exc, urllib.error.HTTPError):
        code = exc.code
        exc.close()
        return SourceStatus(
            source=source,
            state="unavailable",
            checked_at=checked_at,
            error_code=f"http_{code}",
            last_error=f"HTTP {code}",
        )
    if isinstance(exc, (TimeoutError, OSError, urllib.error.URLError, http.client.HTTPException)):
        return SourceStatus(
            source=source,
            state="unavailable",
            checked_at=checked_at,
            error_code=type(exc).__name__,
            last_error=str(exc),
        )
    return SourceStatus(
        source=source,
        state="needs_review",
        checked_at=checked_at,
        error_code=type(exc).__name__,
        last_error=str(exc),
    )


def load_offline_sources(dossier_dir: Path) -> list[SourceStatus]:
    """Читает сохранённые статусы источников досье или формирует их по наличию файлов."""
    status_file = dossier_dir / "source_statuses.json"
    fetch_file = dossier_dir / "fetch_status.json"
    if fetch_file.exists():
        saved = [SourceStatus(**row) for row in strict_json(fetch_file.read_bytes())]
        return saved + _external_statuses(dossier_dir, utc_now_iso())
    if status_file.exists():
        raw = strict_json(status_file.read_text(encoding="utf-8"))
        return [SourceStatus(**row) for row in raw]

    now = utc_now_iso()
    statuses: list[SourceStatus] = []
    bfo = dossier_dir / "girbo_bfo.json"
    if bfo.exists():
        statuses.append(
            SourceStatus(
                source="ГИР БО ФНС",
                state="found",
                checked_at=now,
                artifact_path=bfo.name,
                sha256=sha256_file(bfo),
                source_url="https://bo.nalog.gov.ru/",
            )
        )
    else:
        statuses.append(SourceStatus(source="ГИР БО ФНС", state="not_checked", checked_at=now))

    egrul_files = sorted(dossier_dir.glob("egrul_*.pdf"))
    if egrul_files:
        ef = egrul_files[0]
        statuses.append(
            SourceStatus(
                source="ЕГРЮЛ ФНС",
                state="found",
                checked_at=now,
                artifact_path=ef.name,
                sha256=sha256_file(ef),
                source_url="https://egrul.nalog.ru/",
            )
        )
    else:
        statuses.append(SourceStatus(source="ЕГРЮЛ ФНС", state="not_checked", checked_at=now))

    return statuses + _external_statuses(dossier_dir, now)


def _external_statuses(dossier_dir: Path, now: str) -> list[SourceStatus]:
    statuses: list[SourceStatus] = []
    for ext_source in ("КАД Арбитр", "ФССП", "ЕФРСБ / Федресурс", "Реестр залогов ФНП"):
        if ext_source == "КАД Арбитр" and (dossier_dir / "court_cases.json").exists():
            cf = dossier_dir / "court_cases.json"
            statuses.append(
                SourceStatus(
                    source=ext_source,
                    state="found",
                    checked_at=now,
                    artifact_path=cf.name,
                    sha256=sha256_file(cf),
                    details={"mode": "uploaded_acts"},
                )
            )
        else:
            statuses.append(
                SourceStatus(
                    source=ext_source,
                    state="not_integrated",
                    checked_at=now,
                    last_error="Автоматическая проверка не подключена. Проверить вручную.",
                )
            )
    return statuses
