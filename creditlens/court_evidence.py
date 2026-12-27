"""Проверка ссылок на абзацы судебного акта без второго вызова модели."""
from __future__ import annotations

from decimal import Decimal
import re

from creditlens.contracts import CourtFact, court_paragraphs

_CLAIM = "claim_amount_rub"
_AWARD = "awarded_against_target_rub"
_MONEY = re.compile(
    r"(?<![\d.,-])(?P<number>\d{1,3}(?:\s+\d{3})+|\d+)(?P<fraction>[.,]\d{1,2})?"
    r"(?:\s*\([а-яёА-ЯЁ -]+\))?\s*(?P<scale>млн|тыс)?\.?\s*(?:₽|р(?:уб(?:лей|ля|ль)?)?\b\.?)"
    r"(?:\s*(?P<kopeks>\d{1,2})\s*коп(?:еек|ейки|ейка)?\b\.?)?", re.I,
)
_AWARD_VERB = re.compile(r"\b(?:взыскать|взыскано|взыскал[аи]?)\b", re.I)
_REQUEST = re.compile(r"\b(?:просит|просил[аи]?|просят|требует|требовал[аи]?|просим)\b", re.I)
_ROLES = {"defendant": r"ответчик", "plaintiff": r"истец|истц", "third_party": r"треть"}
_REFUSAL = re.compile(r"\bотказ(?:ать|ано|ал[аи]?)\b", re.I)
_PARTIAL = re.compile(r"остальн|частичн|в части", re.I)


def _amounts(text: str):
    for match in _MONEY.finditer(text):
        fraction = match["fraction"] or ""
        if fraction and match["kopeks"]:
            continue
        amount = Decimal("".join(match["number"].split()) + fraction.replace(",", "."))
        scale = (match["scale"] or "").lower()
        amount *= {"млн": 1_000_000, "тыс": 1_000, "": 1}[scale]
        yield match.start(), amount + Decimal(match["kopeks"] or 0) / 100


def _words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def disposition_start(paragraphs: list[str]) -> int | None:
    """Локальный номер заголовка резолюции, в том числе с разрядкой букв."""
    for n in range(len(paragraphs), 0, -1):
        if re.fullmatch(r"р\s*е\s*ш\s*и\s*л\s*:?", paragraphs[n - 1], re.I):
            return n
    return None


def court_arithmetic(act: dict) -> list[dict]:
    """Сверка явных итогов и перечислений внутри одного абзаца резолюции."""
    paragraphs = court_paragraphs(act)
    start = disposition_start(paragraphs)
    checks = []
    if start is None:
        return checks
    for n, line in enumerate(paragraphs[start:], start + 1):
        if not re.match(r"взыскать\b", line, re.I):
            continue
        parts = re.split(r"\b(?:включая|из них|в том числе)\b", line, maxsplit=1, flags=re.I)
        if len(parts) != 2:
            continue
        totals = list(_amounts(parts[0]))
        # Новое взыскание, будущие начисления и отдельные расходы не прибавляем.
        listing = re.split(r"\b(?:а также|взыскать|начиная с)\b", parts[1], maxsplit=1, flags=re.I)[0]
        components = [value for _, value in _amounts(listing)]
        if len(totals) != 1 or len(components) < 2:
            continue
        stated = totals[0][1]
        calculated = sum(components)
        checks.append(dict(paragraph=n, stated_total_rub=float(stated),
                           components_rub=list(map(float, components)), components_total_rub=float(calculated),
                           difference_rub=float(calculated - stated)))
    return checks


def _party(text: str) -> str:
    # В targets.json названия даны без организационно-правовой формы.
    return re.sub(r"^(?:обществ[оау] с ограниченной ответственностью|акционерн\w+ обществ[оау]|ооо|ао) ",
                  "", _words(text))


def _debtors(text: str, target: str):
    """Распознаём простые обороты «взыскать с А ... руб., с Б ... руб.»."""
    verb = _AWARD_VERB.search(text)
    if not verb:
        return
    start = verb.end()
    for pos, amount in _amounts(text):
        if pos < start:
            continue
        segment = text[start:pos]
        start = pos
        debtor = re.search(r"\bс\s+(.+)", segment, re.I)
        if debtor:
            name = re.split(r"\bв пользу\b|\(", debtor[1], maxsplit=1, flags=re.I)[0]
            # Не отождествляем ООО «Альфа» с ООО «Альфа-Сервис».
            quoted = re.match(r'[^«"]*[«"][^»"]+[»"]', name)
            is_target = bool(target) and (
                (_words(quoted[0]) == target or _party(quoted[0]) == target)
                if quoted else (_words(name) + " ").startswith(target + " ")
            )
            yield is_target, amount


def _zero_supported(quote: str, paragraph: str, paragraphs: list[str], target: str) -> bool:
    # Взыскание с другого лица само по себе не исключает взыскания с заёмщика.
    if not re.search(r"\b(?:иск|требован)", quote, re.I) or _REQUEST.search(paragraph):
        return False
    if not _REFUSAL.search(quote) or _PARTIAL.search(paragraph):
        return False
    if re.search(r"\bк\s+(?:ООО|АО|ПАО|ИП)\b", paragraph, re.I) and target not in _words(quote):
        return False
    return not any(ours and amount > 0 for line in paragraphs for ours, amount in _debtors(line, target))


def court_evidence_errors(cf: CourtFact, act: dict, target_inn: str) -> list[str]:
    """Проверяем буквальную опору выводов. Смысл цитат сверяют с ручной разметкой."""
    paragraphs = court_paragraphs(act)
    errors = []
    target = _words(cf.company_name_in_act)
    if cf.identity_status == "verified" and not target_inn:
        errors.append("identity_status: нет ИНН для подтверждения компании")
    if cf.company_role != "defendant" and cf.awarded_against_target_rub is not None and cf.awarded_against_target_rub > 0:
        errors.append("company_role: взыскание с заёмщика противоречит указанной роли")
    for field in ("company_role", "identity_status", _CLAIM, _AWARD, "outcome"):
        value = getattr(cf, field)
        citation = cf.evidence.get(field)
        if citation is None:
            if value not in (None, "", "unknown", "unverified"):
                errors.append(f"{field}: укажи абзац и дословную цитату")
            continue
        number, quote = citation.paragraph, citation.quote
        if type(number) is not int or not 1 <= number <= len(paragraphs):
            errors.append(f"{field}: нет такого абзаца ({number})")
            continue
        paragraph = paragraphs[number - 1]
        if not isinstance(quote, str) or not quote.strip() or quote not in paragraph:
            errors.append(f"{field}: цитата не найдена в абзаце {number}")
            continue
        if field == "company_role" and value in _ROLES:
            if not re.search(_ROLES[value], quote, re.I) or not re.search(rf"\b{re.escape(target)}\b", _words(quote)):
                errors.append(f"{field}: укажи роль и название заёмщика в одной цитате")
        if field == "identity_status" and value == "verified":
            identity = rf"\b{re.escape(target)} инн {re.escape(target_inn)}\b"
            if not target or not target_inn or not all(
                re.search(identity, _words(text)) for text in (quote, paragraph)
            ):
                errors.append(f"{field}: цитата не подтверждает ИНН заёмщика")
        if field not in (_CLAIM, _AWARD) or value is None:
            continue
        if field == _AWARD and value == 0:
            if not _zero_supported(quote, paragraph, paragraphs, target):
                errors.append(f"{field}: нет явного основания для нулевого взыскания с заёмщика")
            continue
        expected = Decimal(str(value))
        if not all(any(amount == expected for _, amount in _amounts(s)) for s in (quote, paragraph)):
            errors.append(f"{field}: сумма {value} ₽ не подтверждена цитатой из абзаца {number}")
        elif field == _CLAIM and not re.search(r"\b(?:иск|требован|заяв|прос)", quote, re.I):
            errors.append(f"{field}: укажи сумму требований, а не присуждённую сумму")
        elif field == _AWARD and _REQUEST.search(paragraph):
            errors.append(f"{field}: процитируй решение суда, а не просьбу участника")
        elif field == _AWARD and not any(
            ours and amount == expected for ours, amount in _debtors(quote, target)
        ):
            errors.append(f"{field}: процитируй взыскание указанной суммы именно с заёмщика")
    return errors
