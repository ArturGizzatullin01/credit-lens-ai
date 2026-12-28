"""Сравнение на имеющихся актах. Только локальная Ollama, по умолчанию без сети."""

import argparse
from decimal import InvalidOperation
from pathlib import Path
from tempfile import TemporaryDirectory

from creditlens.contracts import court_paragraphs
from creditlens.court_run import DATA, inputs, save
from creditlens.courts30 import load_dataset, scores
from creditlens.dossier import _court_input
from creditlens.llm_extract import cached_llm_call
from creditlens.pipeline import run_dossier_pipeline

METHODS = ("deterministic", "simple", "first", "llm")
PILOT = (6, 7, 27)
MODEL = "qwen3:4b"
URL = "http://127.0.0.1:11434"
CACHE = DATA / "app_4b"
INN = "0000000000"
AWARD = "awarded_against_target_rub"
PROMPT = (
    "Определи исход иска в целом и сколько рублей взыскано именно с целевой компании "
    "по существу, без судебных расходов и будущих начислений. Верни только JSON "
    "с ключами outcome (granted, partially_granted, denied, terminated_and_denied или unknown) "
    "и awarded_against_target_rub (число, при отсутствии взыскания 0, если неизвестно null)."
)


def predict(act, target, method, live):
    company = target["target"]
    doc = _court_input(
        dict(company=company, court_text=act["text"], case_number=act["case_number"]), True
    )
    if method == "simple":
        numbered = "\n".join(f"[{i}] {s}" for i, s in enumerate(court_paragraphs(doc), 1))
        prompt = (
            f"Целевой заёмщик: {company} (ИНН {INN})\n"
            f"Номер дела: {doc['case_number']}\nТЕКСТ СУДЕБНОГО АКТА:\n{numbered}"
        )
        answer, _, call = cached_llm_call(
            "simple",
            f"{MODEL}|{PROMPT}|{prompt}",
            PROMPT,
            prompt,
            cache_dir=CACHE,
            base_url=URL,
            model=MODEL,
            provider="ollama",
            allow_cache_only=not live,
        )
        return answer, 1, call.total_tokens, call.context_truncated

    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        save(folder / "dossier_meta.json", dict(target_inn=INN, company_name=company))
        save(folder / "court_cases.json", [doc])
        result = run_dossier_pipeline(
            folder,
            mode="llm" if method == "first" else method,
            max_review_rounds=0 if method == "first" else 2,
            cache_dir=CACHE,
            allow_cache_only=not live,
            ollama_url=URL,
            provider="ollama",
            llm_model=MODEL,
        )
    tel = result["telemetry"]
    if tel["llm_calls_failed"] or (method != "deterministic" and not tel["llm_calls_successful"]):
        raise RuntimeError(f"Нет полного ответа модели для дела {target['id']}")
    return (
        result["court_facts"][0],
        tel["llm_calls"],
        tel["total_tokens"] or 0,
        any(c.get("context_truncated") for c in tel["calls"]),
    )


def evaluate(rows):
    _, labels = load_dataset()
    gold = {case["case_number"]: case for case in labels}
    for row in rows:
        case = gold[row["case_number"]]
        row["split"] = case["split"]
        for method in METHODS:
            if method not in row:
                continue
            item = row[method]
            try:
                _, matches = scores(case["expected"], item)
            except InvalidOperation:
                matches = {"outcome_and_amount": False, AWARD: False}
            item["correct"] = matches["outcome_and_amount"] is True
            item["amount_correct"] = matches[AWARD] is True
    for split in ("development", "held_out"):
        for method in METHODS:
            items = [r[method] for r in rows if r["split"] == split and method in r]
            if not items:
                continue
            accepted = [x for x in items if x["review_required"] is False]
            print(
                split,
                method,
                "исход и сумма",
                sum(x["correct"] for x in items),
                "/",
                len(items),
                "сумма",
                sum(x["amount_correct"] for x in items),
                "вызовы",
                sum(x["calls"] for x in items),
                "токены",
                sum(x["tokens"] for x in items),
                "риск обрезки",
                sum(x["truncated"] for x in items),
            )
            if method in ("llm", "deterministic"):
                print(
                    "Принято",
                    len(accepted),
                    "из них ошибок",
                    sum(not x["correct"] for x in accepted),
                )
    save(DATA / "replay" / "app_4b.json", rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", help="Заполнить пропуски через локальную Qwen3 4B"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--all", action="store_true", help="Применить модель ко всем 30 актам")
    group.add_argument(
        "--cases",
        type=int,
        nargs="+",
        choices=range(1, 31),
        default=PILOT,
        help="Номера дел для модели (по умолчанию 6, 7, 27). Парсер проверяется на всех делах",
    )
    args = parser.parse_args()
    rows = []
    for act, target in inputs():
        row = {"id": target["id"], "case_number": act["case_number"]}
        for method in METHODS:
            if method != "deterministic" and not args.all and target["id"] not in args.cases:
                continue
            fact, calls, tokens, truncated = predict(act, target, method, args.live)
            row[method] = dict(
                outcome=fact.get("outcome"),
                awarded_against_target_rub=fact.get(AWARD),
                review_required=fact.get("review_required") if method != "simple" else None,
                calls=calls,
                tokens=tokens,
                truncated=bool(truncated),
            )
        rows.append(row)
        print("Обработано", len(rows), flush=True)
    evaluate(rows)


if __name__ == "__main__":
    main()
