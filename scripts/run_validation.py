"""Прогон валидационного набора из 12 досье во всех режимах и сохранение отчётов метрик.

Результаты: data/validation/runs/<run>/ и data/validation/metrics_report_<run>.json, где
<run> — имя режима (`llm`, `hybrid`, `deterministic`) плюс суффикс `--suffix`, если он задан.
Отчёт содержит метрики качества и блок `efficiency` — токены LLM и время исполнения.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from creditlens.contracts import strict_json  # noqa: E402
from creditlens.llm_extract import (  # noqa: E402
    CP3_MODELS,
    DEFAULT_LLM_MODEL,
    DEFAULT_OLLAMA_URL,
    DEFAULT_PROVIDER,
)
from creditlens.metrics import evaluate_dataset_runs  # noqa: E402
from creditlens.pipeline import run_dossier_pipeline  # noqa: E402

DOSSIERS_DIR = REPO_ROOT / "data" / "dossiers"
VAL_DIR = REPO_ROOT / "data" / "validation"
CACHE_DIR = VAL_DIR / "llm_cache"


def run_benchmark(
    modes: tuple[str, ...] = ("deterministic", "llm", "hybrid"),
    cache_only: bool = False,
    *,
    model: str = DEFAULT_LLM_MODEL,
    llm_url: str = DEFAULT_OLLAMA_URL,
    provider: str = DEFAULT_PROVIDER,
    suffix: str = "",
    max_review_rounds: int = 2,
    only: list[str] | None = None,
    fresh: bool = False,
    output_dir: Path = VAL_DIR,
    cache_dir: Path = CACHE_DIR,
) -> None:
    gt = strict_json((VAL_DIR / "ground_truth.json").read_text(encoding="utf-8"))
    if only:
        gt = [item for item in gt if item["dossier_id"] in only]
    if fresh and cache_only:
        raise ValueError("Выберите либо свежий инференс, либо воспроизведение кэша")
    if not gt:
        raise ValueError("В выборке нет запрошенных досье")
    if not set(modes) <= {"deterministic", "llm", "hybrid"}:
        raise ValueError("Неизвестный режим")
    if any(ch in suffix for ch in "/\\"):
        raise ValueError("Суффикс не должен содержать путь")

    for mode in modes:
        run_name = f"{mode}{suffix}"
        t0 = time.monotonic()
        preds: dict[str, dict] = {}
        mode_dir = output_dir / "runs" / run_name
        mode_dir.mkdir(parents=True, exist_ok=True)

        for item in gt:
            did = item["dossier_id"]
            res = run_dossier_pipeline(
                DOSSIERS_DIR / did,
                mode=mode,
                cache_dir=None if fresh else cache_dir,
                allow_cache_only=cache_only,
                llm_model=model,
                ollama_url=llm_url,
                provider=provider,
                max_review_rounds=max_review_rounds,
            )
            preds[did] = res
            (mode_dir / f"{did}.json").write_text(
                json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            (mode_dir / f"{did}_memo.md").write_text(res["credit_memo_markdown"], encoding="utf-8")
            t = res["telemetry"]
            print(
                f"  {did}: {t['llm_calls']} вызовов LLM, {t['total_tokens']} токенов, "
                f"{t['wall_seconds']:.1f} с, контролёр: {res['review_status']}",
                flush=True,
            )

        elapsed = round(time.monotonic() - t0, 2)
        report = evaluate_dataset_runs(gt, preds, DOSSIERS_DIR)
        report["mode"] = mode
        report["run_name"] = run_name
        report["llm_model"] = model if mode != "deterministic" else None
        report["cache_only"] = cache_only
        report["elapsed_seconds"] = elapsed
        report["fresh"] = fresh
        report["thinking_chars"] = sum(d["telemetry"]["thinking_chars"] for d in preds.values())
        report["context_truncated_calls"] = sum(
            d["telemetry"]["context_truncated_calls"] for d in preds.values()
        )
        out_path = output_dir / f"metrics_report_{run_name}.json"
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        ext = report["extraction"]
        disc = report["discrepancy_detection"]
        rk = report["risk_detection"]
        eff = report["efficiency"]
        print(
            f"[{run_name}] {elapsed}s | Text PDF: "
            f"{ext['text_pdf_correct']}/{ext['text_pdf_total']} ({ext['text_pdf_accuracy_pct']}%) "
            "| "
            f"Scan: {ext['scan_pdf_correct']}/{ext['scan_pdf_total']} | "
            f"Discrepancy R={disc['recall_pct']}% P={disc['precision_pct']}% | "
            f"Risk R={rk['recall_pct']}% P={rk['precision_pct']}% | "
            f"Verifiability={report['claim_verifiability']['verifiability_pct']}% | "
            f"Completeness={report['memo_completeness']['completeness_pct']}% | "
            f"Critical={report['critical_errors']['count']}",
            flush=True,
        )
        print(
            f"[{run_name}] затраты: {eff['llm_calls']} вызовов LLM (живых "
            f"{eff['llm_calls_live']}), "
            f"{eff['total_tokens']} токенов ({', '.join(eff['tokens_sources']) or '—'}), "
            f"медиана {eff['tokens_per_dossier']['median']} токенов/досье, "
            f"повторы verifier {eff['verifier_retry_share_pct']}%, перезапуски контролёра "
            f"{eff['review_rerun_share_pct']}%, "
            f"время LLM медиана {eff['llm_seconds_per_dossier']['median']} с/досье",
            flush=True,
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--modes", nargs="+", default=["deterministic", "llm", "hybrid"])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--fresh", action="store_true", help="Не читать и не записывать кэш LLM")
    parser.add_argument("--output-dir", type=Path, default=None, help="Каталог результатов прогона")
    group.add_argument("--cp3", action="store_true", help="Офлайн по отдельному кэшу ЧП3")
    group.add_argument(
        "--cache-only", action="store_true", help="Только сохранённые ответы LLM, без сети"
    )
    parser.add_argument("--model", default=DEFAULT_LLM_MODEL)
    parser.add_argument("--llm-url", default=DEFAULT_OLLAMA_URL)
    parser.add_argument("--provider", choices=("ollama", "openai"), default=DEFAULT_PROVIDER)
    parser.add_argument("--suffix", default="", help="Суффикс имени прогона, например _qwen3-4b")
    parser.add_argument("--max-review-rounds", type=int, default=2)
    parser.add_argument("--only", nargs="+", default=None, help="Прогнать только указанные досье")
    args = parser.parse_args()
    default_dir = VAL_DIR
    if args.cp3:
        if args.model not in CP3_MODELS or args.provider != "ollama":
            parser.error("--cp3 поддерживает Ollama и модели " + ", ".join(CP3_MODELS))
        default_dir = VAL_DIR / "checkpoint3" / "replay" / CP3_MODELS[args.model]
    run_benchmark(
        tuple(args.modes),
        cache_only=args.cache_only or args.cp3,
        cache_dir=VAL_DIR / "checkpoint3" / "llm_cache" if args.cp3 else CACHE_DIR,
        model=args.model,
        llm_url=args.llm_url,
        provider=args.provider,
        suffix=args.suffix,
        max_review_rounds=args.max_review_rounds,
        only=args.only,
        fresh=args.fresh,
        output_dir=args.output_dir or default_dir,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
