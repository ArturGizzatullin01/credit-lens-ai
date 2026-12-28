"""Дополнительные правила для оценки на знакомых решениях.

Подобраны после просмотра результатов. Учитывают резолютивную часть и
положение должника. Не подтверждают ИНН и не участвуют в расчёте рисков.
"""

import re
from decimal import Decimal

from creditlens.contracts import court_paragraphs
from creditlens.court_control import _debtor
from creditlens.court_evidence import _amounts, disposition_start


def decide(act, target):
    lines = court_paragraphs(act)
    pos = disposition_start(lines)
    if pos is None:
        return None, None
    body = [s.casefold() for s in lines[pos:]]
    refusal = any(
        "отказ" in s and re.search(r"иск|требован", s) and not re.search(r"ходатайств|расход", s)
        for s in body
    )
    partial = any(re.search(r"в остальн\w* части|удовлетвор\w* частично", s) for s in body)
    amounts = []
    for s in body:
        if not _debtor(s, target):
            continue
        # До явных расходов, раскрытия уже указанного итога или будущих пеней.
        main = re.split(
            r"в том числе|из них|включая|начиная с|расход\w* по|госпошлин|государственн\w* пошлин",
            s,
            maxsplit=1,
        )[0]
        amounts.extend(value for _, value in _amounts(main))
    if refusal and not partial:
        return "denied", Decimal(0)
    if partial:
        return "partially_granted", sum(amounts, Decimal(0)) if amounts else None
    if amounts:
        return "granted", sum(amounts, Decimal(0))
    return None, None
