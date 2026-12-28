"""Детерминированный разбор решений в досье. Только локальные примеры."""

import json
import unittest
from pathlib import Path

from creditlens.court_parser import parse_court_act

ROOT = Path(__file__).resolve().parents[1]
AWARD = "awarded_against_target_rub"
INN = "7800000010"
NAME = "ООО «Пример-А»"


def read(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def parse(text):
    return parse_court_act({"case_number": "Тест", "text": text}, INN, NAME)


class TestCourtParser(unittest.TestCase):
    def test_partial_and_procedural_refusals(self):
        path = Path("data/dossiers/d10_synth_units_and_court_defendant")
        (act,) = read(path / "court_cases.json")
        meta = read(path / "dossier_meta.json")
        original = act["text"]
        for text, partial in (
            (original, False),
            (
                original + "\nВ удовлетворении ходатайства о привлечении третьего лица отказать.",
                False,
            ),
            (
                original.replace("полностью", "частично") + "\nВ остальной части иска отказать.",
                True,
            ),
        ):
            with self.subTest(text=text):
                fact = parse_court_act(dict(act, text=text), INN, meta["company_name"])
                self.assertEqual(fact.awarded_against_target_rub, 6_450_000)
                self.assertEqual("частично" in fact.outcome, partial)
                self.assertFalse(fact.review_required)
                self.assertIsNone(fact.claim_amount_rub)
                self.assertEqual(fact.evidence[AWARD].paragraph, 4)
        hidden = parse_court_act(
            dict(act, text=original.replace(INN, "***")), INN, meta["company_name"]
        )
        self.assertEqual(hidden.identity_status, "unverified")
        self.assertEqual(hidden.awarded_against_target_rub, 6_450_000)
        self.assertTrue(hidden.review_required)

    def test_three_roadmap_decisions(self):
        cases = read("tests/fixtures/court_synthetic.json")
        for act, claim, award in zip(cases, (10, 7, 8), (3, 0, 2), strict=True):
            with self.subTest(number=act["case_number"]):
                fact = parse_court_act(act, INN, NAME)
                self.assertEqual(fact.claim_amount_rub, claim * 1_000_000)
                self.assertEqual(fact.awarded_against_target_rub, award * 1_000_000)
                self.assertFalse(fact.review_required)
                self.assertIn(fact.evidence[AWARD].quote, act["text"])

    def test_one_paragraph_two_debtors(self):
        fact = parse(
            f"Ответчик: {NAME} (ИНН {INN}).\nРешил:\n"
            f"Взыскать с ООО «Бета» 500 руб., с {NAME} 270 572 руб. 68 коп."
        )
        self.assertEqual(fact.awarded_against_target_rub, 270572.68)
        self.assertFalse(fact.review_required)

    def test_claim_alone_or_ambiguous_award(self):
        for decision in (
            "",
            "Иск удовлетворить.",
            "В удовлетворении ходатайства отказать.",
            "Взыскать с ООО «Пример-А-Сервис» 800 руб.",
            "В иске к ООО «Пример-А-Сервис» отказать.",
            f"Взыскать с {NAME} и ООО «Бета» 800 руб.",
            f"Взыскать с {NAME} 500 руб. и 300 руб.",
            f"Взыскать солидарно с {NAME} и ООО «Бета» 800 руб.",
            f"Взыскать с {NAME} 800 руб.\nВ иске отказать.",
            f"Взыскать с {NAME} 800 руб.\nВзыскать с {NAME} 900 руб.",
        ):
            with self.subTest(decision=decision):
                fact = parse(
                    f"Ответчик: {NAME} (ИНН {INN}).\nИстец просит взыскать с {NAME} 900 руб."
                    f"\nРЕШИЛ:\n{decision}"
                )
                self.assertEqual(fact.claim_amount_rub, 900)
                self.assertIsNone(fact.awarded_against_target_rub)
                self.assertTrue(fact.review_required)

    def test_extra_award_never_confirms_incomplete_total(self):
        from creditlens.court_policy import check_model_fact
        from creditlens.dossier import run_custom
        from creditlens.web_act import _SAMPLE

        for joiner in ("\nДополнительно ", " Также ", "\n2. Кроме того, "):
            with self.subTest(joiner=joiner):
                text = _SAMPLE["court_text"] + joiner + f"взыскать с {NAME} 500 000 руб. процентов."
                result = run_custom(dict(_SAMPLE, court_text=text), "", b"", court_only=True)
                self.assertIsNone(result["court_facts"][0][AWARD])
                self.assertEqual([r["code"] for r in result["risks"]], ["COURT_NEEDS_REVIEW"])
                candidate = parse(_SAMPLE["court_text"])
                candidate.extraction_mode = "llm"
                check_model_fact(candidate, dict(text=text, case_number="Тест"), INN, NAME)
                self.assertTrue(candidate.review_required)
                self.assertTrue(any("все взыскания" in e for e in candidate.evidence_errors))

    def test_denial_of_claim(self):
        fact = parse(
            f"Ответчик: {NAME} (ИНН {INN}).\nВ удовлетворении исковых требований отказать."
        )
        self.assertEqual(fact.awarded_against_target_rub, 0)
        self.assertFalse(fact.review_required)

    def test_foreign_inn_or_conflicting_identity(self):
        for inn in ("***", "7800000020", INN + "0"):
            with self.subTest(inn=inn):
                fact = parse(
                    f"Истец: ООО «Бета» (ИНН {INN}). Ответчик: {NAME} (ИНН {inn}).\n"
                    f"РЕШИЛ: Взыскать с {NAME} 500 руб."
                )
                self.assertNotEqual(fact.identity_status, "verified")
                self.assertTrue(fact.review_required)
        conflict = parse(
            f"Ответчик: {NAME} (ИНН {INN}).\nРЕШИЛ: Взыскать с {NAME} (ИНН 7800000020) 500 руб."
        )
        self.assertTrue(conflict.review_required)

    def test_third_party_is_not_automatically_cleared(self):
        path = Path("data/dossiers/d01_cek")
        (act,) = read(path / "court_cases.json")
        meta = read(path / "dossier_meta.json")
        fact = parse_court_act(act, meta["target_inn"], meta["company_name"])
        self.assertEqual(fact.company_role, "third_party")
        self.assertEqual(fact.awarded_against_target_rub, 0)
        self.assertTrue(fact.review_required)
        unknown = parse(f"Третье лицо: {NAME} (ИНН {INN}).\nРЕШИЛ: Взыскать с ООО «Бета» 800 руб.")
        self.assertIsNone(unknown.awarded_against_target_rub)
