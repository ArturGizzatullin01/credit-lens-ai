"""Учёт затрат прогона: токены LLM и время исполнения по этапам пайплайна.

Каждый вызов LLM записывается отдельно (шаг, попытка, токены, задержка, источник цифр),
каждый этап пайплайна — со своим временем. Итог прогона — в `RunTelemetry.summary()`.

Откуда берутся токены (`tokens_source`):
- `measured` — живой вызов, числа вернул сервер модели (Ollama `prompt_eval_count`/`eval_count`
  или OpenAI-совместимое поле `usage`);
- `cached_measured` — ответ взят из кэша, токены и задержка записаны при исходном живом вызове;
- `recounted` — ответ взят из кэша, записанных токенов не было, их пересчитал
  `scripts/recount_cached_tokens.py` токенизатором того же семейства моделей;
- `estimated` — нет ни записи, ни пересчёта; грубая оценка по символам (см. `estimate_tokens`).
"""

from __future__ import annotations

import re
import statistics
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from typing import Any

TOKEN_SOURCES = ("measured", "cached_measured", "recounted", "estimated", "unknown")


def estimate_tokens(text: str) -> int:
    """Грубая оценка числа токенов для токенизатора Qwen3 без доступа к модели.

    Цифры у Qwen токенизируются по одной, кириллица в среднем ~3 символа на токен,
    латиница и знаки ~4 символа на токен. Используется только как запасной вариант,
    в отчётах такие числа помечаются `estimated`.
    """
    if not text:
        return 0
    digits = len(re.findall(r"\d", text))
    cyrillic = len(re.findall(r"[А-Яа-яЁё]", text))
    spaces = len(re.findall(r"\s", text))
    other = max(len(text) - digits - cyrillic - spaces, 0)
    # Серии пробелов из pdftotext -layout сливаются в один токен
    space_runs = len(re.findall(r"\s+", text))
    return int(digits + cyrillic / 3.0 + other / 4.0 + space_runs * 0.5)


def split_thinking(reply: str) -> tuple[str, str]:
    """Отделяет блок рассуждений (<think>…</think>) от итогового ответа модели."""
    if "</think>" in reply:
        head, tail = reply.split("</think>", 1)
        return head.replace("<think>", ""), tail
    return "", reply


@dataclass
class LLMCall:
    """Один вызов LLM с затратами."""

    step: str  # financial_extraction | court_extraction
    model: str
    attempt: int | None
    trigger: str  # initial | verifier_retry | review_rerun
    from_cache: bool
    tokens_source: str
    prompt_tokens: int | None
    completion_tokens: int | None
    # Время генерации у модели: при живом вызове — измерено сейчас, из кэша — записано при исходном
    # вызове
    llm_seconds: float | None
    # Фактическое время этого вызова в текущем прогоне (из кэша — доли секунды)
    wall_seconds: float
    prompt_chars: int
    reply_chars: int
    thinking_chars: int
    context_limit: int | None = None
    context_truncated: bool | None = None
    error: str | None = None
    error_type: str | None = None

    def __post_init__(self) -> None:
        if self.tokens_source not in TOKEN_SOURCES:
            raise ValueError(f"Неизвестный источник токенов: {self.tokens_source!r}")

    @property
    def total_tokens(self) -> int | None:
        if self.prompt_tokens is None or self.completion_tokens is None:
            return None
        return self.prompt_tokens + self.completion_tokens

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = "failed" if self.error else "success"
        data["total_tokens"] = self.total_tokens
        return data


class RunTelemetry:
    """Собирает время этапов и вызовы LLM одного прогона досье."""

    def __init__(self) -> None:
        self.cache_errors: list[str] = []
        self.fallbacks: list[str] = []
        self._started = time.perf_counter()
        self._finished: float | None = None
        self.stages: list[dict[str, Any]] = []
        self.llm_calls: list[LLMCall] = []

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.stages.append({"stage": name, "seconds": round(time.perf_counter() - t0, 4)})

    def record_llm(self, call: LLMCall) -> None:
        self.llm_calls.append(call)

    def finish(self) -> None:
        self._finished = time.perf_counter()

    def summary(self) -> dict[str, Any]:
        end = self._finished if self._finished is not None else time.perf_counter()
        stage_totals: dict[str, float] = {}
        for st in self.stages:
            stage_totals[st["stage"]] = round(stage_totals.get(st["stage"], 0.0) + st["seconds"], 4)

        def _sum(values: list[int | float | None]) -> int | float | None:
            known = [v for v in values if v is not None]
            return sum(known) if known else None

        calls = self.llm_calls
        by_trigger: dict[str, dict[str, Any]] = {}
        for c in calls:
            agg = by_trigger.setdefault(c.trigger, {"calls": 0, "total_tokens": None})
            agg["calls"] += 1
            agg["total_tokens"] = _sum([agg["total_tokens"], c.total_tokens])
        by_step: dict[str, dict[str, Any]] = {}
        for c in calls:
            agg = by_step.setdefault(c.step, {"calls": 0, "total_tokens": None})
            agg["calls"] += 1
            agg["total_tokens"] = _sum([agg["total_tokens"], c.total_tokens])

        llm_seconds = _sum([c.llm_seconds for c in calls])
        return {
            "wall_seconds": round(end - self._started, 4),
            "stage_seconds": stage_totals,
            "llm_calls": len(calls),
            "llm_calls_failed": sum(c.error is not None for c in calls),
            "llm_calls_successful": sum(c.error is None for c in calls),
            "retries": sum(c.trigger != "initial" for c in calls),
            "unknown_usage": sum(c.total_tokens is None for c in calls),
            "cache_errors": self.cache_errors,
            "fallbacks": self.fallbacks,
            "llm_calls_live": sum(1 for c in calls if not c.from_cache),
            "llm_calls_cached": sum(1 for c in calls if c.from_cache),
            "prompt_tokens": _sum([c.prompt_tokens for c in calls]) if calls else 0,
            "completion_tokens": _sum([c.completion_tokens for c in calls]) if calls else 0,
            "total_tokens": _sum([c.total_tokens for c in calls]) if calls else 0,
            "llm_seconds": round(llm_seconds, 3) if llm_seconds is not None else None,
            "thinking_chars": sum(c.thinking_chars for c in calls),
            "reply_chars": sum(c.reply_chars for c in calls),
            "context_truncated_calls": sum(1 for c in calls if c.context_truncated),
            "tokens_sources": sorted({c.tokens_source for c in calls}),
            "by_trigger": by_trigger,
            "by_step": by_step,
            "calls": [c.to_dict() for c in calls],
        }


def describe_distribution(values: list[float]) -> dict[str, float | None]:
    """Среднее, медиана, p95 и максимум для набора значений (пустой набор -> None)."""
    if not values:
        return {"mean": None, "median": None, "p95": None, "max": None, "sum": None}
    ordered = sorted(values)
    # p95 по методу ближайшего ранга, чтобы на 12 досье не интерполировать
    rank = max(int(round(0.95 * len(ordered) + 0.5)) - 1, 0)
    return {
        "mean": round(statistics.fmean(ordered), 3),
        "median": round(statistics.median(ordered), 3),
        "p95": round(ordered[min(rank, len(ordered) - 1)], 3),
        "max": round(ordered[-1], 3),
        "sum": round(sum(ordered), 3),
    }
