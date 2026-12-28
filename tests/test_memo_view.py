"""Проверка печатного заключения без запросов к модели или внешним реестрам."""

import unittest
from html.parser import HTMLParser
from pathlib import Path

from creditlens.memo_view import render_memo
from creditlens.pipeline import run_dossier_pipeline


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag == "a":
            self.links.append(dict(attrs))


class MemoTests(unittest.TestCase):
    def test_dossier_with_revised_financials(self):
        path = Path(__file__).resolve().parents[1] / "data/dossiers/d06_stroyproekt"
        result = run_dossier_pipeline(path, mode="deterministic")
        report = render_memo(result)
        self.assertIn(result["target_inn"], report)
        self.assertEqual(report.count("Черновик кредитного заключения"), 1)
        self.assertNotIn("##", report)
        self.assertIn("296 999 000", report)
        self.assertIn("131 658 000", report)
        self.assertIn("-165 341 000", report)
        self.assertIn("Уточнить причину", report)
        self.assertIn("https://bo.nalog.gov.ru/", report)
        self.assertNotIn("<details", report)

    def test_unsafe_data_is_text(self):
        payload = '<img src=x onerror="alert(1)">'
        safe = "https://example.org/case?id=2&v=1#page=3"
        refs = [
            "javascript:alert(1)",
            "//example.org",
            "file:///etc",
            "data:text/html,test",
            "https://user@example.org",
            'https://x/" onmouseover="evil',
            "https://[",
            safe,
            safe,
        ]
        report = render_memo(
            {
                "company_name": payload,
                "notes": [payload],
                "risks": [{"title": payload, "description": payload, "evidence_refs": refs}],
                "credit_memo_markdown": "# [ссылка](javascript:alert(1))",
            }
        )
        parser = _Links()
        parser.feed(report)
        self.assertNotIn("img", parser.tags)
        self.assertNotIn("script", parser.tags)
        self.assertIn("&lt;img", report)
        self.assertEqual(
            parser.links, [{"href": safe, "target": "_blank", "rel": "noopener noreferrer"}]
        )

    def test_uncertain_award_is_not_reported_as_debt(self):
        fact = {
            "case_number": "А-01",
            "company_role": "defendant",
            "identity_status": "verified",
            "awarded_against_target_rub": 270572.68,
            "claim_amount_rub": 500000,
            "evidence": {
                "awarded_against_target_rub": {"paragraph": 4, "quote": "Взыскать <b>…</b>"}
            },
        }
        for change in (
            {"identity_status": "unverified"},
            {"review_required": True},
            {"awarded_against_target_rub": None},
        ):
            with self.subTest(change=change):
                report = render_memo({"court_facts": [fact | change]})
                self.assertIn("не подтверждено", report)
                self.assertNotIn("270 572", report)
                self.assertNotIn("0,00 ₽", report)
        report = render_memo({"court_facts": [fact]})
        self.assertIn("270 572,68 ₽", report)
        self.assertIn("Абзац 4", report)
        self.assertIn("&lt;b&gt;", report)
        report = render_memo({"court_facts": [fact | {"awarded_against_target_rub": 0}]})
        self.assertIn("Взыскание с заёмщика 0,00 ₽", report)
