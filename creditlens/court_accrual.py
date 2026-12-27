"""Денежные базы для дальнейших начислений в резолюции."""

import re
from collections import Counter
from decimal import Decimal

from creditlens.contracts import court_paragraphs
from creditlens.court_evidence import _amounts, disposition_start


# Не перескакиваем через конец формулы к сумме почтовых расходов или госпошлины.
_BASE = re.compile(
    r"\b(?:на|от)\s+(?:сумм\w*|остат\w*)\s+(?:основн\w*\s+)?(?:долга|задолженности)"
    r"(?:\s+за период\s+(?:[\d.\s]|г|с|по|и){1,150})?"
    r"\s*(?:в размере|в сумме|составляющ\w*)?\s*[-–—:(]?\s*$",
    re.I,
)
_FUTURE = re.compile(r"начиная с|по день|до (?:дня|момента|фактическ)|за каждый день", re.I)
_PENALTY = re.compile(r"неустойк|процент|пен[яиюе]|начисля", re.I)


def split_amounts(line):
    """Отмечаем только явно названную денежную базу внутри формулы будущих пеней."""
    other, bases = Counter(), Counter()
    previous = 0
    for pos, value in _amounts(line):
        before = line[previous:pos]
        previous = pos
        if (
            _BASE.search(before)
            and _PENALTY.search(before)
            and _FUTURE.search(before + line[pos : pos + 140])
        ):
            bases[value] += 1
        else:
            other[value] += 1
    return other, bases


def base_overlap(line, components):
    # Одинаковый долг и база могут стоять в тексте дважды. Один долг сохраняем.
    other, bases = split_amounts(line)
    return (Counter(Decimal(str(v)) for v in components) - other) & bases


def accrual_paragraphs(act):
    lines = court_paragraphs(act)
    start = disposition_start(lines)
    if start is None:
        return []
    return [n for n, line in enumerate(lines[start:], start + 1) if split_amounts(line)[1]]
