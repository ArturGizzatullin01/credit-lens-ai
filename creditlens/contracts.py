"""Общие контракты данных и статусов источников CreditLens AI (Чекпоинт 2).

Совместимо с архитектурой главы 3 (Артур) и метриками главы 4 (Яков).
Использует только стандартную библиотеку Python 3.11+.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal
import json
import math
import re
from typing import Any
import urllib.parse

SOURCE_STATES = ("found", "not_found", "not_checked", "unavailable", "needs_review", "not_integrated")
IDENTITY_STATES = ("verified", "unverified", "mismatch")
RECONCILIATION_STATES = ("match", "mismatch", "not_comparable")

UNIT_FACTORS_RUB: dict[str, int] = {
    "руб.": 1,
    "руб": 1,
    "тыс. руб.": 1_000,
    "тыс. руб": 1_000,
    "тыс руб.": 1_000,
    "тыс. ₽": 1_000,
    "млн руб.": 1_000_000,
    "млн руб": 1_000_000,
    "млн ₽": 1_000_000,
}

CANONICAL_UNITS: dict[str, str] = {
    "руб.": "руб.",
    "руб": "руб.",
    "тыс. руб.": "тыс. руб.",
    "тыс. руб": "тыс. руб.",
    "тыс руб.": "тыс. руб.",
    "тыс. ₽": "тыс. руб.",
    "млн руб.": "млн руб.",
    "млн руб": "млн руб.",
    "млн ₽": "млн руб.",
}


class SourceError(ValueError):
    """Отказ или неоднозначность при обращении к источнику или разборе."""

    def __init__(self, state: str, code: str, message: str) -> None:
        if state not in SOURCE_STATES:
            raise ValueError(f"Неизвестный статус источника: {state!r}")
        super().__init__(message)
        self.state = state
        self.code = code


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Повтор ключа JSON: {key!r}")
        obj[key] = value
    return obj


def _reject_constant(token: str) -> None:
    raise ValueError(f"Недопустимая числовая константа JSON: {token!r}")


def strict_json(raw: str | bytes) -> Any:
    """Строгий разбор JSON без NaN/Infinity и дубликатов ключей."""
    text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    if not isinstance(text, str):
        raise ValueError("Ожидалась строка или байты JSON")
    return json.loads(
        text,
        object_pairs_hook=_unique_object,
        parse_constant=_reject_constant,
    )


def normalize_unit(unit: str) -> str:
    cleaned = " ".join(unit.strip().split()).casefold()
    if cleaned not in CANONICAL_UNITS:
        raise ValueError(f"Неподдерживаемая единица измерения: {unit!r}")
    return CANONICAL_UNITS[cleaned]


def to_rubles(value: int | float | Decimal | None, unit: str) -> int | None:
    """Приводит числовое значение показателя к целым рублям."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Логическое значение недопустимо для денежной суммы")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Неконечное число недопустимо")
    canonical = normalize_unit(unit)
    factor = UNIT_FACTORS_RUB[canonical]
    dec = Decimal(str(value)) * Decimal(factor)
    return int(dec.to_integral_value())


def document_url(url: str, *, with_page: bool = False) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Пустой URL источника")
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme not in ("https", "http", "file", "local") or not (parsed.netloc or parsed.path):
        raise ValueError(f"Некорректный URL источника: {url!r}")
    if with_page and not parsed.fragment.startswith("page="):
        raise ValueError(f"Ожидается указатель страницы #page=N в {url!r}")
    return url.strip()


@dataclass
class SourceStatus:
    """Статус запроса или чтения конкретного источника по досье."""

    source: str
    state: str
    checked_at: str
    artifact_path: str | None = None
    sha256: str | None = None
    source_url: str | None = None
    error_code: str | None = None
    last_error: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.state not in SOURCE_STATES:
            raise ValueError(f"Недопустимый state={self.state!r}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ExtractedFact:
    """Извлечённый факт со ссылкой на первоисточник и статусом тождества ИНН."""

    fact_id: str
    inn: str
    metric: str
    form: str
    line_code: str
    period: int
    value: int | None
    unit: str
    value_rub: int | None
    source_id: str
    source_kind: str
    source_url: str
    locator: str
    retrieved_at: str
    sha256: str
    identity_status: str = "verified"

    def __post_init__(self) -> None:
        if self.identity_status not in IDENTITY_STATES:
            raise ValueError(f"Недопустимый identity_status={self.identity_status!r}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CompanyProfile:
    """Регистрационный профиль заёмщика из ЕГРЮЛ и карточки ГИР БО."""

    inn: str
    ogrn: str | None
    full_name: str
    short_name: str | None
    status: str
    registration_date: str | None
    address: str | None
    director_name: str | None
    director_title: str | None
    okved_code: str | None
    okved_name: str | None
    authorized_capital_rub: int | None
    source_id: str
    source_locator: str
    sha256: str
    identity_status: str = "verified"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def court_paragraphs(act_record: dict[str, Any]) -> list[str]:
    """Номер абзаца в ответе модели равен индексу непустой строки плюс один."""
    lines = [line.strip() for line in act_record["text"].splitlines() if line.strip()]
    if lines and re.match(r"^\[1\]\s", lines[0]):
        for n, line in enumerate(lines, 1):
            prefix = f"[{n}]"
            if not line.startswith(prefix) or not line[len(prefix):].strip():
                raise ValueError(f"Нарушена нумерация судебного акта, ожидался абзац {n}")
            lines[n-1] = line[len(prefix):].strip()
    return lines


@dataclass(frozen=True)
class CourtCitation:
    paragraph: int
    quote: str


@dataclass
class CourtFact:
    """Структурированная запись об арбитражном деле."""

    case_number: str
    target_inn: str
    company_name_in_act: str
    company_role: str  # defendant | plaintiff | third_party | unknown
    claim_amount_rub: float | None
    awarded_against_target_rub: float | None
    outcome: str
    instance: str
    identity_status: str
    source_id: str
    source_url: str
    locator: str
    note: str = ""
    decision_date: str | None = None
    evidence: dict[str, CourtCitation] = field(default_factory=dict)
    extraction_mode: str = "deterministic"
    review_required: bool = False
    evidence_errors: list[str] = field(default_factory=list)
    amount_conflicts: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ReconciliationItem:
    """Результат сопоставления одного показателя между документом и реестром."""

    item_id: str
    inn: str
    period: int | None
    line_code: str
    metric: str
    status: str  # match | mismatch | not_comparable
    document_value_rub: int | None
    registry_value_rub: int | None
    delta_rub: int | None
    delta_pct: float | None
    document_ref: str | None
    registry_ref: str | None
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.status not in RECONCILIATION_STATES:
            raise ValueError(f"Недопустимый статус сверки: {self.status!r}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RiskFlag:
    """Флаг риска с обоснованием и проверяемыми ссылками."""

    risk_id: str
    code: str
    severity: str  # high | medium | info
    title: str
    description: str
    evidence_refs: list[str]
    is_critical: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
