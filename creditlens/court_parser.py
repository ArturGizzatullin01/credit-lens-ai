"""Офлайн-разбор простых судебных решений для досье.

Поддерживаем прямое взыскание и явный отказ. Неразделённые суммы,
солидарные обязательства и противоречия оставляем аналитику.
"""

from __future__ import annotations

import re

from creditlens.contracts import CourtCitation, CourtFact, court_paragraphs
from creditlens.court_evidence import _amounts, _debtors, _words, court_evidence_errors

_ROLE = re.compile(
    r"\b(?P<defendant>ответчик\w*)\b|\b(?P<plaintiff>истец|истц\w*)\b|"
    r"\b(?P<third_party>треть\w+ лиц\w*)\b"
)
_HEADER = re.compile(r"^р\s*е\s*ш\s*и\s*л\b\s*:?\s*", re.I)
_CLAIM = re.compile(
    r"\b(?:сумма иск\w*|цена иска|исков\w+ требован\w+|требования истца|"
    r"заявлен\w* (?:иск|требован)|истец просит)\b",
    re.I,
)
_AWARD = "awarded_against_target_rub"
_DENIED = re.compile(
    r"^(?:в (?:удовлетворении )?(?:иск\w*|требован\w*)(?: требован\w*)?"
    r"(?: к (?P<name>.+?))? (?:полностью )?отказ(?:ать|ано)|"
    r"отказать в (?:удовлетворении )?(?:иск\w*|требован\w*)(?: требован\w*)?)"
    r"(?: полностью)?$"
)


def _party(fact: CourtFact, lines: list[CourtCitation], target: str) -> None:
    if not target:
        return
    roles, inns = {}, {}
    for ref in lines:
        words = _words(ref.quote)
        for match in re.finditer(rf"\b{re.escape(target)}\b", words):
            before, after = words[: match.start()], words[match.end() :]
            labels = list(_ROLE.finditer(before))
            if labels:
                roles[labels[-1].lastgroup] = ref
            # Номер после другой компании, даже на той же строке, не подходит.
            inn = re.match(r" инн ([0-9]{10})\b", after)
            if inn:
                inns[inn[1]] = ref
    if len(roles) == 1:
        fact.company_role, fact.evidence["company_role"] = next(iter(roles.items()))
    if len(inns) == 1 and fact.target_inn:
        inn, fact.evidence["identity_status"] = next(iter(inns.items()))
        fact.identity_status = "verified" if inn == fact.target_inn else "mismatch"


def _third_party(
    fact: CourtFact, parties: list[CourtCitation], decision: list[CourtCitation], target: str
) -> None:
    """Кандидат для проверки, если единственный должник прямо назван ответчиком."""
    names = [m[1] for ref in parties if (m := re.match(r"ответчик:\s*(.+)", ref.quote, re.I))]
    awards = [ref for ref in decision if re.search(r"взыск\w*", ref.quote, re.I)]
    if len(names) != 1 or len(awards) != 1:
        return
    ref = awards[0]
    line = _HEADER.sub("", ref.quote)
    debtor = re.match(r"взыскать с (.+?) в пользу ", line, re.I)
    if (
        debtor
        and _words(debtor[1]) == _words(names[0])
        and target not in _words(line)
        and len(list(_amounts(line))) == 1
        and line.casefold().count("взыскать") == 1
    ):
        fact.awarded_against_target_rub = 0.0
        fact.outcome = "взыскано с другого лица"
        fact.evidence[_AWARD] = fact.evidence["outcome"] = ref
        fact.locator = f"Абзац {ref.paragraph}"


def ambiguous_awards(act: dict, company: str) -> bool:
    """Не подтверждаем частичный итог при нескольких или неразобранных взысканиях."""
    lines = court_paragraphs(act)
    start = max((i for i, line in enumerate(lines) if _HEADER.match(line)), default=0)
    count = 0
    target = _words(company)
    for line in lines[start:]:
        if re.search(r"\b(?:просит|просил[аи]?|просят|требует)\b", line, re.I):
            continue
        verbs = re.findall(r"\bвзыскать\b", line, re.I)
        if not verbs:
            continue
        pairs = list(_debtors(line, target))
        if len(verbs) > 1 or not pairs:
            return True
        count += sum(ours for ours, _ in pairs)
    return count > 1


def _decision(fact: CourtFact, lines: list[CourtCitation], target: str) -> None:
    awards = []
    refusal = partial = None
    for ref in lines:
        line = _HEADER.sub("", ref.quote).casefold()
        if re.search(r"\b(?:просит|просил[аи]?|просят|требует)\b", line):
            continue
        if re.search(r"\b(?:иск\w*|требован\w*)\b", line) and not re.search(
            r"ходатайств|расход", line
        ):
            if re.search(r"остальн\w* част|частично|в части\b", line):
                partial = ref
            elif denied := _DENIED.fullmatch(_words(line)):
                if denied["name"] is None or denied["name"] == target:
                    refusal = ref
        if not re.match(r"^(?:\d+[.)]\s*)?(?:иск\w* удовлетворить\w*[^.]*\.\s*)?взыскать\b", line):
            continue
        # Один абзац может перечислять разных ответчиков. При нескольких
        # суммах на одного должника не угадываем состав итога.
        pairs = list(_debtors(line, target))
        if not any(ours for ours, _ in pairs):
            continue
        if (
            len(pairs) != len(list(_amounts(line)))
            or re.search(r"солидарн|пошлин|расход|начиная с|в том числе|включая|из них", line)
            or re.search(r"(?:\bи|,)\s+(?:ооо|ао|пао|ип)\b", line)
        ):
            return
        awards.extend((amount, ref) for ours, amount in pairs if ours)

    if len(awards) == 1 and not refusal and awards[0][0] > 0:
        amount, ref = awards[0]
        fact.awarded_against_target_rub = float(amount)
        fact.outcome = "иск удовлетворён частично" if partial else "взыскано с ответчика"
        fact.evidence["outcome"] = partial or ref
    elif refusal and not awards and not partial:
        ref = refusal
        fact.awarded_against_target_rub = 0.0
        fact.outcome = "в иске к заёмщику отказано"
        fact.evidence["outcome"] = ref
    else:
        return
    fact.evidence[_AWARD] = ref
    fact.locator = f"Абзац {ref.paragraph}"


def parse_court_act(act: dict, target_inn: str, company_label: str) -> CourtFact:
    """Извлекаем только факты с указанием исходной строки акта."""
    number = act["case_number"]
    fact = CourtFact(
        case_number=number,
        target_inn=target_inn,
        company_name_in_act=company_label,
        company_role="unknown",
        identity_status="unverified",
        outcome="unknown",
        claim_amount_rub=None,
        awarded_against_target_rub=None,
        decision_date=act.get("decision_date") or act.get("date"),
        instance=act.get("instance", "первая инстанция"),
        source_id=act.get("source_id", f"court_{number}.txt"),
        source_url=act.get("source_url", f"local://court/{number}"),
        locator="",
    )
    lines = [CourtCitation(n, line) for n, line in enumerate(court_paragraphs(act), 1)]
    target = _words(company_label)
    _party(fact, lines, target)
    # В коротких выписках заголовка может не быть. Тогда разбираем только
    # прямые формулировки решения, исключая просьбы участников.
    start = max((i for i, ref in enumerate(lines) if _HEADER.match(ref.quote)), default=None)
    claims = [
        (amount, ref)
        for ref in lines[:start]
        if _CLAIM.search(ref.quote)
        for _, amount in _amounts(ref.quote)
    ]
    if len(claims) == 1:
        amount, fact.evidence["claim_amount_rub"] = claims[0]
        fact.claim_amount_rub = float(amount)
    if ambiguous_awards(act, company_label):
        fact.outcome = "unknown"
    elif fact.company_role == "defendant":
        _decision(fact, lines[start:], target)
    elif fact.company_role == "third_party" and start is not None:
        _third_party(fact, lines[:start], lines[start:], target)
    fact.evidence_errors = court_evidence_errors(fact, act, target_inn)
    fact.review_required = bool(
        fact.evidence_errors
        or fact.identity_status != "verified"
        or fact.company_role != "defendant"
        or fact.awarded_against_target_rub is None
    )
    return fact
