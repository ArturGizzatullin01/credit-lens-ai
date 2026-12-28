"""Живые ответы воспроизводятся без ключа, сети и подстановки эталонных значений."""

import csv
import json
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from creditlens.contracts import CourtFact
from creditlens.court_accrual import accrual_paragraphs, base_overlap
from creditlens.court_control import AWARD, COSTS, inspect_prediction, retry_feedback
from creditlens.court_model import MODEL, digest, payload, request
from creditlens.court_report import export, export_review, report
from creditlens.court_run import RUN, frozen, inputs, save
from creditlens.courts30 import check_prediction, load
from creditlens.pipeline import run_dossier_pipeline
from creditlens.web_courts import render_courts


class CourtRunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch("creditlens.court_model._post_json", side_effect=AssertionError("network")):
            cls.acts, cls.cases, cls.result = report()
        cls.rows = cls.result["cases"]

    def test_isolated_inputs_missing_cache_and_protocol_drift(self):
        items = inputs()
        act, t = items[0]
        body = payload(act, t["target"])
        self.assertNotIn("expected", str(body))
        self.assertNotIn("evidence_paragraphs", str(body))
        self.assertNotIn("target_inn", str(body))
        self.assertNotIn("[76] [76]", str(body))
        self.assertEqual(body["model"], MODEL)
        self.assertEqual(body["provider"]["data_collection"], "deny")
        with TemporaryDirectory() as tmp, patch("creditlens.court_model._post_json") as call:
            folder = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                request(body, folder)
            save(folder / (digest(body) + ".json"), dict(request_hash="stale", model=MODEL))
            with self.assertRaises(ValueError):
                request(body, folder)
            call.assert_not_called()
        items[0] = (act, dict(t, target="Другая компания"))
        with self.assertRaisesRegex(ValueError, "Эксперимент изменён"):
            frozen(RUN, items)

    def test_diagnostic_rules_are_separate_from_frozen_comparison(self):
        diag = self.result["diagnostic"]["held_out"]
        self.assertEqual((diag["cases"], diag["defendants"], diag["unverified"]), (20, 20, 19))
        self.assertEqual(len(diag["rules_correct"]), 14)
        self.assertEqual(len(self.result["diagnostic"]["development"]["rules_correct"]), 6)
        self.assertEqual(
            self.result["summary"]["parser"]["held_out"]["metrics"]["outcome_and_amount"][
                "correct"
            ],
            3,
        )
        for row in self.rows[10:]:
            expected = row["expected"]
            both = all(row["rules_after_review"][k] == expected[k] for k in ("outcome", AWARD))
            self.assertEqual(row["id"] in diag["rules_correct"], both)

    def test_no_acceptances_have_no_conditional_error_rate(self):
        summary = self.result["summary"]
        original = summary["qwen"]["held_out"]
        revised = summary["revision"]["held_out"]
        self.assertEqual(original["coverage_pct"], 5)
        self.assertEqual(original["error_pct_among_accepted"], 100)
        self.assertEqual(revised["accepted"], 0)
        self.assertIsNone(revised["error_pct_among_accepted"])

    def test_original_metrics_and_selection(self):
        summary = self.result["summary"]
        self.assertEqual(
            [r["id"] for r in self.rows if len(r["attempts"]) == 2], [12, 18, 24, 25, 26]
        )
        self.assertEqual([r["id"] for r in self.rows if r["chosen"]], [18, 24, 26])
        self.assertEqual(self.result["usage"]["protocol"]["requests"], 35)
        self.assertEqual(self.result["usage"]["after_review"]["requests"], 1)
        for stage in ("first", "qwen"):
            self.assertEqual(summary[stage]["development"]["metrics"]["all_four"]["correct"], 10)
            held = summary[stage]["held_out"]
            self.assertEqual(held["metrics"]["outcome"]["correct"], 20)
            self.assertEqual(held["metrics"][COSTS]["correct"], 20)
            self.assertEqual(held["metrics"]["outcome_and_amount"]["correct"], 19)
            self.assertEqual(held["metrics"]["quote"]["correct"], 20)
            self.assertEqual(held["manual"], 19)
            self.assertEqual(held["audit"]["unsafe_acceptance"], [29])
            self.assertEqual(held["audit"]["routed"], held["audit"]["needs_review"])
        self.assertEqual(summary["first"]["held_out"]["issues"], 5)
        self.assertEqual(summary["qwen"]["held_out"]["issues"], 2)
        self.assertEqual(summary["parser"]["held_out"]["audit"]["wrong_nonzero"], [27])
        self.assertEqual(len(summary["parser"]["held_out"]["audit"]["missed_award"]), 15)

    def test_frozen_citations_money_and_inn(self):
        r = self.rows[0]
        act = self.acts[r["case_number"]]
        raw = r["qwen"]["raw"]
        for invalid in (
            dict(quote="нет такой цитаты"),
            dict(paragraph=77),
            dict(components_rub=[270000]),
            {AWARD: None},
            {COSTS: None},
            dict(identity_status="verified", published_inn="1234567890"),
        ):
            with self.subTest(invalid=invalid):
                self.assertTrue(
                    inspect_prediction(dict(raw, **invalid), act, r["target"])["issues"]
                )
        conflict = self.rows[9]
        self.assertTrue(conflict["qwen"]["check"]["source_conflict"])
        self.assertFalse(retry_feedback(conflict["qwen"]["check"]))
        self.assertNotIn("retry", conflict)
        self.assertEqual(conflict["revision"]["observed"][AWARD], Decimal("5742106.62"))

    def test_repair_does_not_change_frozen_answers(self):
        self.assertEqual([r["id"] for r in self.rows if r["changes"]], [12, 25, 29])
        self.assertEqual(self.rows[11]["revision"]["raw"]["party_paragraph"], 23)
        self.assertEqual(self.rows[24]["revision"]["raw"]["outcome_paragraph"], 68)
        self.assertEqual(self.rows[24]["qwen"]["raw"]["outcome_paragraph"], 64)
        self.assertFalse(self.rows[23]["revision"]["matches"]["party_paragraph"])
        arc = self.rows[28]
        self.assertEqual(arc["qwen"]["raw"], arc["retry"]["raw"])
        self.assertEqual(arc["bases"], [1526318.97])
        self.assertEqual(arc["qwen"]["observed"][AWARD], Decimal("3300966.51"))
        self.assertEqual(arc["method"], "rule")
        self.assertEqual(arc["revision"]["observed"][AWARD], Decimal("1774647.54"))
        revised = self.result["summary"]["revision"]["held_out"]
        self.assertEqual(revised["metrics"]["outcome_and_amount"]["correct"], 20)
        self.assertEqual(revised["manual"], 20)
        self.assertEqual(revised["audit"]["unsafe_acceptance"], [])
        self.assertEqual(revised["audit"]["extra_review"], [29])
        self.assertTrue(
            check_prediction(
                arc["qwen"]["raw"],
                self.acts[arc["case_number"]],
                arc["target"],
                self.cases[28]["target_inn"],
            )
        )

    def test_base_is_not_a_second_debt_or_following_expense(self):
        text = (
            "Взыскать 1 200 руб. 75 коп. долга, пеню за каждый день на сумму долга 1 200 руб. 75 "
            "коп. до момента оплаты."
        )
        self.assertFalse(base_overlap(text, [1200.75]))
        self.assertEqual(base_overlap(text, [1200.75, 1200.75]), {Decimal("1200.75"): 1})
        self.assertFalse(
            base_overlap(
                "Взыскать 1200 руб. и неустойку на сумму долга по день оплаты, а также 25 руб. "
                "пошлины.",
                [25],
            )
        )
        matches = {r["id"]: accrual_paragraphs(self.acts[r["case_number"]]) for r in self.rows}
        self.assertEqual({i: p for i, p in matches.items() if p}, {29: [58]})

    def test_dossier_does_not_accept_a_base_as_confirmed_liability(self):
        label = self.cases[28]
        act = self.acts[label["case_number"]]
        fact = CourtFact(
            act["case_number"],
            label["target_inn"],
            label["target"],
            "defendant",
            None,
            3300966.51,
            "granted",
            act["instance"],
            "verified",
            act["source_id"],
            act["source_url"],
            "",
        )
        with (
            TemporaryDirectory() as tmp,
            patch("creditlens.pipeline._extract_court_fact", return_value=fact),
        ):
            folder = Path(tmp)
            save(folder / "court_cases.json", [act])
            save(
                folder / "dossier_meta.json",
                dict(
                    target_inn=label["target_inn"], company_name=label["target"], target_year=2023
                ),
            )
            result = run_dossier_pipeline(folder, mode="deterministic")
        self.assertTrue(result["court_facts"][0]["review_required"])
        self.assertEqual(result["review_status"], "unresolved")
        self.assertIn("COURT_ACCRUAL_BASE", [e["code"] for e in result["escalations"]])
        self.assertNotIn("COURT_DEFENDANT_LIABILITY", [e["code"] for e in result["risks"]])

    def test_report_and_ui_keep_provenance(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            export(self.result, folder)
            export_review(self.result, self.acts, folder / "review-template.csv")
            with (folder / "review-template.csv").open(encoding="utf-8-sig") as file:
                checks = list(csv.reader(file, delimiter=";"))
            self.assertEqual(len(checks), 121)
            self.assertTrue(all(r[-2:] == ["", ""] for r in checks[1:]))
            self.assertEqual(checks[29 * 4][4], "3300966,51")
            self.assertEqual(load(folder / "final.json")[28][AWARD], Decimal("3300966.51"))
            self.assertEqual(load(folder / "reviewed.json")[28][AWARD], Decimal("1774647.54"))
            self.assertTrue(load(folder / "reviewed.json")[28]["review_required"])
            self.assertEqual(len(load(folder / "trace.json")), 30)
            self.assertEqual(
                json.loads((folder / "report.json").read_text(encoding="utf-8"))["usage"],
                self.result["usage"],
            )
            with (folder / "results.csv").open(encoding="utf-8-sig") as file:
                rows = list(csv.reader(file, delimiter=";"))
            self.assertEqual(len(rows), 31)
            self.assertTrue(all(len(r) == len(rows[0]) for r in rows))
        arc = render_courts(29, "", "")
        for text in (
            "3 300 966,51 ₽",
            "1 774 647,54 ₽",
            "1 526 318,97 ₽",
            "19 из 20",
            'id="quote"',
        ):
            self.assertIn(text, arc)
