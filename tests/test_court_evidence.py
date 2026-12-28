"""Проверки доказательств на синтетических абзацах."""

import unittest

from creditlens.contracts import CourtCitation, CourtFact
from creditlens.court_evidence import court_evidence_errors


class CourtEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.inn = "7800000010"
        self.role = "Ответчик ООО «Альфа» (ИНН 7800000010)."
        self.claim = "Требования истца составили 1 млн руб."
        self.result = "Взыскать с ООО «Альфа» 270 572 руб. 68 коп. В остальной части отказать."
        self.award = "awarded_against_target_rub"
        self.fact = CourtFact(
            case_number="test",
            target_inn=self.inn,
            company_name_in_act='ООО "Альфа"',
            company_role="defendant",
            claim_amount_rub=1_000_000,
            awarded_against_target_rub=270572.68,
            outcome="частично",
            instance="первая",
            identity_status="verified",
            source_id="test",
            source_url="local://test",
            locator="3",
            evidence={
                "company_role": CourtCitation(1, self.role),
                "identity_status": CourtCitation(1, self.role),
                "claim_amount_rub": CourtCitation(2, self.claim),
                self.award: CourtCitation(3, self.result),
                "outcome": CourtCitation(3, self.result),
            },
        )

    def errors(self):
        act = {"text": "\n\n".join((self.role, self.claim, self.result))}
        return court_evidence_errors(self.fact, act, self.inn)

    def set_result(self, text):
        self.result = text
        self.fact.evidence[self.award] = self.fact.evidence["outcome"] = CourtCitation(3, text)

    def test_exact_kopeks(self):
        for money in ("270 572 руб. 68 коп.", "270\xa0572,68 ₽", "270572.68 рублей"):
            with self.subTest(money=money):
                self.set_result(f"Взыскать с ООО «Альфа» {money}.")
                self.fact.awarded_against_target_rub = 270572.68
                self.assertEqual(self.errors(), [])
                self.fact.awarded_against_target_rub = 270572
                self.assertTrue(self.errors())

    def test_wrong_paragraph_and_fabricated_quote(self):
        for number, quote in [
            (0, self.result),
            (1, self.result),
            (4, self.result),
            (3, "Иск отклонён"),
            (3, ""),
        ]:
            with self.subTest(number=number, quote=quote):
                self.fact.evidence["outcome"] = CourtCitation(number, quote)
                self.assertTrue(self.errors())
        del self.fact.evidence["outcome"]
        self.assertTrue(self.errors())

    def test_hidden_or_partial_inn(self):
        for inn in ("***", self.inn + "1"):
            self.role = f"Ответчик ООО «Альфа» (ИНН {inn})."
            self.fact.evidence["company_role"] = self.fact.evidence["identity_status"] = (
                CourtCitation(1, self.role)
            )
            self.assertTrue(self.errors())

    def test_verified_needs_target_and_inn_marker(self):
        for line in (
            "ООО «Бета» (ИНН 7800000010).",
            "ООО «Альфа» (ОГРН 7800000010).",
            "ООО «Альфа» и ООО «Бета» (ИНН 7800000010).",
        ):
            with self.subTest(line=line):
                self.role = line
                self.fact.evidence["company_role"] = self.fact.evidence["identity_status"] = (
                    CourtCitation(1, line)
                )
                self.assertTrue(self.errors())

    def test_other_paragraph_contradicts_zero(self):
        self.fact.awarded_against_target_rub = 0
        self.set_result("В иске к ООО «Альфа» отказано.")
        self.result += "\nВзыскать с ООО «Альфа» 200 руб."
        self.assertTrue(self.errors())

    def test_zero_needs_explicit_ground(self):
        self.fact.awarded_against_target_rub = 0
        self.fact.evidence[self.award] = CourtCitation(3, "отказать.")
        self.assertTrue(self.errors())
        self.set_result("В иске к ООО «Альфа» отказано.")
        self.assertEqual(self.errors(), [])

    def test_inconsistent_role_and_similar_name(self):
        self.fact.company_role = "third_party"
        self.assertTrue(self.errors())
        self.fact.company_role = "defendant"
        self.set_result("Взыскать с ООО «Альфа-Сервис» 270 572,68 руб.")
        self.assertTrue(self.errors())

    def test_award_is_not_a_claim(self):
        self.set_result("Взыскать с ООО «Альфа» 270 572 руб. 68 коп.")
        self.fact.claim_amount_rub = self.fact.awarded_against_target_rub
        self.fact.evidence["claim_amount_rub"] = self.fact.evidence[self.award]
        self.assertTrue(self.errors())

    def test_wrong_debtor_same_paragraph(self):
        self.set_result("Взыскать с ООО «Бета» 270 572,68 руб., с ООО «Альфа» 400 руб.")
        self.assertTrue(self.errors())
        self.fact.awarded_against_target_rub = 400
        self.assertEqual(self.errors(), [])
        self.fact.awarded_against_target_rub = 0
        self.fact.evidence[self.award] = CourtCitation(3, "Взыскать с ООО «Бета» 270 572,68 руб.")
        self.assertTrue(self.errors())

    def test_request_cannot_be_quoted_as_judgment(self):
        self.set_result("Истец просит взыскать с ООО «Альфа» 270 572,68 руб.")
        self.fact.evidence[self.award] = CourtCitation(3, "взыскать с ООО «Альфа» 270 572,68 руб.")
        self.assertTrue(self.errors())

    def test_role_needs_party_not_just_any_quote(self):
        self.fact.evidence["company_role"] = CourtCitation(2, self.claim)
        self.assertTrue(self.errors())
