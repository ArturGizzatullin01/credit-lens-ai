import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from creditlens.pipeline import run_dossier_pipeline
from creditlens.preprocess import extract_company_inn_from_pages

FOREIGN = Path(__file__).resolve().parents[1] / "data/dossiers/d11_synth_foreign_inn"


class ForeignHeaderTest(unittest.TestCase):
    def test_empty_model_cannot_hide_foreign_header(self) -> None:
        with patch("creditlens.llm_extract.call_llm_json", return_value=({}, "{}", {})) as mock:
            result = run_dossier_pipeline(FOREIGN, mode="llm")
        self.assertIn("даже при несовпадении", mock.call_args.args[1])
        self.assertEqual(result["document_facts"], [])
        risk = next(r for r in result["risks"] if r["code"] == "FOREIGN_INN_DOCUMENT")
        self.assertTrue(risk["is_critical"])
        self.assertTrue(risk["evidence_refs"][0].endswith("#page=1"))

    def test_wrong_borrower_assignment_blocked(self) -> None:
        payload = {
            "company_inn": "6600000011",
            "facts": [{"line_code": "2110", "period": 2025, "value": 990000, "page": 2}],
        }
        with patch("creditlens.llm_extract.call_llm_json", return_value=(payload, "{}", {})):
            result = run_dossier_pipeline(FOREIGN, mode="llm")
        self.assertEqual(result["document_facts"][0]["identity_status"], "mismatch")
        self.assertEqual(result["document_facts"][0]["inn"], "5499999911")
        self.assertFalse(any(row["status"] == "match" for row in result["reconciliation"]))

    def test_invalid_json_costed_retried_and_not_cached(self) -> None:
        for content in ("", "{", "null", '{"facts": 42}'):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as folder:
                reply = {"message": {"content": content}, "prompt_eval_count": 8, "eval_count": 1}
                with patch("creditlens.llm_extract._post_json", return_value=reply):
                    result = run_dossier_pipeline(FOREIGN, mode="llm", cache_dir=Path(folder))
                self.assertEqual(list(Path(folder).iterdir()), [])
                self.assertEqual(result["telemetry"]["llm_calls_live"], 2)
                self.assertEqual(result["telemetry"]["total_tokens"], 18)
                self.assertIn(
                    "INVALID_FINANCIAL_RESPONSE", [e["code"] for e in result["escalations"]]
                )
                self.assertIn("FOREIGN_INN_DOCUMENT", [r["code"] for r in result["risks"]])

    def test_recovery_on_outer_rerun_clears_stale_error(self) -> None:
        directory = next(FOREIGN.parent.glob("d09_*"))
        gt = json.loads((FOREIGN.parents[1] / "validation/ground_truth.json").read_bytes())
        case = next(row for row in gt if row["dossier_id"] == directory.name)
        facts = [
            {
                "line_code": item["line_code"],
                "period": item["period"],
                "value": item["expected_value_rub"] // 1000,
                "page": item["expected_page"],
            }
            for item in case["expected_document_facts"]
        ]
        good = json.dumps({"company_inn": case["target_inn"], "unit": "тыс. руб.", "facts": facts})
        for failures in (2, 3):
            replies = [{"message": {"content": "{"}}] * failures + [{"message": {"content": good}}]
            with patch("creditlens.llm_extract._post_json", side_effect=replies):
                result = run_dossier_pipeline(directory, mode="llm")
            self.assertEqual(len(result["document_facts"]), 8)
            self.assertEqual(result["review_status"], "fixed_by_rerun")
            self.assertNotIn(
                "INVALID_FINANCIAL_RESPONSE", [e["code"] for e in result["escalations"]]
            )
            self.assertIn("invalid_financial_response", result["verification_trace"][0]["issues"])

    def test_auditor_alone_is_not_the_borrower(self) -> None:
        inn, _ = extract_company_inn_from_pages(["Аудиторская организация ИНН 1234567890"])
        self.assertIsNone(inn)
