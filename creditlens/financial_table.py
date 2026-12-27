"""Ячейки БФО с привязкой к годам из заголовка и исходным строкам."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

Slot = tuple[str, int]
Issue = tuple[str, Slot | None, str]
_ROW = re.compile(r"\b([12]\d{3,4})\b(?=\s+\S)")
_HEADER = re.compile(r"\b(?:декабря|код|строки|за\s+20\d\d)\b", re.I)
_YEAR_LABEL = re.compile(r"\s*20\d\d\s*(?:г\.?|года?)?\s*", re.I)
_YEAR = re.compile(r"\b(20\d\d)\b")
_AMOUNT = re.compile(r"(?:\d{1,3}(?:[ \xa0\u202f]\d{3})+|\d+)")
_BALANCE_DATE = re.compile(r"\bна\s+31\s+декабря\b", re.I)
_BALANCE_CODE = re.compile(r"\b1[1-7]\d{2}\b(?=\s+\S)")
_OTHER_FORM = re.compile(r"071000[2-9]\b|отч[её]т\s+о\s+(?:финансовых|движении|изменениях)", re.I)


@dataclass(frozen=True)
class Cell:
    page: int
    line: str
    value: int | None


def _parse_table_numbers(tail: str) -> list[int | None]:
    """Один пробел между разрядами — часть суммы, прочерк занимает свою колонку."""
    columns = re.split(r"\s{2,}|\t", tail.strip())
    if len(columns) == 1 and not _AMOUNT.fullmatch(columns[0].strip("()-− ")):
        # Компактный текст без групп тысяч допускает «337759 365255» и «(13333) 15911».
        columns = columns[0].split()
    values = []
    for col in columns:
        if col in ("-", "—", "–", "−"):
            values.append(None)
            continue
        parentheses = col.startswith("(") and col.endswith(")")
        negative = parentheses or col.startswith(("-", "−"))
        if parentheses:
            digits = col[1:-1].strip()
        elif negative:
            digits = col[1:].strip()
        else:
            digits = col
        if not _AMOUNT.fullmatch(digits):
            return []  # удаление непонятной ячейки сдвинуло бы остальные колонки
        amount = int("".join(digits.split()))
        values.append(-amount if negative else amount)
    return values


def _balance_years(text: str, previous: list[int]) -> list[int]:
    """Распознаём продолжение трёхколоночного баланса, не используя годы из заявки."""
    if not previous and not _BALANCE_DATE.search(text):
        return []
    if _OTHER_FORM.search(text):
        return []
    lines = text.splitlines()
    # Нужны несколько строк баланса с той же шириной таблицы.
    codes = {
        m[0]
        for line in lines
        if (m := _BALANCE_CODE.search(line)) and len(_parse_table_numbers(line[m.end() :])) == 3
    }
    if len(codes) < 2:
        return []
    headers = [i for i, line in enumerate(lines) if len(_BALANCE_DATE.findall(line)) == 3]
    if len(headers) == 1:
        index = headers[0]
        heading = " ".join(lines[index : index + 3])
        years = list(map(int, _YEAR.findall(heading)))
        if len(years) == 3 and len(set(years)) == 3:
            return years
        # OCR иногда теряет последнюю подпись. Обе видимые даты и ширина
        # должны совпасть с соседней страницей этой же формы.
        if (
            len(previous) == 3
            and years == previous[:2]
            and "0710001" in text
            and re.search(r"\bпассив\b", text, re.I)
        ):
            return years  # не восстанавливаем неразборчивый третий год
    if (
        len(previous) == 3
        and not headers
        and not _HEADER.search(text)
        and not _YEAR.search(text)
        and not re.search(r"\b(?:ИНН|организация|0710001|бухгалтерский баланс)\b", text, re.I)
    ):
        return previous
    return []


def _rows(text: str, codes: tuple[str, ...], balance_years: list[int]):
    """Заголовок относится к своей таблице. В PDF подписи годов могут занять несколько строк."""
    lines = text.splitlines()
    years = []
    header_seen = False
    for i, line in enumerate(lines):
        row = _ROW.search(line)
        if row and row[1] in codes:
            values = _parse_table_numbers(line[row.end() :])
            columns = years
            if row[1].startswith("1") and len(values) == 3:
                if not header_seen and len(balance_years) == 3 and not _BALANCE_DATE.search(text):
                    columns = balance_years
                elif len(balance_years) == 2 and years == balance_years:
                    values = values[:2]
            yield row[1], columns, line, values
            continue
        if _HEADER.search(line) or (_YEAR_LABEL.fullmatch(line) and not years):
            header_seen = True
            found = _YEAR.findall(line)
            if not found:
                for following in lines[i + 1 : i + 4]:
                    if _ROW.search(following) and not re.search(r"20\d\d\s*г", following, re.I):
                        break
                    found.extend(_YEAR.findall(following))
            if found or line.strip().lower() != "строки":
                years = [int(y) for y in found]
            continue


def financial_cells(
    digest: dict[str, Any],
    codes: tuple[str, ...],
    periods: list[int] | None,
) -> tuple[dict[Slot, list[Cell]], list[Issue]]:
    """Сохраняем все совпадающие ссылки. Спорные ячейки исключаем до сверки с ГИР БО."""
    cells: dict[Slot, list[Cell]] = {}
    ambiguous: dict[Slot, str] = {}
    issues: list[Issue] = []
    if not digest.get("detected_unit"):
        issues.append(
            (
                "FINANCIAL_UNIT_UNVERIFIED",
                None,
                "Единица измерения не указана или неоднозначна. Уточните масштаб сумм в документе.",
            )
        )
    last_page = None
    balance_years = []
    for page in digest.get("relevant_pages") or []:
        number = page["page"]
        previous = balance_years if last_page == number - 1 else []
        balance_years = _balance_years(page["text"], previous)
        last_page = number
        for code, years, line, values in _rows(page["text"], codes, balance_years):
            for index, year in enumerate(years or periods or []):
                if periods is not None and year not in periods:
                    continue
                slot = code, year
                if len(years) != len(values) or len(set(years)) != len(years) or not years:
                    ambiguous[slot] = f"стр. {number}, «{line.strip()}»"
                else:
                    cells.setdefault(slot, []).append(Cell(number, line.strip(), values[index]))
    for slot, location in ambiguous.items():
        cells.pop(slot, None)
        issues.append(
            (
                "FINANCIAL_COLUMN_AMBIGUOUS",
                slot,
                f"Строка {slot[0]} за {slot[1]} год. Проверьте колонки и пропуски, {location}.",
            )
        )
    for slot, candidates in list(cells.items()):
        if len({c.value for c in candidates}) > 1:
            del cells[slot]
            sources = ", ".join(f"стр. {c.page}, «{c.line}»" for c in candidates)
            issues.append(
                (
                    "FINANCIAL_VALUE_CONFLICT",
                    slot,
                    f"Строка {slot[0]} за {slot[1]} год содержит разные значения. {sources}.",
                )
            )
    return cells, issues
