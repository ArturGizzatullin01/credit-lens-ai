"""Приёмка отдельного кэша и повторной выгрузки двух форм ГИР БО."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from creditlens.ingest import select_girbo_report
from scripts.run_validation import run_benchmark

DATA = Path(__file__).resolve().parents[1] / "data"
CP3 = DATA / "validation/checkpoint3"


def snapshot() -> dict[str, str]:
    return {
        f.name: hashlib.sha256(f.read_bytes()).hexdigest()
        for f in (CP3 / "llm_cache").glob("*.json")
    }


class Acceptance(unittest.TestCase):
    def test_published_forms(self) -> None:
        files = sorted((CP3 / "sources").glob("*.json"))
        self.assertEqual(len(files), 16)
        for folder in sorted((DATA / "dossiers").glob("d0[1-8]_*")):
            card = json.loads((folder / "girbo_card.json").read_bytes())
            raw = json.loads((folder / "girbo_bfo.json").read_bytes())
            meta = json.loads((folder / "dossier_meta.json").read_bytes())
            year = int(meta["target_year"])
            for y in (year, year - 1):
                with self.subTest(dossier=folder.name, year=y):
                    saved = json.loads(
                        (CP3 / "sources" / f"{folder.name[:3]}-{y}.json").read_bytes()
                    )
                    _, corr, _ = select_girbo_report(card, raw, meta["target_inn"], str(y))
                    self.assertEqual(saved["id"], folder.name[:3])
                    self.assertTrue(saved["same_as_dataset"])
                    self.assertEqual(saved["year"], y)
                    self.assertEqual(
                        saved["pdf"], f"https://bo.nalog.gov.ru/download/bfo/pdf/{corr['id']}"
                    )
                    self.assertRegex(saved["pdf_sha256"], r"^[0-9a-f]{64}$")
                    self.assertEqual(saved["correction"], corr["correctionVersion"])
                    self.assertEqual(len(saved["values_thousand_rub"]), 12)
                    for key, value in saved["values_thousand_rub"].items():
                        block = "balance" if key[-4] == "1" else "financialResult"
                        self.assertEqual(value, corr[block].get(key))

    def test_cp3_cache_is_self_contained(self) -> None:
        before = snapshot()
        self.assertTrue(before)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("creditlens.llm_extract.call_llm_json", side_effect=AssertionError("network")),
        ):
            out = Path(tmp)
            for tag in ("27b", "30b", "4b"):
                summary = json.loads((CP3 / f"summary_{tag}.json").read_bytes())
                with self.subTest(model=summary["llm_model"]), redirect_stdout(StringIO()):
                    run_benchmark(
                        ("llm", "hybrid"),
                        model=summary["llm_model"],
                        cache_only=True,
                        output_dir=out,
                        cache_dir=CP3 / "llm_cache",
                    )
                    for mode in ("llm", "hybrid"):
                        measured = json.loads((out / f"metrics_report_{mode}.json").read_bytes())
                        self.assertEqual(measured["dossiers_count"], 12)
                        real = measured["by_origin"]["real_regression"]
                        synthetic = measured["by_origin"]["synthetic"]
                        self.assertEqual((real["dossiers"], synthetic["dossiers"]), (8, 4))
                        self.assertEqual(real["discrepancies"]["tp"], 0)
                        self.assertEqual(synthetic["discrepancies"]["tp"], 2)
                        self.assertEqual(measured["efficiency"]["llm_calls_live"], 0)
                        self.assertGreater(measured["efficiency"]["llm_calls"], 0)
                        self.assertEqual(measured["thinking_chars"], 0)
                        self.assertEqual(measured["context_truncated_calls"], 0)
                        self.assertEqual(measured["extraction"]["scan_pdf_correct"], 0)
                        for key, tp in (("risk_detection", 12), ("discrepancy_detection", 2)):
                            self.assertEqual(
                                [measured[key][k] for k in ("tp", "fp", "fn")], [tp, 0, 0]
                            )
                        if mode == "llm":
                            for key in ("extraction", "critical_errors", "claim_verifiability"):
                                self.assertEqual(measured[key], summary[key])
                        if tag != "4b" or mode == "hybrid":
                            self.assertEqual(measured["extraction"]["text_pdf_correct"], 83)
                            self.assertEqual(measured["critical_errors"]["count"], 0)
                            self.assertEqual(
                                measured["claim_verifiability"]["verified_claims"], 211
                            )
                        else:
                            self.assertEqual(measured["extraction"]["text_pdf_correct"], 74)
                            self.assertEqual(measured["critical_errors"]["count"], 8)
                            self.assertEqual(
                                measured["claim_verifiability"]["verified_claims"], 202
                            )
        self.assertEqual(snapshot(), before)

    def test_cp3_cli_rejects_mixed_modes_and_unknown_models(self) -> None:
        from contextlib import redirect_stderr

        from scripts.run_validation import main

        for flags in (
            ["--fresh"],
            ["--cache-only"],
            ["--model", "unknown"],
            ["--provider", "openai"],
        ):
            with (
                self.subTest(flags=flags),
                patch("sys.argv", ["run_validation.py", "--cp3", *flags]),
            ):
                with self.assertRaises(SystemExit) as exc, redirect_stderr(StringIO()):
                    main()
                self.assertEqual(exc.exception.code, 2)
