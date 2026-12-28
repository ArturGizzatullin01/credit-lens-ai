"""Три вымышленных дела из roadmap. Ответы модели заданы вручную для проверки контролёра."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from creditlens.pipeline import run_dossier_pipeline

ACTS = json.loads(
    (Path(__file__).parent / "fixtures/court_synthetic.json").read_text(encoding="utf-8")
)
META = {"target_inn": "7800000010", "company_name": "ООО «Пример-А»", "is_synthetic": True}
# Требования по делу, взыскание с Пример-А, абзац решения, исход для Пример-А.
EXPECTED = {
    "SYNTH-01": (10_000_000, 3_000_000, 4, "иск удовлетворён частично"),
    "SYNTH-02": (7_000_000, 0, 5, "в иске к заёмщику отказано"),
    "SYNTH-03": (8_000_000, 2_000_000, 5, "взыскано с ответчика"),
}
AWARD = "awarded_against_target_rub"


def model_reply(act):
    claim, award, paragraph, outcome = EXPECTED[act["case_number"]]
    lines = [line for line in act["text"].splitlines() if line.strip()]
    refs = {
        "company_role": 1,
        "identity_status": 1,
        "claim_amount_rub": 2,
        AWARD: paragraph,
        "outcome": paragraph,
    }
    return {
        "company_role": "defendant",
        "identity_status": "verified",
        "claim_amount_rub": claim,
        AWARD: award,
        "outcome": outcome,
        "evidence": {key: {"paragraph": n, "quote": lines[n - 1]} for key, n in refs.items()},
    }


class CourtScenariosTest(unittest.TestCase):
    def run_case(self, act, *replies):
        with TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "dossier_meta.json").write_text(json.dumps(META), encoding="utf-8")
            (path / "court_cases.json").write_text(json.dumps([act]), encoding="utf-8")
            with patch(
                "creditlens.llm_extract.cached_llm_call",
                side_effect=[(r, None, None) for r in replies],
            ) as call:
                result = run_dossier_pipeline(path, mode="llm", max_review_rounds=3)
            self.assertEqual(call.call_count, len(replies))
            if len(replies) == 2:
                (issue,) = [
                    item
                    for item in result["review_trace"][0]["issues"]
                    if item["case_number"] == act["case_number"]
                ]
                self.assertEqual(issue["action"], "rerun")
                self.assertTrue(issue["feedback"])
                self.assertIn(issue["feedback"], call.call_args.args[3])
            return result

    def test_supported_awards(self):
        for act in ACTS:
            with self.subTest(case=act["case_number"]):
                reply = model_reply(act)
                result = self.run_case(act, reply)
                (fact,) = result["court_facts"]
                self.assertFalse(fact["review_required"])
                self.assertEqual(fact[AWARD], reply[AWARD])
                self.assertEqual(fact["claim_amount_rub"], reply["claim_amount_rub"])
                self.assertEqual(fact["evidence"][AWARD], reply["evidence"][AWARD])
                liability = any(r["code"] == "COURT_DEFENDANT_LIABILITY" for r in result["risks"])
                self.assertEqual(liability, reply[AWARD] > 0)

    def test_repeated_error_goes_to_analyst_after_one_retry(self):
        for act, wrong_amount in zip(ACTS, [0, 7_000_000, 6_000_000], strict=True):
            with self.subTest(case=act["case_number"]):
                reply = model_reply(act)
                reply[AWARD] = wrong_amount
                if wrong_amount:
                    # Верная сумма из подлинной цитаты, но взыскана с другого ответчика.
                    reply["evidence"][AWARD] = {
                        "paragraph": 4,
                        "quote": act["text"].splitlines()[3],
                    }
                result = self.run_case(act, reply, reply)
                self.assertTrue(result["court_facts"][0]["review_required"])
                self.assertTrue(
                    any(act["case_number"] in e["detail"] for e in result["escalations"])
                )
                self.assertNotIn("COURT_DEFENDANT_LIABILITY", [r["code"] for r in result["risks"]])

    def test_corrected_citation_clears_review(self):
        act = ACTS[2]
        wrong = model_reply(act)
        wrong["evidence"][AWARD]["paragraph"] = 4
        result = self.run_case(act, wrong, model_reply(act))
        self.assertFalse(result["court_facts"][0]["review_required"])
        self.assertEqual(result["court_facts"][0]["evidence"][AWARD]["paragraph"], 5)
        self.assertFalse(any(act["case_number"] in e["detail"] for e in result["escalations"]))

    def test_masked_inn_keeps_amount_for_analyst_only(self):
        # Вымышленный акт по мотивам сообщения Михаила.
        text = ACTS[0]["text"].replace(META["target_inn"], "***").replace("3 000 000", "270 572,68")
        act = dict(ACTS[0], text=text)
        wrong = model_reply(act)
        wrong[AWARD] = 270572.68
        corrected = dict(wrong, identity_status="unverified")
        result = self.run_case(act, wrong, corrected)
        (fact,) = result["court_facts"]
        self.assertTrue(fact["review_required"])
        self.assertEqual(fact[AWARD], 270572.68)
        self.assertEqual(fact["identity_status"], "unverified")
        self.assertEqual(result["review_status"], "unresolved")
        self.assertIn("COURT_NEEDS_REVIEW", [e["code"] for e in result["escalations"]])
        self.assertNotIn("COURT_DEFENDANT_LIABILITY", [r["code"] for r in result["risks"]])
        self.assertNotIn("взыскано с заёмщика:", result["credit_memo_markdown"])

    def test_unknowns_require_review(self):
        for key, value in ((AWARD, None), ("company_role", "unknown"), ("outcome", "unknown")):
            with self.subTest(field=key):
                reply = model_reply(ACTS[1])
                reply[key] = value
                del reply["evidence"][key]
                result = self.run_case(ACTS[1], reply)
                self.assertTrue(result["court_facts"][0]["review_required"])
                self.assertNotIn("0.00 ₽", result["credit_memo_markdown"])

    def test_offline_miss_does_not_confirm_parser_guess(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "dossier_meta.json").write_text(json.dumps(META), encoding="utf-8")
            (path / "court_cases.json").write_text(json.dumps(ACTS), encoding="utf-8")
            for mode in ("llm", "hybrid"):
                result = run_dossier_pipeline(
                    path, mode=mode, cache_dir=path, allow_cache_only=True
                )
                self.assertEqual(len(result["court_facts"]), 3)
                for fact in result["court_facts"]:
                    self.assertTrue(fact["review_required"])
                    self.assertIsNone(fact[AWARD])
                self.assertEqual(result["telemetry"]["llm_calls_live"], 0)
                self.assertNotIn("COURT_DEFENDANT_LIABILITY", [r["code"] for r in result["risks"]])

    def test_duplicate_case_rejected_before_court_call(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "dossier_meta.json").write_text(json.dumps(META), encoding="utf-8")
            (path / "court_cases.json").write_text(json.dumps([ACTS[0]] * 2), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "один акт"):
                run_dossier_pipeline(path, mode="llm", allow_cache_only=True)
