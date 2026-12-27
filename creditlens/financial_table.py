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


def _rows(text: str, codes: tuple[str, ...]):
    """Заголовок относится к своей таблице. В PDF подписи годов могут занять несколько строк."""
    lines = text.splitlines()
    years = []
    for i, line in enumerate(lines):
        row = _ROW.search(line)
        if row and row[1] in codes:
            yield row[1], years, line, _parse_table_numbers(line[row.end() :])
            continue
        if _HEADER.search(line) or (_YEAR_LABEL.fullmatch(line) and not years):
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
    for page in digest.get("relevant_pages") or []:
        number = page["page"]
        for code, years, line, values in _rows(page["text"], codes):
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
