"""Проверки структурированного ответа по тексту решения. Никаких эталонов."""

import re
from collections import Counter
from decimal import Decimal

from creditlens.contracts import court_paragraphs
from creditlens.court_evidence import _amounts, _words, court_arithmetic, disposition_start

AWARD = "awarded_against_target_rub"
COSTS = "court_costs_against_target_rub"


def _contains(name, text):
    return bool(name) and f" {_words(name)} " in f" {_words(text)} "


def _rub(value):
    if type(value) not in (int, float, Decimal):
        raise ValueError
    number = Decimal(str(value))
    if not number.is_finite() or number < 0 or number != number.quantize(Decimal("0.01")):
        raise ValueError
    return number


def _debtor(line, target):
    match = re.search(r"взыскать\b.*?\bс\s+(.+)", line, re.IGNORECASE)
    if not match:
        return False
    parties = re.split(r"\bв пользу\b|\bв доход\b", match[1], maxsplit=1, flags=re.IGNORECASE)[0]
    return _contains(target, parties)


def _identity(party, target, inn):
    if not isinstance(inn, str) or not re.fullmatch(r"[0-9]{10}", inn):
        return False
    name = _words(target)
    tail = _words(party).split(name, 1)
    if len(tail) != 2:
        return False
    # Не перепрыгиваем через другого участника или скрытый ИНН.
    part = re.split(r"\b(?:ооо|ао|пао|обществ\w*|ответчик\w*|истец)\b", tail[1])[0]
    first = re.search(r"\bинн\s+(\d{10})\b", part)
    return bool(first and first[1] == inn and part[: first.start()].split().count("инн") == 0)


def inspect_prediction(raw, act, target):
    """Отделяем исправимые ошибки модели от ограничений самого документа."""
    lines = court_paragraphs(act)
    start = disposition_start(lines)
    problems, manual = [], []
    if not start:
        return {"issues": [], "manual": ["Не найден заголовок резолюции."]}
    disposition = lines[start:]
    conflict = any(item["difference_rub"] for item in court_arithmetic(act))
    if conflict:
        manual.append("В акте не сходятся итог и сумма компонентов.")
    if not isinstance(raw, dict):
        return {"issues": ["Верни полный JSON по схеме."], "manual": manual}

    def ref(key, minimum=1):
        n = raw.get(key)
        if type(n) is not int or not minimum <= n <= len(lines):
            problems.append(f"{key} — нужен номер абзаца от {minimum} до {len(lines)}.")
            return ""
        return lines[n - 1]

    party = ref("party_paragraph")
    award = ref("paragraph", start + 1)
    outcome_line = ref("outcome_paragraph", start + 1)
    quote = raw.get("quote")
    if not isinstance(quote, str) or not quote.strip() or quote not in award:
        problems.append(
            "quote — скопируй точную короткую цитату из paragraph, не меняй пробелы, кавычки и регистр."
        )
        quote = ""
    if not _contains(target, party):
        problems.append("party_paragraph — укажи абзац с названием проверяемой компании.")
    inn = raw.get("published_inn")
    if raw.get("identity_status") == "verified":
        if not _identity(party, target, inn):
            problems.append("ИНН не подтверждается в party_paragraph. При маске укажи unverified и null.")
    else:
        manual.append("ИНН компании не подтверждён в публикации.")
        if inn or re.search(r"\bИНН\s*[:№]?\s*\d{10}\b", party, re.IGNORECASE):
            problems.append("Перепроверь, есть ли открытый ИНН именно у цели в party_paragraph.")

    role, outcome = raw.get("company_role"), raw.get("outcome")
    if role not in ("defendant", "third_party", "plaintiff"):
        problems.append("Уточни роль указанной компании.")
    if role == "plaintiff" and not re.search("истец|истц|по иску", party, re.IGNORECASE):
        problems.append("В выбранном абзаце не подтверждена роль истца.")
    if (
        role == "defendant"
        and party
        and not (
            re.search(r"ответчик|\bк\s|^\d+\s*[-–]|обществу\b", party, re.IGNORECASE)
            or _debtor(award, target)
        )
    ):
        problems.append("Уточни, где цель названа ответчиком.")
    if (
        role == "third_party"
        and party
        and not re.search(
            "треть",
            " ".join(lines[max(0, raw["party_paragraph"] - 4) : raw["party_paragraph"]]),
            re.IGNORECASE,
        )
    ):
        problems.append("Проверь, названа ли цель третьим лицом в составе сторон.")
    refusal = re.compile(r"отказ\w*", re.IGNORECASE)
    denied = outcome in ("denied", "terminated_and_denied")
    partial = any(
        re.search(r"(остальн\w* част\w* (?:иск|требован)|иск\w* .*частично)", line, re.IGNORECASE)
        and not re.search("расход|ходатайств", line, re.IGNORECASE)
        for line in disposition
    )
    if denied:
        if not (
            refusal.search(outcome_line)
            and refusal.search(quote)
            and re.search(r"иск|требован", outcome_line, re.IGNORECASE)
            and not re.search(r"ходатайств|расход", outcome_line, re.IGNORECASE)
        ):
            problems.append("Приведи отказ в иске в абзаце исхода и цитате.")
        if outcome == "terminated_and_denied" and not any("прекрат" in s.lower() for s in disposition):
            problems.append("Прекращение производства не найдено.")
    elif outcome == "partially_granted":
        if not re.search(r"част|остальн|отказ", outcome_line, re.IGNORECASE):
            problems.append("Укажи абзац частичного удовлетворения или отказа в остальном.")
    elif outcome == "granted":
        if partial or not re.search("удовлетвор|взыск", outcome_line, re.IGNORECASE):
            problems.append("Проверь полный исход по резолюции, в том числе отказ в остальной части.")
    else:
        problems.append("Уточни исход по существу.")

    try:
        total = _rub(raw.get(AWARD))
        components = [_rub(v) for v in raw["components_rub"]]
        costs = [_rub(v) for v in raw["cost_components_rub"]]
        expenses = _rub(raw.get(COSTS))
    except (TypeError, ValueError, KeyError, ArithmeticError):
        problems.append(
            "Определи суммы в рублях до копейки и списки компонентов. При явном отсутствии укажи 0 и []."
        )
        return {"issues": problems, "manual": manual, "source_conflict": conflict}
    if total:
        if role != "defendant" or denied or not _debtor(award, target):
            problems.append("Проверь, взыскана ли сумма именно с цели, её роль и исход иска.")
        if not any(v in (total, *components) for _, v in _amounts(quote)):
            problems.append("В цитате нужна присуждённая сумма или слагаемое в рублях с копейками.")
        if not conflict and sum(components) != total:
            problems.append(f"Сумма слагаемых {sum(components)} ₽ расходится с итогом {total} ₽. Пересчитай.")
        if Counter(components) - Counter(v for _, v in _amounts(award)):
            problems.append(
                "В указанном абзаце не найдены все компоненты взыскания. Перепроверь суммы и номер."
            )
    elif components or not (denied or (role != "defendant" and not _debtor(award, target))):
        problems.append("Для нуля нужен явный отказ или отсутствие взыскания с цели.")
    if not total and any(
        _debtor(s, target)
        and re.search(r"долг|неустойк|задолженн|процент|убытк|пен[ия]", s, re.IGNORECASE)
        and not re.search(r"расход|пошлин", s, re.IGNORECASE)
        for s in disposition
    ):
        problems.append("При нуле проверь, нет ли взыскания с цели по существу.")
    if sum(costs) != expenses:
        problems.append(f"Пересчитай судебные расходы. Их слагаемые дают {sum(costs)} ₽.")
    available = Counter(v for line in disposition for _, v in _amounts(line))
    if Counter(components + costs) - available:
        problems.append("Слагаемые расходов и взыскания не подтверждены раздельными суммами в резолюции.")
    if raw.get("joint_and_several") or any(
        _debtor(line, target) and re.search("солидарн", line, re.IGNORECASE) for line in disposition
    ):
        manual.append("Солидарное взыскание требует проверки состава должников.")
        if not raw.get("joint_and_several"):
            problems.append("Уточни солидарный характер обязательства.")
    return {"issues": problems, "manual": manual, "source_conflict": conflict}


def retry_feedback(result):
    if not result["issues"] or result.get("source_conflict"):
        return ""
    return "\n".join(result["issues"])


def select_attempt(attempts):
    # При равенстве сохраняем первый ответ. Разметка не участвует в выборе.
    return min(range(len(attempts)), key=lambda i: len(attempts[i]["check"]["issues"]))
