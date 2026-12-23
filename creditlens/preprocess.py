"""Предобработка документов и детерминированный разбор ЕГРЮЛ, ГИР БО и PDF БФО.

Отвечает за:
1. Извлечение постраничного текста из PDF через Poppler pdftotext (или чтение .txt).
2. Разбор выписки ЕГРЮЛ PDF (ОГРН, ИНН, наименование, статус, дата регистрации, руководитель).
3. Разбор структурированного JSON ГИР БО в канонические факты (баланс 0710001 + ОФР 0710002).
4. Детерминированный разбор текстового PDF/фрагмента бухгалтерской отчётности (БФО),
   включая фильтр ИНН аудитора на титульном листе, числа с пробелами-разделителями тысяч
   и отрицательные суммы в круглых скобках.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from creditlens.contracts import (
    CompanyProfile,
    ExtractedFact,
    SourceError,
    normalize_unit,
    strict_json,
    to_rubles,
)
from creditlens.ingest import select_girbo_report, utc_now_iso

METRIC_NAMES: dict[str, str] = {
    "2110": "Выручка",
    "2400": "Чистая прибыль (убыток)",
    "1600": "Активы всего (Баланс)",
    "1300": "Капитал и резервы",
    "1400": "Долгосрочные обязательства",
    "1500": "Краткосрочные обязательства",
}

FORM_BY_CODE: dict[str, str] = {
    "2110": "0710002",
    "2400": "0710002",
    "1600": "0710001",
    "1300": "0710001",
    "1400": "0710001",
    "1500": "0710001",
}


def extract_pdf_pages(pdf_path: Path, max_pages: int = 20) -> list[str]:
    """Возвращает список текстов страниц PDF (индекс 0 = страница 1) через pdftotext."""
    binary = shutil.which("pdftotext")
    if binary is None:
        raise RuntimeError("Не найден Poppler pdftotext для чтения PDF")
    pdf_bytes = pdf_path.read_bytes()
    result = subprocess.run(
        [binary, "-f", "1", "-l", str(max_pages), "-layout", "-", "-"],
        input=pdf_bytes,
        capture_output=True,
        check=True,
        timeout=30,
    )
    raw_text = result.stdout.decode("utf-8", errors="replace")
    # Poppler завершает каждый лист знаком FF. Пустой лист внутри PDF тоже
    # занимает физический номер, а после последнего FF нового листа нет.
    return raw_text.removesuffix("\f").split("\f") if raw_text else []


def parse_egrul_pdf(
    pdf_path: Path,
    expected_inn: str,
    girbo_card: dict[str, Any] | None = None,
) -> CompanyProfile:
    """Извлекает профиль компании из выписки ЕГРЮЛ PDF и сверяет ИНН с заявкой."""
    sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    pages = extract_pdf_pages(pdf_path, max_pages=10)
    full_text = "\n\f\n".join(pages)
    page1 = next((p for p in pages if p.strip()), "")

    # На стр. 1 ОГРН и ИНН в шапке ФНС печатает через пробелы: "ИНН 7 7 1 4 4 2 6 3 9 7"
    spaced_inn = re.search(r"ИНН\s+((?:\d\s*){10})(?!\s*\d)", page1)
    found_inn = re.sub(r"\s+", "", spaced_inn.group(1)) if spaced_inn else None
    if not found_inn:
        plain_inn = re.search(r"\bИНН\s+(\d{10})\b", full_text)
        found_inn = plain_inn.group(1) if plain_inn else None

    spaced_ogrn = re.search(r"ОГРН\s+((?:\d\s*){13})(?!\s*\d)", page1)
    found_ogrn = re.sub(r"\s+", "", spaced_ogrn.group(1)) if spaced_ogrn else None
    if not found_ogrn:
        plain_ogrn = re.search(r"\bОГРН\s+(\d{13})\b", full_text)
        found_ogrn = plain_ogrn.group(1) if plain_ogrn else None

    identity_status = "verified" if found_inn == expected_inn else ("mismatch" if found_inn else "unverified")

    reg_date_match = re.search(r"Дата регистрации\s+(\d{2}\.\d{2}\.\d{4})", full_text)
    reg_date = reg_date_match.group(1) if reg_date_match else None

    # Руководитель (Фамилия / Имя / Отчество и Должность)
    fio_match = re.search(
        r"Фамилия\s+([А-ЯЁ\-]+)\s+Имя\s+([А-ЯЁ\-]+)(?:\s+Отчество\s+([А-ЯЁ\-]+))?",
        full_text,
    )
    director_name = None
    if fio_match:
        parts = [p for p in fio_match.groups() if p]
        director_name = " ".join(parts).title()

    title_match = re.search(r"\bДолжность\s+([^\r\n]+)", full_text)
    director_title = title_match.group(1).strip() if title_match else None

    short_match = re.search(r"Сокращенное наименование на русском\s+([^\r\n]+)", full_text)
    short_name = short_match.group(1).strip() if short_match else None

    is_liquidated = bool(re.search(r"Сведения о прекращении юридического лица", full_text))
    status = "Прекратило деятельность" if is_liquidated else "Действующее"

    card = girbo_card or {}
    full_name = card.get("fullName") or short_name or f"ЮЛ ИНН {expected_inn}"
    if not short_name:
        short_name = card.get("shortName")

    okved_obj = card.get("okved2") if isinstance(card.get("okved2"), dict) else {}
    cap = card.get("authorizedCapital")
    cap_rub = int(cap) if isinstance(cap, (int, float)) else None

    address_parts = [
        card.get("index"),
        card.get("region"),
        card.get("city"),
        card.get("street"),
        card.get("house"),
    ]
    address = ", ".join(str(x) for x in address_parts if x) or None

    return CompanyProfile(
        inn=found_inn or expected_inn,
        ogrn=found_ogrn or card.get("ogrn"),
        full_name=full_name,
        short_name=short_name,
        status=status,
        registration_date=reg_date or card.get("registrationDate"),
        address=address,
        director_name=director_name,
        director_title=director_title,
        okved_code=okved_obj.get("id"),
        okved_name=okved_obj.get("name"),
        authorized_capital_rub=cap_rub,
        source_id=pdf_path.name,
        source_locator=f"{pdf_path.name}#page=1-2",
        sha256=sha,
        identity_status=identity_status,
    )


def parse_girbo_json_facts(
    card_path: Path,
    bfo_path: Path,
    expected_inn: str,
    target_year: str | None = None,
    codes: tuple[str, ...] = ("2110", "2400", "1600", "1300"),
) -> list[ExtractedFact]:
    """Преобразует JSON ГИР БО в список эталонных фактов реестра (в тыс. руб. и руб.)."""
    card = strict_json(card_path.read_text(encoding="utf-8"))
    bfo = strict_json(bfo_path.read_text(encoding="utf-8"))
    sha = hashlib.sha256(bfo_path.read_bytes()).hexdigest()
    _, corr, period_str = select_girbo_report(card, bfo, expected_inn, target_year)
    return parse_girbo_correction(card, corr, period_str, bfo_path.name, sha, codes)


def parse_girbo_correction(
    card: dict[str, Any],
    corr: dict[str, Any],
    period_str: str,
    filename: str,
    sha: str,
    codes: tuple[str, ...],
    *,
    include_previous: bool = True,
) -> list[ExtractedFact]:
    """Разбирает выбранную и проверенную корректировку одной годовой формы."""
    expected_inn = card["inn"]
    cur_year = int(period_str)
    prev_year = cur_year - 1
    org_id = card.get("id")
    corr_id = corr.get("id")
    url = f"https://bo.nalog.gov.ru/organizations-card/{org_id}"
    now = utc_now_iso()

    fr = corr.get("financialResult") or {}
    bal = corr.get("balance") or {}

    facts: list[ExtractedFact] = []
    columns = [("current", cur_year)]
    if include_previous:
        columns.append(("previous", prev_year))
    for code in codes:
        form = FORM_BY_CODE[code]
        block = fr if form == "0710002" else bal
        for prefix, yr in columns:
            raw_val = block.get(f"{prefix}{code}")
            if raw_val is None:
                continue
            try:
                amount = Decimal(str(raw_val))
                if not amount.is_finite() or amount.adjusted() > 30 or amount != amount.to_integral_value():
                    raise InvalidOperation
                val_int = int(amount)
            except InvalidOperation as exc:
                raise SourceError("needs_review", "invalid_amount",
                                  f"Некорректная сумма в поле {prefix}{code} за {period_str} год") from exc
            facts.append(
                ExtractedFact(
                    fact_id=f"reg_{corr_id}_{code}_{yr}",
                    inn=expected_inn,
                    metric=METRIC_NAMES[code],
                    form=form,
                    line_code=code,
                    period=yr,
                    value=val_int,
                    unit="тыс. руб.",
                    value_rub=to_rubles(val_int, "тыс. руб."),
                    source_id=f"{filename}:bfo_id={corr_id}",
                    source_kind="registry_girbo_json",
                    source_url=url,
                    locator=f"period={period_str}, correctionVersion={corr.get('correctionVersion')}, {prefix}{code}",
                    retrieved_at=now,
                    sha256=sha,
                    identity_status="verified",
                )
            )
    return facts


def extract_company_inn_from_pages(pages: list[str]) -> tuple[str | None, list[str]]:
    """Находит ИНН отчитывающейся организации на титульном листе, отсекая ИНН аудитора."""
    if not pages:
        return None, []
    p1 = pages[0]
    # В форме КНД 0710099 / ГИР БО первый ИНН до блока аудитора принадлежит самой компании
    auditor_pos = len(p1)
    m_aud = re.search(r"аудитор", p1, flags=re.I)
    if m_aud:
        auditor_pos = m_aud.start()

    head_part = p1[:auditor_pos]
    all_inns = re.findall(r"(?:ИНН|налогоплательщика)\s*[:№]?\s*(\d{10}(?:\d{2})?)", p1, flags=re.I)
    company_inns = re.findall(
        r"(?:ИНН|налогоплательщика)\s*[:№]?\s*(\d{10})\b", head_part, flags=re.I
    )
    if company_inns:
        return company_inns[0], all_inns
    ten_digit = [x for x in all_inns if len(x) == 10]
    return (ten_digit[0] if len(ten_digit) == 1 else None), all_inns


def _parse_table_numbers(tail: str) -> list[int | None]:
    """Разбирает колонки чисел БФО вида '1 061 635   760 054   -' или '(13 333)  15 911'."""
    # Разделяем колонки двумя и более пробелами или табуляцией
    raw_cols = [c.strip() for c in re.split(r"\s{2,}|\t+", tail.strip()) if c.strip()]
    if len(raw_cols) == 1 and " " in raw_cols[0]:
        # Fallback для компактного фрагмента без двойных пробелов: '337759 365255' или '(13333) 15911'
        compact = raw_cols[0].split()
        if all(re.fullmatch(r"(?:-|\(\d+\)|-?\d+)", tok) for tok in compact):
            raw_cols = compact

    parsed: list[int | None] = []
    for col in raw_cols:
        if col in ("-", "—", "–"):
            parsed.append(None)
            continue
        neg = False
        cleaned = col
        if cleaned.startswith("(") and cleaned.endswith(")"):
            neg = True
            cleaned = cleaned[1:-1].strip()
        elif cleaned.startswith("-"):
            neg = True
            cleaned = cleaned[1:].strip()
        digits = re.sub(r"[\s\u00a0]+", "", cleaned)
        if not digits.isdigit():
            continue
        num = int(digits)
        parsed.append(-num if neg else num)
    return parsed


_TEXT_PAGE = re.compile(
    r"^[ \t]*(?:===[ \t]*СТРАНИЦА[ \t]+([+-]?\d+)[ \t]*===|page[ \t]*=[ \t]*([+-]?\d+))[ \t]*$",
    re.MULTILINE | re.IGNORECASE,
)


def _numbered_text_pages(raw: str) -> list[tuple[int, str]]:
    """Сохраняет номера листов в выборке, включая пропуски и неполный первый лист."""
    markers = list(_TEXT_PAGE.finditer(raw))
    if not markers:
        return [(1, raw)]
    pages: list[tuple[int, str]] = []
    seen: set[int] = set()
    for idx, marker in enumerate(markers):
        number = int(marker.group(1) or marker.group(2))
        if number <= 0 or number in seen:
            raise ValueError(f"Исправьте номер страницы {number}. Нужны уникальные положительные номера.")
        seen.add(number)
        end = markers[idx + 1].start() if idx + 1 < len(markers) else len(raw)
        pages.append((number, raw[marker.end():end]))
    # Вставка из UI может начинаться с ИНН и единиц до первого маркера.
    prefix = raw[:markers[0].start()]
    if prefix.strip():
        if 1 in seen:
            first = next(i for i, (n, _) in enumerate(pages) if n == 1)
            pages[first] = (1, prefix + pages[first][1])
        else:
            pages.insert(0, (1, prefix))
    return pages


def build_document_digest(
    doc_path: Path,
    source_url: str | None = None,
) -> dict[str, Any]:
    """Готовит компактный страничный дайджест документа компании (текстового PDF или .txt)
    для передачи и в детерминированный парсер, и в LLM.
    """
    sha = hashlib.sha256(doc_path.read_bytes()).hexdigest()
    if doc_path.suffix.lower() == ".pdf":
        numbered = list(enumerate(extract_pdf_pages(doc_path, max_pages=15), start=1))
        pages = [text for _, text in numbered]
        is_scan = len("".join(pages).strip()) < 80
    else:
        raw = doc_path.read_text(encoding="utf-8-sig")
        numbered = _numbered_text_pages(raw)
        pages = [text for _, text in numbered]
        is_scan = len(raw.strip()) < 40

    company_inn, all_inns = extract_company_inn_from_pages([p for p in pages if p.strip()])
    # Ищем единицу измерения по документу
    full_text = "\n".join(pages)
    unit = "тыс. руб."
    unit_m = re.search(r"Единица\s+измерения\s*[:\-]?\s*(тыс\.?\s*руб\.?|млн\.?\s*руб\.?|руб\.?|тыс\.?\s*₽|млн\.?\s*₽)", full_text, flags=re.I)
    if unit_m:
        unit = normalize_unit(unit_m.group(1).replace("млн.", "млн"))

    url = source_url or f"local://{doc_path.name}"
    relevant_pages: list[dict[str, Any]] = []
    for number, ptext in numbered:
        has_codes = bool(re.search(r"\b(?:1100|1200|1300|1400|1500|1600|2110|2120|2200|2300|2400)\b", ptext))
        if (not relevant_pages and ptext.strip()) or has_codes:
            relevant_pages.append({"page": number, "text": ptext})

    return {
        "file_name": doc_path.name,
        "sha256": sha,
        "source_url": url,
        "is_scan_without_text": is_scan,
        "detected_company_inn": company_inn,
        "all_detected_inns": all_inns,
        "detected_unit": unit,
        "page_count": len(pages),
        "page_numbers": [number for number, _ in numbered],
        "relevant_pages": relevant_pages,
    }


def parse_bfo_document_deterministic(
    digest: dict[str, Any],
    expected_inn: str,
    target_codes: tuple[str, ...] = ("2110", "2400", "1600", "1300"),
    target_periods: list[int] | None = None,
) -> list[ExtractedFact]:
    """Детерминированно разбирает формы 0710001 (Баланс) и 0710002 (ОФР) по страничному дайджесту."""
    if digest.get("is_scan_without_text"):
        return []

    doc_inn = digest.get("detected_company_inn")
    if doc_inn is None:
        id_status = "unverified"
    elif doc_inn == expected_inn:
        id_status = "verified"
    else:
        id_status = "mismatch"

    unit = digest["detected_unit"]
    base_url = digest["source_url"]
    sha = digest["sha256"]
    file_name = digest["file_name"]
    now = utc_now_iso()

    facts: list[ExtractedFact] = []
    seen_keys: set[tuple[str, int]] = set()
    current_years: list[int] = []

    for pinfo in digest["relevant_pages"]:
        page_num = pinfo["page"]
        lines = pinfo["text"].splitlines()
        for idx, line in enumerate(lines):
            # Проверяем заголовки годов таблицы: "на 31 декабря 2025 г.", "2024 года", "2023 год", "За 2025 г."
            has_row_code = bool(re.search(r"\b(1300|1400|1500|1600|2110|2400)\b", line))
            if not has_row_code and any(kw in line.lower() for kw in ("декабря", "код", "за 20")):
                extra_lines = [line]
                for offset in (1, 2):
                    if idx + offset < len(lines) and not re.search(r"\b(1300|1400|1500|1600|2110|2400)\b", lines[idx + offset]):
                        extra_lines.append(lines[idx + offset])
                    else:
                        break
                window = " ".join(extra_lines)
                years_found = [
                    int(y)
                    for y in re.findall(r"(?:За|декабря)?\s*(20\d{2})\s*(?:г\.(?!\w)|года?\b)", window, flags=re.I)
                ]
                if not years_found and "декабря" in window.lower():
                    years_found = [int(y) for y in re.findall(r"\b(20\d{2})\b", window)]
                dedup = []
                for y in years_found:
                    if y not in dedup:
                        dedup.append(y)
                if len(dedup) >= 2:
                    current_years = dedup

            # Ищем строку с кодом показателя
            m_row = re.search(r"^(.*?)\b(1300|1400|1500|1600|2110|2400)\b\s+(.*)$", line)
            if not m_row:
                continue
            code = m_row.group(2)
            if code not in target_codes or not current_years:
                continue
            nums = _parse_table_numbers(m_row.group(3))
            # Не разбивать группы тысяч в плоском OCR-тексте на лишние годы.
            compact = not re.search(r"\s{2,}|\t", m_row.group(3).strip())
            if not nums or (compact and len(nums) > len(current_years)):
                continue
            for yr, val in zip(current_years, nums):
                if target_periods is not None and yr not in target_periods:
                    continue
                if (code, yr) in seen_keys:
                    continue
                seen_keys.add((code, yr))
                if val is None:
                    continue
                facts.append(
                    ExtractedFact(
                        fact_id=f"doc_{code}_{yr}",
                        inn=doc_inn or expected_inn,
                        metric=METRIC_NAMES[code],
                        form=FORM_BY_CODE[code],
                        line_code=code,
                        period=yr,
                        value=val,
                        unit=unit,
                        value_rub=to_rubles(val, unit),
                        source_id=file_name,
                        source_kind="borrower_document_deterministic",
                        source_url=f"{base_url}#page={page_num}",
                        locator=f"{file_name}, стр. {page_num}, строка {code}",
                        retrieved_at=now,
                        sha256=sha,
                        identity_status=id_status,
                    )
                )
    return facts
