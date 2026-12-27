"""Проверки на изменённых копиях d09. Факты в реестре не участвуют в выборе колонки."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from creditlens.preprocess import (
    build_document_digest,
    financial_table_issues,
    parse_bfo_document_deterministic,
)
from creditlens.review import check_fact_grounding, slot_presence

REPORT = (
    Path(__file__).resolve().parents[1] / "data/dossiers/d09_synth_discrepancy/borrower_report.txt"
).read_text(encoding="utf-8")
HEADER = "За 2025 г.   За 2024 г."
ROW = "Выручка   2110   50 000   41 000"
PERIODS = [2025, 2024]
CODES = ("2110", "2400", "1300", "1600")


class FinancialTableTests(unittest.TestCase):
    def parse(self, text):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.txt"
            path.write_text(text, encoding="utf-8")
            self.digest = build_document_digest(path)
        self.issues = financial_table_issues(self.digest, CODES, PERIODS)
        facts = parse_bfo_document_deterministic(self.digest, "7700000009", CODES, PERIODS)
        return {f.period: f for f in facts if f.line_code == "2110"}

    def test_one_year_resets_header_and_retains_grouped_thousands(self):
        for amount, expected in [("50 000", 50000), ("(50 000)", -50000), ("1\xa0061\xa0635", 1061635)]:
            with self.subTest(amount=amount):
                facts = self.parse(
                    REPORT.replace(HEADER, "За 2024 г.")
                    .replace("50 000   41 000", amount)
                    .replace("   1 900", "")
                )
                self.assertEqual(self.issues, [])
                self.assertEqual(list(facts), [2024])
                self.assertEqual(facts[2024].value_rub, expected * 1000)
                self.assertEqual(check_fact_grounding(facts[2024], self.digest, PERIODS), "grounded")
                self.assertEqual(slot_presence(self.digest, "2110", 2025, PERIODS), ("absent", []))

    def test_reversed_columns_are_checked_in_actual_order(self):
        facts = self.parse(
            REPORT.replace(HEADER, "За 2024 г.   За 2025 г.").replace("50 000   41 000", "41 000   50 000")
        )
        self.assertEqual(self.issues, [])
        self.assertEqual(facts[2025].value, 50000)
        self.assertEqual(check_fact_grounding(facts[2025], self.digest, PERIODS), "grounded")
        wrong = replace(facts[2024], period=2025)
        self.assertEqual(check_fact_grounding(wrong, self.digest, PERIODS), "wrong_column")

    def test_lost_position_never_creates_two_values(self):
        for tail in ("           41 000", "50 000", "41 000   неизвестно", "??   41 000"):
            with self.subTest(tail=tail):
                facts = self.parse(REPORT.replace("50 000   41 000", tail))
                self.assertEqual(facts, {})
                self.assertEqual(
                    [x[:2] for x in self.issues],
                    [("FINANCIAL_COLUMN_AMBIGUOUS", ("2110", year)) for year in PERIODS],
                )

    def test_explicit_blank_keeps_second_column(self):
        facts = self.parse(REPORT.replace("50 000   41 000", "—   41 000"))
        self.assertEqual(list(facts), [2024])
        self.assertEqual(facts[2024].value, 41000)
        self.assertEqual(slot_presence(self.digest, "2110", 2025, PERIODS), ("dash", [4]))

    def test_exclude_only_conflicting_slot_and_show_both_rows(self):
        original = self.parse(REPORT)[2025]
        for rows in ([ROW, ROW.replace("50 000", "48 000")], [ROW.replace("50 000", "48 000"), ROW]):
            with self.subTest(rows=rows):
                facts = self.parse(REPORT.replace(ROW, "\n".join(rows)))
                self.assertEqual(list(facts), [2024])
                ((code, slot, detail),) = self.issues
                self.assertEqual((code, slot), ("FINANCIAL_VALUE_CONFLICT", ("2110", 2025)))
                for row in rows:
                    self.assertIn(row, detail)
                self.assertNotEqual(check_fact_grounding(original, self.digest, PERIODS), "grounded")
                self.assertEqual(check_fact_grounding(facts[2024], self.digest, PERIODS), "grounded")

    def test_missing_or_conflicting_unit_never_assumes_thousands(self):
        for unit in ("", "Единица измерения: руб.\nЕдиница измерения: тыс. руб."):
            facts = self.parse(REPORT.replace("Единица измерения: тыс. руб.", unit))
            self.assertIsNone(self.digest["detected_unit"])
            self.assertEqual(self.issues[0][:2], ("FINANCIAL_UNIT_UNVERIFIED", None))
            self.assertIsNone(facts[2025].value_rub)
            self.assertNotEqual(check_fact_grounding(facts[2025], self.digest, PERIODS), "grounded")
        facts = self.parse(REPORT.replace("тыс. руб.", "руб."))
        self.assertEqual(facts[2025].value_rub, 50000)
        self.assertEqual(
            check_fact_grounding(replace(facts[2025], unit="тыс. руб."), self.digest, PERIODS),
            "unit_unverified",
        )
