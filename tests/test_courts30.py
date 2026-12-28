"""Приёмка двух командных архивов без доступа к модели, ФНС и СудАкт."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from creditlens.contracts import court_paragraphs
from creditlens.court_evidence import court_arithmetic
from creditlens.courts30 import DATA, compare, export, load, load_dataset
from creditlens.llm_extract import extract_court_act_llm
from creditlens.pipeline import run_dossier_pipeline
from creditlens.web_courts import render_courts


class CourtDatasetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.acts, cls.cases = load_dataset()
        cls.demo = load(DATA / "qwen_demo.json")
        cls.report = compare(cls.acts, cls.cases, cls.demo)

    def test_parser_reproduces_both_splits(self):
        for split, expected in (
            ("development", [7, 4, 6, 10, 4, 2]),
            ("held_out", [12, 3, 4, 20, 3, 1]),
        ):
            result = self.report["summary"]["parser"][split]
            self.assertEqual([x["correct"] for x in result["metrics"].values()], expected)
            self.assertEqual(result["cases"], 10 if split == "development" else 20)
        held = self.report["cases"][10:]
        positive = [r for r in held if r["expected"]["awarded_against_target_rub"] > 0]
        self.assertEqual(len(positive), 17)
        self.assertEqual(
            sum(r["parser"]["observed"]["awarded_against_target_rub"] == 0 for r in positive), 15
        )

    def test_one_saved_answer_not_thirty(self):
        summary = self.report["summary"]["qwen"]
        self.assertEqual(summary["held_out"]["predictions"], 0)
        self.assertEqual(summary["all"]["predictions"], 1)
        self.assertEqual(summary["all"]["metrics"]["outcome"]["available"], 0)
        first = self.report["cases"][0]
        self.assertTrue(first["qwen"]["matches"]["awarded_against_target_rub"])
        self.assertFalse(first["qwen"]["matches"]["identity_status"])
        self.assertIsNone(first["qwen"]["matches"]["outcome_and_amount"])
        self.assertEqual(first["qwen"]["citation_status"], "verbatim_in_disposition")
        self.assertTrue(first["control"]["review_required"])
        self.assertTrue(any("нет ИНН" in item for item in first["control"]["prediction_errors"]))
        self.assertFalse(
            any(
                "awarded_against_target_rub" in item
                for item in first["control"]["prediction_errors"]
            )
        )

    def test_duplicate_and_unknown_predictions_rejected(self):
        with self.assertRaises(ValueError):
            compare(self.acts, self.cases, self.demo * 2)
        with self.assertRaises(ValueError):
            compare(self.acts, self.cases, [{"case_number": "other"}])

    def test_paragraphs_are_numbered_once(self):
        act = self.acts[self.cases[0]["case_number"]]
        with patch("creditlens.llm_extract.cached_llm_call", return_value=({}, "", None)) as call:
            fact = extract_court_act_llm(act, "", self.cases[0]["target"])
        self.assertEqual(fact.decision_date, act["date"])
        prompt = call.call_args.args[3]
        self.assertIn("[76] Взыскать", prompt)
        self.assertNotIn("[76] [76]", prompt)
        with self.assertRaises(ValueError):
            court_paragraphs({"text": "[1] Суд\n[3] РЕШИЛ:"})

    def test_arithmetic_without_gold_or_case_number(self):
        text = self.acts[self.cases[9]["case_number"]]["text"]
        (check,) = court_arithmetic({"text": text})
        self.assertEqual(check["paragraph"], 41)
        self.assertEqual(check["difference_rub"], 327000)
        self.assertEqual(check["components_total_rub"], 6069106.62)
        corrected = text.replace(
            "5 742 106 (пять миллионов семьсот сорок две тысячи сто шесть)", "6 069 106"
        )
        self.assertEqual(court_arithmetic({"text": corrected})[0]["difference_rub"], 0)
        checks = [check for row in self.report["cases"] for check in row["control"]["arithmetic"]]
        self.assertEqual(sum(c["difference_rub"] != 0 for c in checks), 1)
        self.assertEqual(len(checks), 5)

    def test_conflict_goes_directly_to_analyst(self):
        label = self.cases[9]
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "court_cases.json").write_text(json.dumps([self.acts[label["case_number"]]]))
            (folder / "dossier_meta.json").write_text(
                json.dumps(
                    {
                        "target_inn": label["target_inn"],
                        "company_name": label["target"],
                        "target_year": 2023,
                    }
                )
            )
            with patch(
                "creditlens.llm_extract.cached_llm_call", return_value=({}, "", None)
            ) as call:
                result = run_dossier_pipeline(folder, mode="llm")
            call.assert_called_once()
            self.assertEqual(result["review_status"], "unresolved")
            self.assertIn("COURT_AMOUNT_CONFLICT", [e["code"] for e in result["escalations"]])
            self.assertNotIn("COURT_DEFENDANT_LIABILITY", [r["code"] for r in result["risks"]])

    def test_csv_and_json_replay(self):
        with TemporaryDirectory() as tmp:
            export(self.report, Path(tmp))
            self.assertEqual(len(load(Path(tmp) / "comparison.json")["cases"]), 30)
            self.assertEqual(len((Path(tmp) / "comparison.csv").read_text().splitlines()), 31)

    def test_demo_cases(self):
        first = render_courts(1, "", "")
        self.assertIn("ИНН &lt;***&gt;", first)
        self.assertIn("<mark>Взыскать", first)
        self.assertIn('href="#p76"', first)
        self.assertIn('id="p76"', first)
        conflict = render_courts(10, "", "")
        self.assertIn("327 000,00 ₽", conflict)
        self.assertIn("<th>Qwen 27B</th>", conflict)
        self.assertIn("52 543,00 ₽", render_courts(16, "", ""))
