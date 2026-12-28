"""Проверки на изменённых копиях документов, без сети и записи в набор."""

import shutil
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from creditlens.dossier import InputError, recheck_example, run_custom
from creditlens.llm_extract import ModelError
from creditlens.pipeline import run_dossier_pipeline
from creditlens.preprocess import parse_bfo_document_deterministic
from creditlens.web_act import _SAMPLE

ROOT = Path(__file__).resolve().parents[1] / "data/dossiers"
ROW = "Выручка   2110   50 000   41 000"


class DefenseWorkflow(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name) / "dossier"
        shutil.copytree(ROOT / "d09_synth_discrepancy", self.directory)
        self.doc = self.directory / "borrower_report.txt"

    def change(self, before, after):
        text = self.doc.read_text(encoding="utf-8")
        self.assertIn(before, text)
        self.doc.write_text(text.replace(before, after), encoding="utf-8")

    def scenario(self, mode="deterministic"):
        return run_dossier_pipeline(
            self.directory, mode=mode, allow_cache_only=True, max_review_rounds=1
        )

    @patch("creditlens.pipeline.extract_financial_facts_llm")
    def test_no_unit_no_guess_or_model(self, extract):
        self.change("Единица измерения: тыс. руб.", "")
        for mode in ("deterministic", "hybrid", "llm"):
            result = self.scenario(mode)
            self.assertEqual(result["counts"]["compared"], 0)
            self.assertFalse(result["document_facts"])
            self.assertEqual(result["review_status"], "unresolved")
            self.assertIn("FINANCIAL_UNIT_UNVERIFIED", {x["code"] for x in result["escalations"]})
        extract.assert_not_called()

    @patch(
        "creditlens.pipeline.extract_financial_facts_llm",
        side_effect=ModelError("timeout", "timeout"),
    )
    def test_conflict_blocks_only_ambiguous_value_even_after_fallback(self, extract):
        self.change(ROW, ROW.replace("50 000", "48 000") + "\n" + ROW)
        self.change("4 100", "2 500")
        for mode in ("deterministic", "hybrid"):
            result = self.scenario(mode)
            self.assertEqual(result["counts"]["matched"], 7)
            self.assertEqual(result["counts"]["unavailable"], 1)
            (item,) = [r for r in result["reconciliation"] if r["status"] == "not_comparable"]
            self.assertEqual(
                (item["line_code"], item["period"], item["reason"]),
                ("2110", 2025, "financial_value_conflict"),
            )
            self.assertEqual(result["review_status"], "unresolved")
        extract.assert_called()

    def test_auditor_inn_cannot_authorize_comparison(self):
        self.change("ИНН 7700000009", "")
        self.change("7799887766", "7700000009")
        result = self.scenario()
        self.assertEqual(result["counts"]["extracted"], 8)
        self.assertEqual(result["counts"]["compared"], 0)
        self.assertEqual({i["reason"] for i in result["reconciliation"]}, {"unverified_inn"})

    def test_legacy_amount_is_not_also_a_claim(self):
        directory = ROOT / "d10_synth_units_and_court_defendant"
        for folder, model in (
            ("llm_cache", "qwen3:30b-a3b"),
            ("checkpoint3/llm_cache", "qwen3.8:27b"),
        ):
            result = run_dossier_pipeline(
                directory,
                mode="llm",
                allow_cache_only=True,
                cache_dir=ROOT.parent / "validation" / folder,
                llm_model=model,
            )
            (fact,) = result["court_facts"]
            self.assertEqual(fact["extraction_mode"], "legacy")
            self.assertIsNone(fact["claim_amount_rub"])
            self.assertFalse(fact["review_required"])
            self.assertIn("6 450 000", fact["evidence"]["awarded_against_target_rub"]["quote"])
            self.assertIn("Архивный ответ", result["credit_memo_markdown"])

    @patch("creditlens.pipeline.fetch_company_online")
    @patch("creditlens.llm_extract.cached_llm_call")
    def test_editable_report_uses_a_copy_and_never_calls_providers(self, model, fetch):
        source = ROOT / "d09_synth_discrepancy/borrower_report.txt"
        original = source.read_text(encoding="utf-8")
        for variant, expected in (
            (original, 6),
            (original.replace("50 000", "48 000"), 7),
            ("ИНН 7714426397\n" + original, 0),
        ):
            result = recheck_example(variant)
            self.assertEqual(result["counts"]["matched"], expected)
            self.assertEqual(result["mode"], "deterministic")
            self.assertIn("Изменённая копия", result["credit_memo_markdown"])
        self.assertEqual(original, source.read_text(encoding="utf-8"))
        with self.assertRaises(InputError):
            recheck_example(" ")
        model.assert_not_called()
        fetch.assert_not_called()

    def test_persistent_wrong_year_is_not_used_for_risk_or_agreement(self):
        self.change(ROW, ROW.replace("41 000", "48 000"))

        def wrong_year(digest, inn, periods, **kwargs):
            facts = parse_bfo_document_deterministic(digest, inn, target_periods=periods)
            # Значение соседнего года случайно совпадает с текущим в реестре.
            return [
                replace(f, value=48000, value_rub=48000000)
                if (f.line_code, f.period) == ("2110", 2025)
                else f
                for f in facts
            ], {}

        with patch(
            "creditlens.pipeline.extract_financial_facts_llm", side_effect=wrong_year
        ) as model:
            result = self.scenario("llm")
        self.assertTrue(any(c.kwargs["trigger"] == "review_rerun" for c in model.call_args_list))
        self.assertEqual(result["review_status"], "unresolved")
        (row,) = [
            r for r in result["reconciliation"] if r["line_code"] == "2110" and r["period"] == 2025
        ]
        self.assertEqual(row["reason"], "ungrounded_value")
        self.assertIsNone(row["document_value_rub"])
        self.assertEqual(result["counts"]["compared"], 7)
        self.assertIn("UNGROUNDED_VALUE:wrong_column", {e["code"] for e in result["escalations"]})

    @patch("creditlens.pipeline.fetch_company_online")
    @patch("creditlens.llm_extract.cached_llm_call")
    def test_standalone_no_network_even_with_masked_company(self, llm, fetch):
        fields = dict(_SAMPLE, court_text=_SAMPLE["court_text"].replace(_SAMPLE["inn"], "***"))
        result = run_custom(fields, "", b"", court_only=True)
        self.assertTrue(result["court_facts"][0]["review_required"])
        self.assertNotIn("COURT_DEFENDANT_LIABILITY", {r["code"] for r in result["risks"]})
        self.assertIn("COURT_IDENTITY_UNVERIFIED", {r["code"] for r in result["risks"]})
        self.assertIn("Сумма взыскания с заёмщика не подтверждена", result["credit_memo_markdown"])
        self.assertNotIn("3 000 000", result["credit_memo_markdown"])
        for bad in (
            {"company": ""},
            {"court_text": "abc"},
            {"court_text": "суд" * 50000},
            {"year": "2025"},
        ):
            with self.assertRaises(InputError):
                run_custom({**fields, **bad}, "", b"", court_only=True)
        llm.assert_not_called()
        fetch.assert_not_called()

    @patch("creditlens.pipeline.fetch_company_online")
    def test_model_in_standalone_form_must_prove_its_citations(self, fetch):
        fields = dict(_SAMPLE, mode="llm")
        lines = fields["court_text"].splitlines()
        refs = {
            "identity_status": 1,
            "company_role": 1,
            "claim_amount_rub": 2,
            "outcome": 4,
            "awarded_against_target_rub": 4,
        }
        reply = dict(
            company_role="defendant",
            identity_status="verified",
            claim_amount_rub=10000000,
            awarded_against_target_rub=3000000,
            outcome="иск удовлетворён частично",
            evidence={k: dict(paragraph=n, quote=lines[n - 1]) for k, n in refs.items()},
        )
        with patch(
            "creditlens.llm_extract.cached_llm_call", return_value=(reply, None, None)
        ) as model:
            good = run_custom(fields, "", b"", court_only=True)
            self.assertFalse(good["court_facts"][0]["review_required"])
            for wrong in ("в иске отказано", "иск удовлетворён полностью"):
                with self.subTest(outcome=wrong):
                    reply["outcome"] = wrong
                    result = run_custom(fields, "", b"", court_only=True)
                    self.assertTrue(result["court_facts"][0]["review_required"])
                    self.assertNotIn(
                        "COURT_DEFENDANT_LIABILITY", {r["code"] for r in result["risks"]}
                    )
            reply["outcome"] = "иск удовлетворён частично"
            reply["evidence"]["awarded_against_target_rub"]["quote"] = "Нет такой цитаты"
            bad = run_custom(fields, "", b"", court_only=True)
            self.assertTrue(bad["court_facts"][0]["review_required"])
            self.assertEqual(model.call_count, 7)
        fetch.assert_not_called()

    @patch("creditlens.pipeline.fetch_company_online", return_value=[])
    def test_combined_upload_is_temporary(self, fetch):
        text = self.doc.read_text(encoding="utf-8").replace("7700000009", _SAMPLE["inn"])
        result = run_custom(dict(_SAMPLE, year="2025", mode="deterministic", text=text), "", b"")
        self.assertEqual(result["counts"]["extracted"], 8)
        self.assertIn("COURT_DEFENDANT_LIABILITY", {r["code"] for r in result["risks"]})
        self.assertEqual(result["uploaded_acts"][_SAMPLE["case_number"]], _SAMPLE["court_text"])
        self.assertFalse(fetch.call_args.args[1].exists())
