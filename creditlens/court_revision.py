"""Повторная проверка уже просмотренных дел. Не меняет результаты исходного опыта."""

from __future__ import annotations

import argparse
import re
from collections import Counter
from decimal import Decimal

from creditlens.contracts import court_paragraphs, strict_json
from creditlens.court_accrual import base_overlap
from creditlens.court_control import AWARD, inspect_prediction
from creditlens.court_evidence import _words
from creditlens.court_model import excerpts, payload, request
from creditlens.court_run import DATA, RUN, inputs, run, save

RECHECK = (
    "Проверь, не включил ли ты в components_rub базу для начисления будущих пеней. "
    "Сумма после слов «на сумму основного долга» в формуле будущей неустойки — не отдельное "
    "взыскание. Сложи только самостоятельно присуждённые фиксированные суммы. "
    "Перепроверь арифметику, включая копейки."
)
REVIEW = "В первоначальном расчёте могла учитываться база будущей неустойки. Сверьте вручную."


def repair_links(act, name, trace):
    """Новую ссылку принимаем только после полной проверки ответа без смены показателей."""
    chosen = trace["attempts"][trace["chosen"]]
    original = chosen["raw"]
    check = chosen["check"]
    if not check["issues"]:
        return original, check, []

    # При совпадении всех извлечённых фактов можно совместить дословную цитату и ссылку на исход.
    def facts(r):
        return {k: v for k, v in r.items() if k not in ("quote", "outcome_paragraph")}

    for attempt in trace["attempts"]:
        other = attempt["raw"]
        if facts(original) == facts(other):
            candidate = dict(original, outcome_paragraph=other["outcome_paragraph"])
            result = inspect_prediction(candidate, act, name)
            if not result["issues"]:
                return (
                    candidate,
                    result,
                    ["Ссылка на исход взята из другой попытки с теми же фактами."],
                )
    if original["company_role"] == "defendant" and not original["published_inn"]:
        pattern = r"\bс иском к (?:(?:ооо|ао|пао) )?" + re.escape(_words(name)) + r"\b"
        for n, line in excerpts(act, name).items():
            if re.search(pattern, _words(line)):
                candidate = dict(original, party_paragraph=n)
                result = inspect_prediction(candidate, act, name)
                if not result["issues"]:
                    return (
                        candidate,
                        result,
                        ["Роль уточнена по формулировке «с иском к» в тексте."],
                    )
    return original, check, []


def revise(act, target, trace, *, live=False, folder=RUN):
    name = target["target"]
    raw, check, changes = repair_links(act, name, trace)
    item = dict(
        id=target["id"], case_number=act["case_number"], raw=raw, check=check, changes=changes
    )
    if check["issues"] or check.get("source_conflict"):
        return item
    line = court_paragraphs(act)[raw["paragraph"] - 1]
    overlap = base_overlap(line, raw["components_rub"])
    if not overlap:
        return item
    item["bases"] = [float(v) for v in overlap.elements()]
    item["check"] = dict(check, manual=check["manual"] + [REVIEW])
    record = request(payload(act, name, RECHECK), folder / "revision-cache", live)
    if record["finish_reason"] != "stop":
        raise ValueError("Повторный ответ оборван")
    candidate = strict_json(record["content"])
    result = inspect_prediction(candidate, act, name)
    item["retry"] = dict(
        key=record["request_hash"],
        feedback=RECHECK,
        usage=record["usage"],
        seconds=record["seconds"],
        raw=candidate,
        check=result,
    )
    # Не принимаем незапрошенные изменения остальных полей или замену сумм.
    stable = all(
        raw[k] == candidate.get(k) for k in raw if k not in ("quote", AWARD, "components_rub")
    )
    expected = Counter(Decimal(str(v)) for v in raw["components_rub"]) - overlap
    if (
        not result["issues"]
        and stable
        and Counter(Decimal(str(v)) for v in candidate["components_rub"]) == expected
    ):
        item["raw"] = candidate
        item["check"] = dict(result, manual=result["manual"] + [REVIEW])
        changes.append("Qwen пересчитала сумму без базы будущей неустойки.")
    else:
        changes.append("Повторный расчёт Qwen отклонён.")
        # Только подсказка аналитику. Не подменяем ответ модели и не снимаем ручную проверку.
        proposed = dict(
            raw,
            components_rub=[float(v) for v in expected.elements()],
            awarded_against_target_rub=float(sum(expected.elements())),
        )
        validation = inspect_prediction(proposed, act, name)
        if expected and not validation["issues"]:
            item["raw"] = proposed
            item["method"] = "rule"
            changes.append("Контролёр отдельно сложил фиксированные суммы без базы начислений.")
    return item


def revision(traces, *, live=False, folder=RUN):
    pairs = inputs()
    if [t["case_number"] for t in traces] != [act["case_number"] for act, _ in pairs]:
        raise ValueError("Для повторной проверки требуется весь исходный прогон в порядке набора")
    return [
        revise(act, target, t, live=live, folder=folder)
        for (act, target), t in zip(pairs, traces, strict=False)
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", help="Разрешить платные запросы при отсутствии кэша"
    )
    args = parser.parse_args()
    items = revision(run(), live=args.live)
    save(DATA / "replay" / "qwen27" / "revision.json", items)
    for item in items:
        if item["changes"] or item["check"]["issues"]:
            print(item["id"], item["changes"], item["check"]["issues"], item["raw"][AWARD])
