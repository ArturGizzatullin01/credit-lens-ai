"""Судебный набор Михаила. Правила сравнения из compare_court_cases.py Якова Марченкова."""

from __future__ import annotations

import argparse
import csv
import json
import re
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from creditlens import llm_extract
from creditlens.contracts import CourtFact, court_paragraphs
from creditlens.court_accrual import accrual_paragraphs
from creditlens.court_control import inspect_prediction
from creditlens.court_evidence import court_arithmetic, court_evidence_errors

DATA = Path(__file__).resolve().parents[1] / "data" / "courts30"
OUTCOMES = {
    "granted": "granted",
    "иск удовлетворен": "granted",
    "исковые требования удовлетворены": "granted",
    "иск удовлетворить": "granted",
    "удовлетворено полностью": "granted",
    "partially_granted": "partially_granted",
    "иск удовлетворен частично": "partially_granted",
    "иск удовлетворить частично": "partially_granted",
    "удовлетворено частично": "partially_granted",
    "denied": "denied",
    "в иске отказано": "denied",
    "в удовлетворении иска отказано": "denied",
    "в удовлетворении иска отказать": "denied",
    "отказано": "denied",
    "terminated_and_denied": "terminated_and_denied",
    "частичное прекращение и отказ": "terminated_and_denied",
    "производство частично прекращено в остальной части отказано": "terminated_and_denied",
    "взыскано с ответчика": "awarded_unspecified",
    "рассмотрено": "unknown",
}
FIELDS = ("company_role", "outcome", "awarded_against_target_rub", "identity_status")
METRICS = (*FIELDS, "outcome_and_amount", "all_four")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)


def keyed(records):
    result = {record["case_number"]: record for record in records}
    if len(result) != len(records):
        raise ValueError("Номера дел в одном входном файле должны быть уникальными.")
    return result


def normalized_outcome(value):
    if not value:
        return None
    key = " ".join(re.findall(r"[\w-]+", str(value).lower().replace("ё", "е")))
    return OUTCOMES.get(key, "unknown")


def money(value):
    return None if value is None else Decimal(str(value))


def scores(expected, prediction):
    observed = {field: prediction.get(field) for field in FIELDS}
    observed["outcome"] = normalized_outcome(observed["outcome"])
    observed["awarded_against_target_rub"] = money(observed["awarded_against_target_rub"])
    output = {
        field: None if value is None else value == expected[field]
        for field, value in observed.items()
    }
    for kind, fields in (
        ("outcome_and_amount", ("outcome", "awarded_against_target_rub")),
        ("all_four", FIELDS),
    ):
        items = [output[field] for field in fields]
        output[kind] = None if None in items else all(items)
    return observed, output


def citation_status(raw, act, gold):
    paragraph = raw.get("paragraph")
    quote = raw.get("quote")
    if type(paragraph) is not int or not isinstance(quote, str) or not quote.strip():
        return None
    lines = court_paragraphs(act)
    if not 1 <= paragraph <= len(lines) or quote not in lines[paragraph - 1]:
        return "quote_or_paragraph_mismatch"
    if paragraph not in gold["evidence_paragraphs"]["disposition"]:
        return "verbatim_outside_disposition"
    return "verbatim_in_disposition"


def summarize(rows, column):
    subsets = {"development": "development", "held_out": "held_out", "all": None}
    result = {}
    for name, split in subsets.items():
        subset = [row for row in rows if split is None or row["split"] == split]
        result[name] = {
            "cases": len(subset),
            "predictions": sum(row[column]["raw"] is not None for row in subset),
            "metrics": {
                metric: {
                    "correct": sum(row[column]["matches"][metric] is True for row in subset),
                    "available": sum(row[column]["matches"][metric] is not None for row in subset),
                    "total": len(subset),
                }
                for metric in METRICS
            },
        }
    return result


def load_dataset(directory=DATA):
    path = directory / "court_cases.json"
    gold = load(directory / "court_gold.json")
    if sha256(path.read_bytes()).hexdigest() != gold["case_texts_file_sha256"]:
        raise ValueError("Контрольная сумма набора не совпадает с версией разметки")
    acts = keyed(load(path))
    targets = keyed(load(directory / "targets.json"))
    labels = keyed(gold["cases"])
    if len(acts) != 30 or acts.keys() != targets.keys() or acts.keys() != labels.keys():
        raise ValueError("Ожидаются 30 уникальных дел с совпадающими номерами")
    if {t["id"] for t in targets.values()} != set(range(1, 31)):
        raise ValueError("Нарушена нумерация компаний")
    for number, target in targets.items():
        act, row = acts[number], labels[number]
        split = "development" if target["id"] <= 10 else "held_out"
        if (
            row["split"] != split
            or row["id"] != target["id"]
            or row["target"] != target["target"]
            or any(row[k] != act[k] for k in ("date", "source_id", "source_url"))
            or sha256(act["text"].encode()).hexdigest() != row["source_text_sha256"]
        ):
            raise ValueError(f"{number}: расходятся данные решения, компании или группы")
        lines = court_paragraphs(act)
        if [f"[{i}] {s}" for i, s in enumerate(lines, 1)] != act["text"].splitlines():
            raise ValueError(f"{number}: нарушена нумерация абзацев")
        for group in row["evidence_paragraphs"].values():
            for n in group if isinstance(group, list) else [group]:
                if type(n) is not int or not 1 <= n <= len(lines):
                    raise ValueError(f"{number}: нет абзаца {n}")
    return acts, sorted(labels.values(), key=lambda row: row["id"])


def check_prediction(raw, act, target, inn):
    """Проверка сохранённого ответа без передачи эталонных выводов контролёру."""
    for key in ("company_role", "outcome", "identity_status"):
        if raw.get(key) is not None and not isinstance(raw[key], str):
            raise ValueError(f"{act['case_number']}: ожидается строка в поле {key}")
    for key in ("claim_amount_rub", "awarded_against_target_rub"):
        value = raw.get(key)
        if value is not None and (
            type(value) not in (int, float, Decimal) or not money(value).is_finite() or value < 0
        ):
            raise ValueError(f"{act['case_number']}: неверная сумма в поле {key}")
    if "party_paragraph" in raw and "components_rub" in raw:
        result = inspect_prediction(raw, act, target)
        errors = result["issues"] + result["manual"]
        if accrual_paragraphs(act):
            errors.append("Проверьте базу для будущих начислений.")
        if raw.get("review_required") and not errors:
            errors.append("В исходном отчёте назначена ручная проверка.")
        if raw.get("identity_status") == "verified" and raw.get("published_inn") != inn:
            errors.append("identity_status: ИНН не совпал с проверяемым или не задан")
        return errors
    evidence = dict(raw.get("evidence") or {})
    if "paragraph" in raw or "quote" in raw:
        evidence.setdefault(
            "awarded_against_target_rub",
            {
                "paragraph": raw.get("paragraph"),
                "quote": raw.get("quote"),
            },
        )
    fact = CourtFact(
        case_number=act["case_number"],
        target_inn=inn or "",
        company_name_in_act=target,
        company_role=raw.get("company_role") or "unknown",
        claim_amount_rub=raw.get("claim_amount_rub"),
        awarded_against_target_rub=raw.get("awarded_against_target_rub"),
        outcome=raw.get("outcome") or "unknown",
        instance=act["instance"],
        identity_status=raw.get("identity_status") or "unverified",
        source_id=act["source_id"],
        source_url=act["source_url"],
        locator="",
        evidence=llm_extract._court_evidence(evidence),
        extraction_mode="llm",
    )
    errors = court_evidence_errors(fact, act, inn or "")
    if normalized_outcome(fact.outcome) in (None, "unknown", "awarded_unspecified"):
        errors.append("outcome: исход не указан")
    if fact.awarded_against_target_rub is None:
        errors.append("awarded_against_target_rub: сумма неизвестна")
    if fact.company_role == "unknown":
        errors.append("company_role: роль не указана")
    if fact.identity_status != "verified":
        errors.append("identity_status: компания не подтверждена по ИНН")
    return errors


def compare(acts, cases, predictions):
    answers = keyed(predictions)
    if answers.keys() - acts.keys():
        raise ValueError("Ответы содержат неизвестное дело")
    rows = []
    for case in cases:
        number = case["case_number"]
        act = acts[number]
        # Только для совместимости с исходным замером Якова. Не передаём нули модели.
        inn = case["target_inn"]
        parser = llm_extract.parse_court_act_deterministic(
            act, inn or "0000000000", case["target"]
        ).to_dict()
        parser["target_inn"] = inn
        checks = court_arithmetic(act)
        raw = answers.get(number)
        errors = check_prediction(raw, act, case["target"], inn) if raw is not None else []
        citation = raw or {}
        if "paragraph" not in citation:
            citation = (citation.get("evidence") or {}).get("awarded_against_target_rub") or {}
        expected = case["expected"]
        observed, flags = scores(expected, parser)
        model_observed, model_flags = scores(expected, raw or {})
        conflict = any(c["difference_rub"] for c in checks)
        rows.append(
            {
                "id": case["id"],
                "case_number": number,
                "split": case["split"],
                "target": case["target"],
                "source_url": act["source_url"],
                "evidence_paragraphs": case["evidence_paragraphs"]["disposition"],
                "expected": {field: expected[field] for field in FIELDS},
                "parser": {"raw": parser, "observed": observed, "matches": flags},
                "qwen": {
                    "raw": raw,
                    "observed": model_observed,
                    "matches": model_flags,
                    "citation_status": citation_status(citation, act, case),
                },
                "control": {
                    "arithmetic": checks,
                    "prediction_errors": errors,
                    "review_required": True
                    if conflict
                    else (bool(errors) if raw is not None else None),
                },
            }
        )
    return {
        "parser_module_sha256": sha256(Path(llm_extract.__file__).read_bytes()).hexdigest(),
        "summary": {column: summarize(rows, column) for column in ("parser", "qwen")},
        "cases": rows,
    }


def export(report, output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "comparison.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=float) + "\n", encoding="utf-8"
    )
    rows = report["cases"]
    with (output_dir / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as file:
        fields = ["id", "case_number", "split", "target", "source_url", "evidence_paragraphs"]
        header = (
            fields
            + [f"{column}_{field}" for column in ("gold", "parser", "qwen") for field in FIELDS]
            + ["parser_outcome_amount_ok", "qwen_outcome_amount_ok", "qwen_citation_status"]
        )
        writer = csv.writer(file, delimiter=";")
        writer.writerow(header)
        for row in rows:
            expected = row["expected"]
            parsed = row["parser"]["observed"]
            model = row["qwen"]["observed"]
            writer.writerow(
                [
                    row[field]
                    if field != "evidence_paragraphs"
                    else ", ".join(map(str, row[field]))
                    for field in fields
                ]
                + [source[field] for source in (expected, parsed, model) for field in FIELDS]
                + [
                    row["parser"]["matches"]["outcome_and_amount"],
                    row["qwen"]["matches"]["outcome_and_amount"],
                    row["qwen"]["citation_status"],
                ]
            )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--llm-predictions", type=Path, default=DATA / "qwen_demo.json")
    cli.add_argument("--output", type=Path, default=DATA / "replay")
    args = cli.parse_args()
    report = compare(*load_dataset(), load(args.llm_predictions))
    export(report, args.output)
    for name, summary in report["summary"].items():
        for split, result in summary.items():
            n = result["cases"]
            print(f"{name} · {split} · ответов {result['predictions']}/{n}")
            for field, counts in result["metrics"].items():
                print(
                    f"  {field}: {counts['correct']}/{counts['available']}"
                    if counts["available"]
                    else f"  {field}: нет данных"
                )


if __name__ == "__main__":
    main()
