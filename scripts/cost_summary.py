"""Сводная таблица качества и затрат по отчётам metrics_report_*.json (Markdown для отчёта).

python3 scripts/cost_summary.py                       # архивные замеры ЧП2
python3 scripts/cost_summary.py --dir data/validation/checkpoint3/replay/30b
python3 scripts/cost_summary.py llm llm_qwen3-4b      # выбранные прогоны
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

VAL_DIR = Path(__file__).resolve().parent.parent / "data" / "validation"


def _n(v: float | int | None, digits: int = 0) -> str:
    if v is None:
        return "н/д"
    return f"{v:,.{digits}f}".replace(",", " ").replace(".", ",")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dir", type=Path, default=VAL_DIR / "checkpoint2", help="Каталог с отчётами"
    )
    parser.add_argument("names", nargs="*", help="Имена прогонов без metrics_report_ и .json")
    args = parser.parse_args(argv)
    names = args.names or sorted(
        p.stem.removeprefix("metrics_report_") for p in args.dir.glob("metrics_report_*.json")
    )
    if not names:
        parser.error(f"Нет отчётов в {args.dir}")
    rows = []
    for name in names:
        rep = json.loads((args.dir / f"metrics_report_{name}.json").read_text(encoding="utf-8"))
        eff = rep.get("efficiency") or {}
        ext, disc, rk = rep["extraction"], rep["discrepancy_detection"], rep["risk_detection"]
        tok = eff.get("tokens_per_dossier") or {}
        wall = eff.get("pipeline_wall_seconds_per_dossier") or {}
        llm_s = eff.get("llm_seconds_per_dossier") or {}
        rows.append(
            [
                name,
                rep.get("llm_model") or "—",
                f"{ext['text_pdf_correct']}/{ext['text_pdf_total']}",
                f"{_n(rk['recall_pct'], 1)} / {_n(rk['precision_pct'], 1)}",
                f"{_n(disc['recall_pct'], 1)} / {_n(disc['precision_pct'], 1)}",
                str(rep["critical_errors"]["count"]),
                _n(eff.get("total_tokens")),
                f"{_n(tok.get('median'))} / {_n(tok.get('p95'))}",
                f"{_n(eff.get('verifier_retry_share_pct'), 1)}% / "
                f"{_n(eff.get('review_rerun_share_pct'), 1)}%",
                f"{_n(llm_s.get('median'), 1)} / {_n(llm_s.get('p95'), 1)}"
                if llm_s.get("median") is not None
                else "н/д",
                _n(wall.get("sum"), 1),
                ", ".join(
                    f"{k}: {v}" for k, v in sorted((eff.get("review_status_counts") or {}).items())
                ),
                ", ".join(eff.get("tokens_sources") or []) or "—",
            ]
        )
    head = [
        "Прогон",
        "Модель",
        "Извлечение (текст)",
        "Риски R / P, %",
        "Расхождения R / P, %",
        "Крит. ошибки",
        "Токенов всего",
        "Токенов на досье: медиана / p95",
        "Доля токенов: повтор verifier / перезапуск контролёра",
        "Время LLM на досье, с: медиана / p95",
        "Время прогона в этом запуске, с",
        "Вердикты контролёра",
        "Источник токенов",
    ]
    print("| " + " | ".join(head) + " |")
    print("|" + "|".join("---" for _ in head) + "|")
    for r in rows:
        print("| " + " | ".join(r) + " |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
