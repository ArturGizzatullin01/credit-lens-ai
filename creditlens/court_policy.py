"""Общий порог подтверждения судебного факта для досье и заключения."""

import re

from creditlens.contracts import CourtFact
from creditlens.court_evidence import court_evidence_errors
from creditlens.court_parser import ambiguous_awards, parse_court_act


def _outcome(text: str) -> str:
    words = text.casefold().replace("ё", "е")
    if "частичн" in words or "в остальной части" in words or "partially_granted" in words:
        return "partial"
    if "отказ" in words or words == "denied":
        return "denied"
    if "полностью" in words or words == "granted":
        return "full"
    return ""


def check_model_fact(fact: CourtFact, act: dict, inn: str, company: str) -> None:
    """Проверка досье. Зафиксированная оценка модели на 30 делах выполняется отдельно."""
    local = parse_court_act(act, inn, company)
    if fact.extraction_mode == "legacy":
        # У архивного ответа нет цитат. Используем только те фрагменты, которые
        # парсер независимо нашёл для совпадающих значений.
        fact.evidence = {
            key: ref
            for key, ref in local.evidence.items()
            if getattr(fact, key) == getattr(local, key)
        }
        if "claim_amount_rub" not in fact.evidence:
            fact.claim_amount_rub = None
        ref = local.evidence.get("outcome")
        if (
            ref
            and local.outcome == "взыскано с ответчика"
            and _outcome(fact.outcome) == "full"
            and re.search(r"\bиск\s+удовлетворить\s+полностью\b", ref.quote, re.I)
        ):
            fact.evidence["outcome"] = ref
        fact.review_required = local.review_required

    errors = court_evidence_errors(fact, act, inn)
    # Дословная цитата сама по себе не подтверждает толкование результата.
    amount = fact.awarded_against_target_rub
    result = _outcome(fact.outcome)
    if result == "denied" and amount is not None and amount > 0:
        errors.append(
            "outcome: отказ в иске противоречит положительному взысканию, проверь судебные расходы"
        )
    if local.company_role != "unknown" and fact.company_role not in ("unknown", local.company_role):
        errors.append("company_role: проверь роль именно этой компании в составе сторон")
    if not local.review_required:
        if amount is not None and amount != local.awarded_against_target_rub:
            errors.append(
                "awarded_against_target_rub: сумма отличается от прямого взыскания в решении"
            )
        if result == "full" and _outcome(local.outcome) == "partial":
            errors.append(
                "outcome: проверь частичное удовлетворение иска и отказ в остальной части"
            )
    if ambiguous_awards(act, company):
        errors.append("awarded_against_target_rub: проверьте все взыскания и состав итоговой суммы")
    fact.evidence_errors = errors
    fact.review_required = needs_review(fact)


def display_fact(fact: dict) -> dict:
    """Сохраняем исходный ответ для диагностики, но скрываем неподкреплённые поля при показе."""
    invalid = {error.partition(":")[0] for error in fact.get("evidence_errors", [])}
    shown = dict(fact)
    if invalid:
        shown["review_required"] = True
        shown["evidence"] = {k: v for k, v in fact.get("evidence", {}).items() if k not in invalid}
        defaults = {
            "company_role": "unknown",
            "identity_status": "unverified",
            "claim_amount_rub": None,
            "outcome": "unknown",
        }
        shown.update({k: v for k, v in defaults.items() if k in invalid})
    return shown


def needs_review(fact: CourtFact) -> bool:
    amount = fact.awarded_against_target_rub
    return bool(
        fact.review_required
        or fact.evidence_errors
        or fact.amount_conflicts
        or not fact.target_inn
        or fact.identity_status != "verified"
        or fact.company_role not in ("defendant", "plaintiff", "third_party")
        or amount is None
        or amount < 0
        or (amount > 0 and fact.company_role != "defendant")
        or fact.outcome.strip().casefold() in ("", "unknown", "не установлен")
    )
