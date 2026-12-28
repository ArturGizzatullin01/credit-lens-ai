"""Проверка воспроизведения текущей цепочки без доступа к провайдеру."""

import unittest
from unittest.mock import patch

from creditlens.court_run import inputs
from creditlens.evaluate_app import AWARD, METHODS, PILOT, predict
from creditlens.financial_checks import CASES, check


class ApplicationChecks(unittest.TestCase):
    def test_financial_variants(self):
        results = list(check())
        self.assertEqual(len(results), len(CASES))
        for title, expected, actual in results:
            with self.subTest(title=title):
                self.assertEqual(actual, expected)

    @patch("creditlens.llm_extract.call_llm_json", side_effect=AssertionError("network"))
    def test_replay_application(self, model):
        for act, target in inputs():
            if target["id"] not in PILOT:
                continue
            with self.subTest(case=target["id"]):
                for method in METHODS:
                    fact, calls, tokens, truncated = predict(act, target, method, False)
                    self.assertIn(AWARD, fact)
                    self.assertFalse(truncated)
                    if method == "deterministic":
                        self.assertEqual(calls, 0)
                    else:
                        self.assertGreater(tokens, 0)
                        self.assertIn(calls, (1, 2) if method == "llm" else (1,))
                    if method in ("llm", "first"):
                        self.assertEqual(fact["extraction_mode"], "llm")
                        self.assertTrue(fact["review_required"])
        model.assert_not_called()
