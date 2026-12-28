"""Приёмка двух годовых отчётов на сохранённых ответах ФНС и изолированном HTTP."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from creditlens.pipeline import run_dossier_pipeline

DOSSIERS = Path(__file__).resolve().parents[1] / "data" / "dossiers"
D06 = DOSSIERS / "d06_stroyproekt"


class GirboHistoryTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.card = json.loads((D06 / "girbo_card.json").read_bytes())
        self.inn = self.card["inn"]
        self.bfo = json.loads((D06 / "girbo_bfo.json").read_bytes())
        self.previous = next(r for r in self.bfo if r["period"] == "2024")
        self.correction = self.previous["typeCorrections"][0]["correction"]
        self.write_json("dossier_meta", {"target_inn": self.inn, "target_year": 2025})
        self.write_json("girbo_card", self.card)

    def write_json(self, name: str, data: object) -> None:
        (self.directory / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")

    def offline(self) -> dict:
        self.write_json("girbo_bfo", self.bfo)
        return run_dossier_pipeline(self.directory, mode="deterministic")

    def test_real_reports_and_exact_deltas(self) -> None:
        differences = {}
        pairs = 0
        for directory in sorted(DOSSIERS.glob("d0[1-8]_*")):
            result = run_dossier_pipeline(directory, mode="deterministic")
            history = result["girbo_history"]
            first, second = history["reports"]
            year = 2024 if directory.name.startswith("d08") else 2025
            self.assertEqual([first["year"], second["year"]], [year, year - 1])
            self.assertNotEqual(first["correction_id"], second["correction_id"])
            self.assertEqual(len(history["annual_facts"]), 8)
            for report in history["reports"]:
                self.assertEqual(report["state"], "found")
                self.assertIn(report["source_url"], result["credit_memo_markdown"])
            for pair in history["comparisons"]:
                pairs += 1
                self.assertNotEqual(pair["status"], "not_comparable")
                if pair["status"] == "mismatch":
                    differences[directory.name[:3], pair["line_code"]] = pair["delta_rub"]
        self.assertEqual(pairs, 32)
        self.assertEqual(
            differences,
            {
                ("d01", "2400"): 1000,
                ("d03", "1600"): -1000,
                ("d05", "1600"): 1000,
                ("d06", "1600"): -165341000,
            },
        )

    def test_registry_difference_does_not_accuse_borrower(self) -> None:
        result = run_dossier_pipeline(D06, mode="deterministic")
        history = result["girbo_history"]
        self.assertEqual([r["knd"] for r in history["reports"]], ["0710096", "0710099"])
        values = [
            next(f for f in facts if f["period"] == 2024 and f["line_code"] == "1600")
            for facts in [result["registry_facts"], history["annual_facts"]]
        ]
        self.assertEqual([f["value_rub"] for f in values], [131658000, 296999000])
        for key in ("source_id", "source_url", "fact_id"):
            self.assertNotEqual(values[0][key], values[1][key])
        self.assertFalse(any(row["status"] == "mismatch" for row in result["reconciliation"]))
        self.assertIn("GIRBO_COMPARATIVE_DIFFERENCE", [e["code"] for e in result["escalations"]])
        self.assertIn("-165 341 000", result["credit_memo_markdown"])

    def test_missing_year_does_not_use_older_period_or_comparative_column(self) -> None:
        self.bfo.remove(self.previous)
        history = self.offline()["girbo_history"]
        self.assertEqual(history["reports"][1]["error_code"], "missing_period")
        self.assertEqual(len(history["annual_facts"]), 4)
        for row in history["comparisons"]:
            self.assertEqual(row["status"], "not_comparable")
            self.assertIsNone(row["annual_value_rub"])
            self.assertIsNotNone(row["comparative_value_rub"])

    def test_zero_and_absent_are_distinct(self) -> None:
        self.correction["financialResult"].update(current2110=0, current2400=None)
        result = self.offline()
        rows = {r["line_code"]: r for r in result["girbo_history"]["comparisons"]}
        self.assertEqual(rows["2110"]["annual_value_rub"], 0)
        self.assertEqual(rows["2110"]["status"], "mismatch")
        self.assertIsNone(rows["2400"]["delta_rub"])
        self.assertEqual(rows["2400"]["status"], "not_comparable")
        self.assertIn("GIRBO_INCOMPLETE", [e["code"] for e in result["escalations"]])

    def test_invalid_prior_does_not_hide_primary(self) -> None:
        for field, value, code in (
            ("published", False, "unpublished_report"),
            ("publishedCorrectionNumber", 77, "unpublished_correction"),
            ("organizationInfo", {"inn": "0000000000"}, "inn_mismatch"),
            ("period", 2024, "unexpected_shape"),
        ):
            with self.subTest(field=field):
                with patch.dict(self.previous, {field: value}):
                    primary, prior = self.offline()["girbo_history"]["reports"]
                    self.assertEqual(primary["state"], "found")
                    self.assertEqual(prior["state"], "needs_review")
                    self.assertEqual(prior["error_code"], code)
        self.bfo.append(copy.deepcopy(self.previous))
        self.assertEqual(
            self.offline()["girbo_history"]["reports"][1]["error_code"], "ambiguous_period"
        )

    def test_malformed_period_and_metadata_have_clear_diagnostics(self) -> None:
        self.bfo.append({})
        self.assertEqual(len(self.offline()["girbo_history"]["annual_facts"]), 8)
        self.bfo.remove(self.previous)
        self.assertEqual(
            self.offline()["girbo_history"]["reports"][1]["error_code"], "unexpected_shape"
        )
        for field, value in (
            ("target_year", "yyy"),
            ("target_year", 0),
            ("target_periods", ["2025"]),
        ):
            self.write_json("dossier_meta", {"target_inn": self.inn, field: value})
            with self.assertRaisesRegex(ValueError, field):
                self.offline()

    def test_exact_published_version_selected_and_ambiguous_rejected(self) -> None:
        duplicate = copy.deepcopy(self.previous["typeCorrections"][0])
        duplicate["correction"].update(id=7, correctionVersion=2)
        self.previous["typeCorrections"].append(duplicate)
        self.previous["publishedCorrectionNumber"] = 2
        self.assertEqual(self.offline()["girbo_history"]["reports"][1]["correction_id"], 7)
        self.previous["typeCorrections"].append(duplicate)
        self.assertEqual(
            self.offline()["girbo_history"]["reports"][1]["error_code"], "ambiguous_correction"
        )

    def test_malformed_card_does_not_enter_profile(self) -> None:
        for raw in ("{", "[1]"):
            (self.directory / "girbo_card.json").write_text(raw, encoding="utf-8")
            result = self.offline()
            self.assertFalse(result["registry_facts"])
            self.assertEqual(result["girbo_history"]["reports"][0]["error_code"], "invalid_card")

    def online(self, *, reject: str = "") -> dict:
        def http(url: str, *args: object, **kwargs: object) -> bytes:
            if "egrul." in url or (reject and reject in url):
                raise TimeoutError("test")
            if "/advanced-search/" in url:
                return json.dumps({"content": [self.card]}).encode()
            if "/download/bfo/pdf/" in url:
                return (D06 / "girbo_2025.pdf").read_bytes()
            return json.dumps(self.bfo if url.endswith("/bfo/") else self.card).encode()

        with patch("creditlens.ingest.http_request", side_effect=http):
            return run_dossier_pipeline(self.directory, online_inn=self.inn, mode="deterministic")

    def test_online_two_pdfs_and_partial_failure_no_stale_fallback(self) -> None:
        result = self.online()
        self.assertEqual(len(list(self.directory.glob("girbo_*.pdf"))), 2)
        self.assertTrue(result["document_facts"])
        self.assertTrue(all("/56334783#page=" in f["source_url"] for f in result["document_facts"]))
        result = self.online(reject="/51714263")
        self.assertTrue(result["document_facts"])
        self.assertEqual(result["girbo_history"]["reports"][1]["state"], "found")
        self.assertEqual(
            next(s for s in result["source_statuses"] if s["source"].endswith("PDF 2024"))["state"],
            "unavailable",
        )
        result = self.online(reject="/56334783")
        self.assertFalse(result["document_facts"])
        self.assertEqual(len(result["registry_facts"]), 8)
        result = self.online(reject="/advanced-search/")
        self.assertFalse(result["document_facts"])
        self.assertFalse(result["registry_facts"])
        self.assertEqual(result["girbo_history"]["reports"][0]["state"], "unavailable")

    def test_saved_fetch_checksum_prevents_mixed_evidence(self) -> None:
        self.online()
        self.write_json("girbo_bfo", [])
        result = run_dossier_pipeline(self.directory, mode="deterministic")
        self.assertFalse(result["registry_facts"])
        self.assertEqual(result["girbo_history"]["reports"][0]["error_code"], "checksum_mismatch")
