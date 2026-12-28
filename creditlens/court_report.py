"""Офлайн-отчёт. Загружаем разметку только после завершения всех проверок."""

import argparse
import csv
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from creditlens.contracts import court_paragraphs
from creditlens.court_baseline import decide
from creditlens.court_control import AWARD, COSTS
from creditlens.court_model import MODEL
from creditlens.court_revision import revision
from creditlens.court_run import DATA, inputs, run, save
from creditlens.courts30 import citation_status, compare, load_dataset, money, scores, summarize

EXTRA = {
    COSTS: "Судебные расходы",
    "components_rub": "Состав взыскания",
    "joint_and_several": "Солидарность",
    "ongoing_accrual": "Дальнейшие начисления",
    "quote": "Дословная цитата в размеченном абзаце",
    "outcome_paragraph": "Абзац исхода в разметке",
    "party_paragraph": "Абзац роли в разметке",
}
STAGES = ("first", "qwen", "revision")


def audit(rows, stage):
    """Номера дел для ручного разбора. Не приписываем любую ошибку суммы другому должнику."""
    groups = {"missing": [], "missed_award": [], "false_award": [], "wrong_nonzero": []}
    if stage != "parser":
        groups.update(
            needs_review=[],
            routed=[],
            extra_review=[],
            unsafe_acceptance=[],
            complete_with_references=[],
        )
    for r in rows:
        item = r[stage]
        gold, observed = r["expected"][AWARD], item["observed"][AWARD]
        if observed is None:
            groups["missing"].append(r["id"])
        elif gold != observed:
            key = "missed_award" if not observed else "false_award" if not gold else "wrong_nonzero"
            groups[key].append(r["id"])
        if stage == "parser":
            continue
        if r["review_reasons"]:
            groups["needs_review"].append(r["id"])
            if item["review_required"]:
                groups["routed"].append(r["id"])
        elif item["review_required"]:
            groups["extra_review"].append(r["id"])
        flags = item["matches"]
        supported = all(
            flags[key] for key in ("all_four", "quote", "party_paragraph", "outcome_paragraph")
        )
        if not r["review_reasons"] and supported and not item["check"]["issues"]:
            groups["complete_with_references"].append(r["id"])
        if not item["review_required"] and (r["review_reasons"] or not supported):
            groups["unsafe_acceptance"].append(r["id"])
    return groups


def evaluation(item, case, act):
    raw, check = item["raw"], item["check"]
    gold, refs = case["expected"], case["evidence_paragraphs"]
    observed, matches = scores(gold, raw)
    observed[COSTS] = money(raw[COSTS])
    status = citation_status(raw, act, case)
    matches.update(
        {
            COSTS: observed[COSTS] == gold[COSTS],
            "components_rub": Counter(map(money, raw["components_rub"]))
            == Counter(gold["components_rub"]),
            "joint_and_several": raw["joint_and_several"] is gold["joint_and_several"],
            "ongoing_accrual": raw["ongoing_accrual"] is gold["ongoing_accrual"],
            "quote": status == "verbatim_in_disposition",
            "outcome_paragraph": raw["outcome_paragraph"] in refs["disposition"],
            "party_paragraph": raw["party_paragraph"] in refs["role_and_identity"],
        }
    )
    return dict(
        raw=raw,
        observed=observed,
        matches=matches,
        citation_status=status,
        check=check,
        review_required=bool(check["manual"] or check["issues"]),
    )


def totals(attempts):
    return dict(
        requests=len(attempts),
        tokens=sum(a["usage"]["total_tokens"] for a in attempts),
        usd=str(sum(Decimal(str(a["usage"]["cost"])) for a in attempts)),
        request_seconds=round(sum(a["seconds"] for a in attempts), 3),
    )


def report():
    traces = run()
    revised = revision(traces)
    rules = {t["case_number"]: decide(act, t["target"]) for act, t in inputs()}
    acts, cases = load_dataset()
    result = compare(acts, cases, [])
    result["model"] = MODEL
    result["usage"] = {
        "protocol": totals([a for t in traces for a in t["attempts"]]),
        "after_review": totals([t["retry"] for t in revised if "retry" in t]),
    }
    rows = result["cases"]
    for row, case, trace, update in zip(rows, cases, traces, revised, strict=False):
        if row["case_number"] != trace["case_number"]:
            raise ValueError("Разметка и запросы относятся к разным делам")
        row["expected"][COSTS] = case["expected"][COSTS]
        outcome, amount = rules[row["case_number"]]
        row["rules_after_review"] = {"outcome": outcome, AWARD: amount}
        row["review_reasons"] = case["expected"]["review_reasons"]
        row["usage"] = totals(trace["attempts"])
        row["arithmetic"] = row.pop("control")["arithmetic"]
        row["attempts"], row["chosen"] = trace["attempts"], trace["chosen"]
        row["changes"] = update["changes"]
        for key in ("bases", "method", "retry"):
            if key in update:
                row[key] = update[key]
        for stage, item in zip(
            STAGES, (trace["attempts"][0], trace["attempts"][trace["chosen"]], update), strict=False
        ):
            row[stage] = evaluation(item, case, acts[row["case_number"]])
    for stage in STAGES:
        summary = summarize(rows, stage)
        for group, stats in summary.items():
            subset = [r[stage] for r in rows if group == "all" or r["split"] == group]
            stats["manual"] = sum(x["review_required"] for x in subset)
            stats["issues"] = sum(bool(x["check"]["issues"]) for x in subset)
            stats["auto_errors"] = sum(
                not x["review_required"] and not x["matches"]["all_four"] for x in subset
            )
            accepted = len(subset) - stats["manual"]
            stats["accepted"] = accepted
            stats["coverage_pct"] = round(100 * accepted / len(subset), 2) if subset else None
            stats["error_pct_among_accepted"] = (
                round(100 * stats["auto_errors"] / accepted, 2) if accepted else None
            )
            for key in EXTRA:
                stats["metrics"][key] = dict(
                    correct=sum(x["matches"][key] for x in subset),
                    total=len(subset),
                    available=len(subset),
                )
        result["summary"][stage] = summary
    for stage, summary in result["summary"].items():
        for group, stats in summary.items():
            subset = [r for r in rows if group == "all" or r["split"] == group]
            stats["audit"] = audit(subset, stage)
    # Не смешиваем подобранные после эксперимента правила с исходными результатами.
    result["diagnostic"] = {}
    for group in ("development", "held_out"):
        subset = [r for r in rows if r["split"] == group]
        correct = [
            r["id"]
            for r in subset
            if all(r["rules_after_review"][k] == r["expected"][k] for k in ("outcome", AWARD))
        ]
        result["diagnostic"][group] = dict(
            cases=len(subset),
            rules_correct=correct,
            defendants=sum(r["expected"]["company_role"] == "defendant" for r in subset),
            unverified=sum(r["expected"]["identity_status"] == "unverified" for r in subset),
        )
    return acts, cases, result


def export_review(result, acts, path):
    """Лист второго проверяющего. Разметка и более поздние исправления не подсказывают ответ."""
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out, delimiter=";")
        writer.writerow(
            [
                "№",
                "Дело",
                "Компания",
                "Проверяемое поле",
                "Вывод Qwen",
                "Абзац",
                "Текст абзаца",
                "Цитата Qwen о взыскании или основании нуля",
                "Источник",
                "Подтверждается (да / нет / недостаточно данных)",
                "Комментарий проверяющего",
            ]
        )
        for row in result["cases"]:
            raw = row["qwen"]["raw"]
            lines = court_paragraphs(acts[row["case_number"]])
            fields = [
                ("Роль", raw["company_role"], raw["party_paragraph"]),
                (
                    "ИНН в тексте",
                    raw["published_inn"] or raw["identity_status"],
                    raw["party_paragraph"],
                ),
                ("Исход иска", raw["outcome"], raw["outcome_paragraph"]),
                ("Взыскано с компании", str(raw[AWARD]).replace(".", ","), raw["paragraph"]),
            ]
            for label, value, n in fields:
                quote = raw["quote"] if label == "Взыскано с компании" else ""
                writer.writerow(
                    [
                        row["id"],
                        row["case_number"],
                        row["target"],
                        label,
                        value,
                        n,
                        lines[n - 1] if n else "",
                        quote,
                        row["source_url"],
                        "",
                        "",
                    ]
                )


def export(result, folder):
    rows = result["cases"]
    folder.mkdir(parents=True, exist_ok=True)
    save(
        folder / "trace.json",
        [{k: r[k] for k in ("id", "case_number", "attempts", "chosen")} for r in rows],
    )
    for stage, name in zip(STAGES, ("first", "final", "reviewed"), strict=False):
        answers = []
        for row in rows:
            answer = dict(row[stage]["raw"], case_number=row["case_number"])
            if stage == "revision":
                answer.update(review_required=row[stage]["review_required"], changes=row["changes"])
            answers.append(answer)
        save(folder / (name + ".json"), answers)
    (folder / "report.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=float) + "\n", encoding="utf-8"
    )
    with (folder / "results.csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out, delimiter=";")
        writer.writerow(
            [
                "№",
                "Дело",
                "Компания",
                "Группа",
                "Сумма по разметке",
                "Парсер ЧП3",
                "Qwen · первый ответ",
                "Qwen · выбранный ответ",
                "После доработки (кандидат)",
                "Исход по разметке",
                "Исход парсера ЧП3",
                "Исход Qwen",
                "Исход по правилам после разбора ошибок",
                "Сумма по правилам после разбора ошибок",
                "Роль Qwen",
                "Статус ИНН Qwen",
                "Расходы по разметке",
                "Расходы Qwen",
                "Абзац суммы Qwen",
                "Абзац исхода Qwen",
                "Запросов по протоколу",
                "Выбранный ответ",
                "Замечания к ответу",
                "Ручная проверка по протоколу",
                "Доработка",
                "Причины проверки после доработки",
                "Токены по протоколу",
                "Секунды по протоколу",
                "Стоимость по протоколу (USD)",
                "Источник",
            ]
        )

        def rub(value):
            return "" if value is None else f"{value:.2f}".replace(".", ",")

        for r in rows:
            expected = r["expected"]
            q = r["qwen"]["raw"]
            check = r["revision"]["check"]
            writer.writerow(
                [
                    r["id"],
                    r["case_number"],
                    r["target"],
                    r["split"],
                    rub(expected[AWARD]),
                    *[rub(r[col]["observed"][AWARD]) for col in ("parser", *STAGES)],
                    expected["outcome"],
                    r["parser"]["observed"]["outcome"],
                    q["outcome"],
                    r["rules_after_review"]["outcome"],
                    rub(r["rules_after_review"][AWARD]),
                    q["company_role"],
                    q["identity_status"],
                    rub(expected[COSTS]),
                    rub(q[COSTS]),
                    q["paragraph"],
                    q["outcome_paragraph"],
                    len(r["attempts"]),
                    r["chosen"] + 1,
                    " ".join(r["qwen"]["check"]["issues"]),
                    "да" if r["qwen"]["review_required"] else "нет",
                    " ".join(r["changes"]),
                    " ".join(check["issues"] + check["manual"]),
                    r["usage"]["tokens"],
                    str(r["usage"]["request_seconds"]).replace(".", ","),
                    r["usage"]["usd"].replace(".", ","),
                    r["source_url"],
                ]
            )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=DATA / "replay" / "qwen27")
    args = cli.parse_args()
    acts, _, result = report()
    export(result, args.output)
    export_review(result, acts, args.output / "review-template.csv")
    for stage, summary in result["summary"].items():
        for subset, group in summary.items():
            print(
                stage,
                subset,
                "исход и сумма",
                str(group["metrics"]["outcome_and_amount"]["correct"]) + "/" + str(group["cases"]),
                "ручная проверка",
                group.get("manual", "—"),
            )
    for group, diag in result["diagnostic"].items():
        print(
            "Дополнительные правила после разбора ошибок",
            group,
            len(diag["rules_correct"]),
            "из",
            diag["cases"],
        )
    print(result["usage"])
