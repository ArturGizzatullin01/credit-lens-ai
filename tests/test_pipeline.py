"""Автотесты контрактов, парсинга источников, цикла самопроверки, сверки, метрик и веб-интерфейса."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request

from creditlens.contracts import (
    ExtractedFact,
    SourceError,
    SourceStatus,
    normalize_unit,
    strict_json,
    to_rubles,
)
from creditlens.ingest import select_girbo_report
from creditlens.llm_extract import _extract_json_block, parse_court_act_deterministic
from creditlens.metrics import evaluate_dataset_runs
from creditlens.pipeline import run_dossier_pipeline
from creditlens.preprocess import (
    build_document_digest,
    extract_company_inn_from_pages,
    parse_bfo_document_deterministic,
    parse_egrul_pdf,
)
from creditlens.reconcile import evaluate_risk_rules, reconcile_facts
from creditlens.verifier import verify_extraction_and_build_feedback
from creditlens.web_ui import CreditLensHandler, HTTPServer

REPO_ROOT = Path(__file__).resolve().parent.parent
DOSSIERS_DIR = REPO_ROOT / "data" / "dossiers"
VAL_DIR = REPO_ROOT / "data" / "validation"


class ContractsAndUnitsTest(unittest.TestCase):
    def test_strict_json_rejects_duplicates_and_nan(self) -> None:
        with self.assertRaises(ValueError):
            strict_json('{"a": 1, "a": 2}')
        with self.assertRaises(ValueError):
            strict_json('{"a": NaN}')

    def test_unit_conversion_to_rubles(self) -> None:
        self.assertEqual(to_rubles(50_000, "тыс. руб."), 50_000_000)
        self.assertEqual(to_rubles(48, "млн руб."), 48_000_000)
        self.assertEqual(to_rubles(-13333, "тыс. ₽"), -13_333_000)
        self.assertIsNone(to_rubles(None, "тыс. руб."))
        with self.assertRaises(ValueError):
            to_rubles(True, "тыс. руб.")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            normalize_unit("долл. США")

    def test_source_status_rejects_unknown_state(self) -> None:
        with self.assertRaises(ValueError):
            SourceStatus(source="ФССП", state="unknown_state", checked_at="2026-12-09T00:00:00Z")


class PreprocessAndEdgeCasesTest(unittest.TestCase):
    def test_auditor_inn_is_excluded_on_page1(self) -> None:
        page1 = (
            "Информация из ГИР БО\nИНН 7714426397\nКПП 770601001\n"
            "Наименование аудиторской организации: ООО Аудит-Гарант\nИНН 3812006989\n"
        )
        company_inn, all_inns = extract_company_inn_from_pages([page1])
        self.assertEqual(company_inn, "7714426397")
        self.assertIn("3812006989", all_inns)

    def test_egrul_pdf_parser_extracts_spaced_inn_and_ogrn(self) -> None:
        cek_egrul = DOSSIERS_DIR / "d01_cek" / "egrul_7714426397.pdf"
        if not cek_egrul.exists():
            self.skipTest("d01_cek ещё не собран")
        prof = parse_egrul_pdf(cek_egrul, "7714426397")
        self.assertEqual(prof.inn, "7714426397")
        self.assertEqual(prof.ogrn, "1187746368963")
        self.assertEqual(prof.identity_status, "verified")
        self.assertEqual(prof.status, "Действующее")

    def test_select_girbo_report_guards_inn_mismatch(self) -> None:
        with self.assertRaises(SourceError) as ctx:
            select_girbo_report({"inn": "1111111111"}, [], "7714426397")
        self.assertEqual(ctx.exception.code, "inn_mismatch")

    def test_llm_json_block_strips_think_tags_and_fences(self) -> None:
        raw = "<think>Рассуждение модели...</think>\n```json\n{\"ok\": true, \"items\": [1, 2]}\n```"
        parsed = _extract_json_block(raw)
        self.assertEqual(parsed, {"ok": True, "items": [1, 2]})


class ReconciliationAndVerifierLoopTest(unittest.TestCase):
    def test_reconcile_50000_thousand_vs_48_million(self) -> None:
        doc = [
            ExtractedFact(
                fact_id="d1",
                inn="7700000009",
                metric="Выручка",
                form="0710002",
                line_code="2110",
                period=2025,
                value=50_000,
                unit="тыс. руб.",
                value_rub=50_000_000,
                source_id="doc.pdf",
                source_kind="doc",
                source_url="local://doc.pdf#page=4",
                locator="p4",
                retrieved_at="2026-12-09T00:00:00Z",
                sha256="abc",
            )
        ]
        reg = [
            ExtractedFact(
                fact_id="r1",
                inn="7700000009",
                metric="Выручка",
                form="0710002",
                line_code="2110",
                period=2025,
                value=48,
                unit="млн руб.",
                value_rub=48_000_000,
                source_id="girbo.json",
                source_kind="reg",
                source_url="https://bo.nalog.gov.ru/organizations-card/1",
                locator="current2110",
                retrieved_at="2026-12-09T00:00:00Z",
                sha256="def",
            )
        ]
        rec = reconcile_facts("7700000009", doc, reg, [("2110", 2025)])
        self.assertEqual(len(rec), 1)
        self.assertEqual(rec[0].status, "mismatch")
        self.assertEqual(rec[0].document_value_rub, 50_000_000)
        self.assertEqual(rec[0].delta_rub, 2_000_000)

    def test_verifier_catches_auditor_inn_and_wrong_page(self) -> None:
        digest = {
            "is_scan_without_text": False,
            "detected_company_inn": "7714426397",
            "all_detected_inns": ["7714426397", "3812006989"],
            "relevant_pages": [
                {"page": 1, "text": "ИНН 7714426397 Аудитор ИНН 3812006989"},
                {"page": 6, "text": "Выручка 2110 337 759 365 255"},
            ],
        }
        bad_fact = ExtractedFact(
            fact_id="doc_2110_2025",
            inn="3812006989",  # перепутан с аудитором!
            metric="Выручка",
            form="0710002",
            line_code="2110",
            period=2025,
            value=337759,
            unit="тыс. руб.",
            value_rub=337_759_000,
            source_id="cek.pdf",
            source_kind="llm",
            source_url="local://cek.pdf#page=1",  # неверная страница!
            locator="стр. 1",
            retrieved_at="2026-12-09T00:00:00Z",
            sha256="123",
            identity_status="mismatch",
        )
        ok, issues, feedback = verify_extraction_and_build_feedback(
            digest, "7714426397", [2025], ("2110",), [bad_fact]
        )
        self.assertFalse(ok)
        self.assertTrue(any("auditor_inn_confused" in x for x in issues))
        self.assertTrue(any("wrong_page_locator" in x for x in issues))
        self.assertIsNotNone(feedback)

    def test_court_third_party_does_not_assign_debt_to_borrower(self) -> None:
        act = {
            "case_number": "А40-122335/2024",
            "text": (
                "Истец: АО Мосэнергосбыт.\nОтветчик: ООО МИГ.\n"
                "Третьи лица: ООО ЦЭК.\nРЕШИЛ: Взыскать с ООО МИГ 4 804 989,54 руб."
            ),
        }
        cf = parse_court_act_deterministic(act, "7714426397", "ООО ЦЭК")
        self.assertEqual(cf.company_role, "third_party")
        self.assertEqual(cf.awarded_against_target_rub, 0.0)
        self.assertEqual(cf.identity_status, "unverified")


class EndToEndDatasetAndWebUITest(unittest.TestCase):
    def test_recompute_all_modes_without_archived_reports(self) -> None:
        gt = strict_json((VAL_DIR / "ground_truth.json").read_bytes())
        for mode in ("deterministic", "llm", "hybrid"):
            with self.subTest(mode=mode):
                results = {
                    case["dossier_id"]: run_dossier_pipeline(
                        DOSSIERS_DIR / case["dossier_id"], mode=mode,
                        cache_dir=VAL_DIR / "llm_cache", allow_cache_only=True,
                    )
                    for case in gt
                }
                report = evaluate_dataset_runs(gt, results, DOSSIERS_DIR)
                self.assertEqual(report["dossiers_count"], 12)
                self.assertEqual(report["critical_errors"]["count"], 0)
                self.assertEqual(report["extraction"]["hallucinated_on_missing"], 0)
                self.assertEqual(report["extraction"]["text_pdf_correct"], 83)
                self.assertEqual(report["claim_verifiability"]["verified_claims"], 211)
                self.assertEqual(report["claim_verifiability"]["total_claims"], 211)
                self.assertEqual(report["risk_detection"]["tp"], 12)
                self.assertEqual(report["discrepancy_detection"]["tp"], 2)
                self.assertEqual(report["efficiency"]["llm_calls_live"], 0)

    def test_offline_cache_only_pipeline_run_on_cek(self) -> None:
        cek_dir = DOSSIERS_DIR / "d01_cek"
        cache_dir = VAL_DIR / "llm_cache"
        if not cek_dir.exists() or not cache_dir.exists():
            self.skipTest("Кэш досье ещё не готов")
        res = run_dossier_pipeline(cek_dir, mode="llm", cache_dir=cache_dir, allow_cache_only=True)
        self.assertEqual(res["target_inn"], "7714426397")
        self.assertIn("Черновик кредитного заключения", res["credit_memo_markdown"])

    def test_web_ui_health_and_render(self) -> None:
        server = HTTPServer(("127.0.0.1", 0), CreditLensHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as r:
                health = json.loads(r.read().decode("utf-8"))
            self.assertTrue(health["ok"])
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/?dossier=d09_synth_discrepancy&mode=deterministic", timeout=10) as r2:
                html_page = r2.read().decode("utf-8")
            self.assertIn("CreditLens AI", html_page)
            self.assertIn("DATA_DISCREPANCY", html_page)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
