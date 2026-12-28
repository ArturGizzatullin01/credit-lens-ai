"""Приёмка источников в интерфейсе и контроль подмены ссылок реестра."""

import unittest
from pathlib import Path

from creditlens.evidence_checks import registry_counts
from creditlens.pipeline import run_dossier_pipeline
from creditlens.web_evidence import render_history, render_pages

DATA = Path(__file__).resolve().parents[1] / "data" / "dossiers"


class WebHistoryTests(unittest.TestCase):
    def test_difference_and_knd(self) -> None:
        directory = next(DATA.glob("d06_*"))
        result = run_dossier_pipeline(directory, mode="deterministic")
        html = render_history(result["girbo_history"])
        for value in ("0710099", "0710096", "296 999 000", "131 658 000", "-165 341 000"):
            self.assertIn(value, html)
        self.assertEqual(html.count("Различие"), 1)
        self.assertEqual(html.count('href="https://bo.nalog.gov.ru/'), 2)
        self.assertEqual(registry_counts(directory, result["target_inn"], result), (12, 12))
        prior = result["girbo_history"]["annual_facts"][-1]
        for field in ("sha256", "source_url", "locator", "source_id", "value_rub"):
            with self.subTest(field=field):
                original = prior[field]
                prior[field] = "incorrect"
                self.assertEqual(registry_counts(directory, result["target_inn"], result), (12, 11))
                prior[field] = original

    def test_missing_previous_and_escaped_excerpt(self) -> None:
        result = run_dossier_pipeline(next(DATA.glob("d09_*")), mode="deterministic")
        html = render_history(result["girbo_history"])
        self.assertIn("2024 · нет подтверждения", html)
        self.assertEqual(html.count("Нет пары"), 4)
        self.assertNotIn("href=", html)
        page = render_pages([{"page": 4, "text": "<b>source</b>"}])
        self.assertIn('id="page=4"', page)
        self.assertIn("&lt;b&gt;source&lt;/b&gt;", page)
