"""Офлайн-проверка формата ответа модели и совместимости с кэшем ЧП3."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from creditlens.llm_extract import COURT_RESPONSE_SCHEMA, ModelError, extract_court_act_llm


class CourtExtractionTests(unittest.TestCase):
    def setUp(self):
        self.quote = "Взыскать с ООО «А» 123 руб. 45 коп."
        self.act = {"case_number": "Тест", "text": f" Ответчик: ООО «А».\n\n {self.quote} "}
        self.args = (self.act, "7800000010", "ООО «А»")

    @patch("creditlens.llm_extract.cached_llm_call")
    def test_numbering_and_field_evidence(self, call):
        evidence = {"awarded_against_target_rub": {"paragraph": 2, "quote": self.quote}}
        call.return_value = (
            {
                "claim_amount_rub": 500,
                "awarded_against_target_rub": 123.45,
                "evidence": evidence,
            },
            "",
            None,
        )
        fact = extract_court_act_llm(*self.args, verifier_feedback="Проверь сумму")
        self.assertIn(f"[1] Ответчик: ООО «А».\n[2] {self.quote}", call.call_args.args[3])
        self.assertIn("Проверь сумму", call.call_args.args[3])
        self.assertIs(call.call_args.kwargs["response_schema"], COURT_RESPONSE_SCHEMA)
        self.assertEqual(fact.claim_amount_rub, 500)
        self.assertEqual(fact.awarded_against_target_rub, 123.45)
        self.assertEqual(fact.to_dict()["evidence"], evidence)
        self.assertEqual(fact.locator, "Абзац 2")

    @patch("creditlens.llm_extract.cached_llm_call")
    def test_invalid_or_missing_data_is_not_zero(self, call):
        for value in (None, False, -1, "0", float("inf"), float("nan"), 10**400):
            with self.subTest(value=value):
                call.return_value = (
                    {
                        "awarded_against_target_rub": value,
                        "evidence": {
                            "identity_status": {"paragraph": True, "quote": "ИНН"},
                            "company_role": {"paragraph": 1, "quote": "  "},
                            "outcome": ["отказ"],
                        },
                    },
                    "",
                    None,
                )
                fact = extract_court_act_llm(*self.args)
                self.assertIsNone(fact.claim_amount_rub)
                self.assertIsNone(fact.awarded_against_target_rub)
                self.assertEqual(fact.evidence, {})
        call.return_value = ({}, "", None)
        self.assertIsNone(extract_court_act_llm(*self.args).awarded_against_target_rub)
        call.return_value = ({"awarded_against_target_rub": 0}, "", None)
        self.assertEqual(extract_court_act_llm(*self.args).awarded_against_target_rub, 0)

    @patch("creditlens.llm_extract._append_usage_trace")
    @patch("creditlens.llm_extract.call_llm_json")
    def test_legacy_replay_is_opt_in_and_new_cache_wins(self, call, _trace):
        data = Path(__file__).resolve().parents[1] / "data"
        dossier = data / "dossiers/d10_synth_units_and_court_defendant"
        meta = json.loads((dossier / "dossier_meta.json").read_text(encoding="utf-8"))
        act = json.loads((dossier / "court_cases.json").read_text(encoding="utf-8"))[0]
        args = (act, meta["target_inn"], meta["company_name"])
        with TemporaryDirectory() as tmp:
            cache = Path(tmp)
            for path in (data / "validation/checkpoint3/llm_cache").glob("llm_court_*.json"):
                (cache / path.name).write_bytes(path.read_bytes())
            options = {"cache_dir": cache, "model": "qwen3.8:27b"}
            with self.assertRaises(ModelError) as miss:
                extract_court_act_llm(*args, **options, allow_cache_only=True)
            self.assertEqual(miss.exception.code, "cache_miss")
            options["legacy_court_cache"] = True
            old = extract_court_act_llm(*args, **options, allow_cache_only=True)
            self.assertEqual(old.extraction_mode, "legacy")
            self.assertEqual(old.awarded_against_target_rub, 6_450_000)
            call.assert_not_called()
            call.return_value = ({"awarded_against_target_rub": None}, "{}", {})
            live = extract_court_act_llm(*args, **options)
            replay = extract_court_act_llm(*args, **options, allow_cache_only=True)
            call.assert_called_once()
            self.assertEqual(replay, live)
            self.assertEqual(replay.extraction_mode, "llm")
            self.assertIsNone(replay.awarded_against_target_rub)
