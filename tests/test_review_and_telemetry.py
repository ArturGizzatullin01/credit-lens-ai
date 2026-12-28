"""Тесты финального контролёра результата (внешний цикл) и учёта затрат (токены, время)."""

from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import creditlens.pipeline as pipeline
from creditlens.contracts import CourtFact, ExtractedFact, strict_json
from creditlens.metrics import evaluate_dataset_runs
from creditlens.preprocess import build_document_digest
from creditlens.review import check_fact_grounding, merge_rerun_facts, review_result, slot_presence
from creditlens.telemetry import (
    LLMCall,
    RunTelemetry,
    describe_distribution,
    estimate_tokens,
    split_thinking,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DOSSIERS_DIR = REPO_ROOT / "data" / "dossiers"
CACHE_DIR = REPO_ROOT / "data" / "validation" / "llm_cache"
D09 = DOSSIERS_DIR / "d09_synth_discrepancy"
D10 = DOSSIERS_DIR / "d10_synth_units_and_court_defendant"
PERIODS = [2025, 2024]


def _digest(dossier: Path, name: str) -> dict:
    return build_document_digest(dossier / name, source_url=f"local://{dossier.name}/{name}")


def _fact(code: str, period: int, value: int, page: int, unit: str = "тыс. руб.") -> ExtractedFact:
    return ExtractedFact(
        fact_id=f"doc_{code}_{period}",
        inn="7700000009",
        metric=code,
        form="0710002",
        line_code=code,
        period=period,
        value=value,
        unit=unit,
        value_rub=value * 1000,
        source_id="borrower_report.txt",
        source_kind="test",
        source_url=f"local://d09/borrower_report.txt#page={page}",
        locator="test",
        retrieved_at="2026-12-10T00:00:00Z",
        sha256="0" * 64,
    )


class TelemetryTest(unittest.TestCase):
    def test_summary_aggregates_tokens_by_trigger_and_stage_time(self) -> None:
        tel = RunTelemetry()
        with tel.stage("financial_extraction"):
            pass
        for trigger, p, c in (
            ("initial", 1000, 200),
            ("verifier_retry", 1100, 210),
            ("review_rerun", 1200, 220),
        ):
            tel.record_llm(
                LLMCall(
                    step="financial_extraction",
                    model="m",
                    attempt=1,
                    trigger=trigger,
                    from_cache=False,
                    tokens_source="measured",
                    prompt_tokens=p,
                    completion_tokens=c,
                    llm_seconds=2.0,
                    wall_seconds=2.1,
                    prompt_chars=10,
                    reply_chars=10,
                    thinking_chars=0,
                )
            )
        tel.finish()
        s = tel.summary()
        self.assertEqual(s["llm_calls"], 3)
        self.assertEqual(s["total_tokens"], 3930)
        self.assertEqual(s["by_trigger"]["review_rerun"]["total_tokens"], 1420)
        self.assertEqual(s["llm_seconds"], 6.0)
        self.assertIn("financial_extraction", s["stage_seconds"])

    def test_unknown_token_source_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            LLMCall(
                step="x",
                model="m",
                attempt=1,
                trigger="initial",
                from_cache=True,
                tokens_source="guess",
                prompt_tokens=1,
                completion_tokens=1,
                llm_seconds=None,
                wall_seconds=0,
                prompt_chars=1,
                reply_chars=1,
                thinking_chars=0,
            )

    def test_thinking_split_and_estimate(self) -> None:
        think, answer = split_thinking('<think>рассуждение</think>{"a": 1}')
        self.assertEqual(think, "рассуждение")
        self.assertEqual(answer, '{"a": 1}')
        # Цифры у Qwen идут по одной: строка из 6 цифр — не меньше 6 токенов
        self.assertGreaterEqual(estimate_tokens("337759"), 6)

    def test_distribution_p95_uses_nearest_rank(self) -> None:
        d = describe_distribution([1, 2, 3, 4, 100])
        self.assertEqual(d["median"], 3)
        self.assertEqual(d["p95"], 100)
        self.assertIsNone(describe_distribution([])["mean"])

    def test_cached_run_reports_tokens_and_time(self) -> None:
        res = pipeline.run_dossier_pipeline(
            D09, mode="llm", cache_dir=CACHE_DIR, allow_cache_only=True
        )
        tel = res["telemetry"]
        self.assertGreaterEqual(tel["llm_calls"], 1)
        self.assertGreater(tel["total_tokens"], 0)
        self.assertEqual(tel["llm_calls_live"], 0)
        self.assertTrue(set(tel["tokens_sources"]) <= {"cached_measured", "recounted", "estimated"})
        self.assertGreater(tel["wall_seconds"], 0)


class GroundingTest(unittest.TestCase):
    def test_value_must_stand_in_its_row_and_year_column(self) -> None:
        dg = _digest(D09, "borrower_report.txt")
        self.assertEqual(
            check_fact_grounding(_fact("1300", 2025, 14000, 2), dg, PERIODS), "grounded"
        )
        self.assertEqual(
            check_fact_grounding(_fact("1300", 2025, 11500, 2), dg, PERIODS), "wrong_column"
        )
        self.assertEqual(
            check_fact_grounding(_fact("1300", 2025, 99999, 2), dg, PERIODS), "value_not_in_row"
        )
        self.assertEqual(
            check_fact_grounding(_fact("1300", 2025, 14000, 1), dg, PERIODS), "code_not_on_page"
        )

    def test_dash_is_not_treated_as_missing_value(self) -> None:
        dg = _digest(D10, "borrower_report.txt")
        self.assertEqual(slot_presence(dg, "1300", 2024, PERIODS)[0], "dash")
        self.assertEqual(slot_presence(dg, "1300", 2025, PERIODS)[0], "value")


class ReviewerTest(unittest.TestCase):
    def test_reviewer_flags_ungrounded_value_without_leaking_registry(self) -> None:
        dg = _digest(D09, "borrower_report.txt")
        issues = review_result(
            mode="llm",
            target_inn="7700000009",
            target_periods=PERIODS,
            digest=dg,
            doc_facts=[_fact("1600", 2025, 42001, 2)],
            reconciliation=[],
            court_facts=[],
            court_acts=[],
            risks=[],
            memo_markdown="## 1.\n## 2.\n## 3.\n## 4.\n## 5.\n",
        )
        rerun = [i for i in issues if i.action == "rerun"]
        self.assertEqual(len(rerun), 1)
        self.assertEqual(rerun[0].target_step, "financial_extraction")
        self.assertNotIn("42 000 000", rerun[0].feedback or "")

    def test_reviewer_catches_inconsistent_court_fact(self) -> None:
        act = {
            "case_number": "А00-1/2025",
            "text": "Третье лицо: ООО «Тест». Взыскать с ООО «Другое» 100 руб.",
        }
        cf = CourtFact(
            case_number="А00-1/2025",
            target_inn="7700000009",
            company_name_in_act="ООО «Тест»",
            company_role="third_party",
            claim_amount_rub=100.0,
            awarded_against_target_rub=100.0,
            outcome="взыскано",
            instance="первая",
            identity_status="verified",
            source_id="a",
            source_url="local://a",
            locator="x",
        )
        issues = review_result(
            mode="llm",
            target_inn="7700000009",
            target_periods=PERIODS,
            digest=None,
            doc_facts=[],
            reconciliation=[],
            court_facts=[cf],
            court_acts=[act],
            risks=[],
            memo_markdown="## 1.\n## 2.\n## 3.\n## 4.\n## 5.\n",
        )
        court = [i for i in issues if i.code == "COURT_FACT_INCONSISTENT"]
        self.assertEqual(len(court), 1)
        self.assertIn("третьего лица", court[0].feedback or "")
        self.assertIn("отсутствует", court[0].feedback or "")

    def test_merge_accepts_only_grounded_target_slots(self) -> None:
        dg = _digest(D09, "borrower_report.txt")
        current = [_fact("1600", 2025, 42001, 2), _fact("1300", 2025, 14000, 2)]
        rerun = [_fact("1600", 2025, 42000, 2), _fact("1300", 2025, 77, 2)]
        merged, outcomes = merge_rerun_facts(current, rerun, {("1600", 2025)}, dg, PERIODS)
        by_slot = {(f.line_code, f.period): f.value for f in merged}
        self.assertEqual(by_slot[("1600", 2025)], 42000)
        self.assertEqual(by_slot[("1300", 2025)], 14000)  # нецелевой слот не тронут
        self.assertEqual(outcomes[0]["result"], "fixed")

    def test_outer_loop_reruns_extraction_and_fixes_misread_value(self) -> None:
        """Модель сначала ошибается в выручке, контролёр перезапускает шаг — ошибка исправлена."""
        real = pipeline.extract_financial_facts_llm
        calls: list[str] = []

        def dispatch(digest, inn, periods, **kwargs):
            trigger = kwargs.get("trigger")
            calls.append(trigger)
            if trigger == "review_rerun":
                # «Перечитанный» документ: берём из кэша ответ исходной попытки, где выручка верная
                kwargs["verifier_feedback"] = None
            facts, meta = real(digest, inn, periods, **kwargs)
            if trigger != "review_rerun":
                # Первая попытка «ошиблась»: выручка 2025 подменена числом, которого нет в документе
                facts = [
                    replace(f, value=51000, value_rub=51_000_000)
                    if (f.line_code, f.period) == ("2110", 2025)
                    else f
                    for f in facts
                ]
            return facts, meta

        with mock.patch.object(pipeline, "extract_financial_facts_llm", side_effect=dispatch):
            res = pipeline.run_dossier_pipeline(
                D09, mode="llm", cache_dir=CACHE_DIR, allow_cache_only=True
            )

        self.assertIn("review_rerun", calls)
        self.assertEqual(res["review_status"], "fixed_by_rerun")
        rev = {(f["line_code"], f["period"]): f["value"] for f in res["document_facts"]}
        self.assertEqual(rev[("2110", 2025)], 50000)
        first_round = res["review_trace"][0]
        self.assertTrue(
            any(i["code"].startswith("UNGROUNDED_VALUE") for i in first_round["issues"])
        )
        self.assertIn("## 7. Финальная проверка результата", res["credit_memo_markdown"])

    def test_hybrid_reviewer_fills_missed_prior_year_from_parser_without_llm_rerun(self) -> None:
        """LLM пропускает выручку прошлого года; в hybrid контролёр берёт её у табличного
        парсера, не тратя токены."""
        real = pipeline.extract_financial_facts_llm
        calls: list[str] = []

        def dispatch(digest, inn, periods, **kwargs):
            calls.append(kwargs.get("trigger"))
            facts, meta = real(digest, inn, periods, **kwargs)
            return [f for f in facts if (f.line_code, f.period) != ("2110", 2024)], meta

        with mock.patch.object(pipeline, "extract_financial_facts_llm", side_effect=dispatch):
            res = pipeline.run_dossier_pipeline(
                D09, mode="hybrid", cache_dir=CACHE_DIR, allow_cache_only=True
            )

        self.assertNotIn("review_rerun", calls)
        self.assertEqual(res["review_status"], "fixed_by_rerun")
        self.assertIn(
            ("2110", 2024), {(f["line_code"], f["period"]) for f in res["document_facts"]}
        )
        action = res["review_trace"][0]["actions"][0]
        self.assertEqual(action["extractor"], "deterministic_fallback")
        self.assertEqual(action["outcomes"][0]["result"], "filled")
        self.assertIn("Резервный табличный парсер", res["credit_memo_markdown"])

    def test_foreign_inn_and_scan_are_escalated_not_rerun(self) -> None:
        for did, code in (
            ("d11_synth_foreign_inn", "FOREIGN_INN_DOCUMENT"),
            ("d12_synth_scan_no_ocr", "OCR_REQUIRED"),
        ):
            res = pipeline.run_dossier_pipeline(
                DOSSIERS_DIR / did, mode="llm", cache_dir=CACHE_DIR, allow_cache_only=True
            )
            self.assertEqual(res["review_status"], "accepted_with_escalations", did)
            self.assertIn(code, [e["code"] for e in res["escalations"]], did)
            self.assertFalse(any(r["actions"] for r in res["review_trace"]), did)

    def test_foreign_inn_found_from_title_page_when_parser_extracted_nothing(self) -> None:
        res = pipeline.run_dossier_pipeline(
            DOSSIERS_DIR / "d11_synth_foreign_inn", mode="deterministic"
        )
        codes = [e["code"] for e in res["escalations"]]
        self.assertIn("FOREIGN_INN_DOCUMENT", codes)
        self.assertNotIn("MISSING_PRESENT_VALUE", codes)


class EfficiencyMetricsTest(unittest.TestCase):
    def test_metrics_report_contains_efficiency_block(self) -> None:
        gt = strict_json(
            (REPO_ROOT / "data" / "validation" / "ground_truth.json").read_text(encoding="utf-8")
        )
        gt = [
            g
            for g in gt
            if g["dossier_id"] in ("d09_synth_discrepancy", "d10_synth_units_and_court_defendant")
        ]
        preds = {
            g["dossier_id"]: pipeline.run_dossier_pipeline(
                DOSSIERS_DIR / g["dossier_id"],
                mode="llm",
                cache_dir=CACHE_DIR,
                allow_cache_only=True,
            )
            for g in gt
        }
        report = evaluate_dataset_runs(gt, preds, DOSSIERS_DIR)
        eff = report["efficiency"]
        self.assertGreater(eff["total_tokens"], 0)
        self.assertEqual(eff["tokens_per_dossier"]["sum"], eff["total_tokens"])
        self.assertIn("review_status_counts", eff)
        self.assertIn("total_tokens", report["per_dossier"][0])

    def test_usage_trace_logs_live_calls_without_secrets(self) -> None:
        import os
        import tempfile

        from creditlens import llm_extract

        self.assertEqual(llm_extract.DEFAULT_OLLAMA_URL, "http://127.0.0.1:11434")
        self.assertEqual(llm_extract.DEFAULT_NUM_CTX, 16384)

        with tempfile.TemporaryDirectory() as tmp:
            trace_file = Path(tmp) / "trace.jsonl"
            fake_usage = {
                "prompt_tokens": 120,
                "completion_tokens": 30,
                "llm_seconds": 0.42,
                "wall_seconds": 0.45,
                "thinking_chars": 0,
                "context_limit": 16384,
                "context_truncated": False,
            }
            old_trace = os.environ.get("CREDITLENS_LLM_TRACE_PATH")
            old_user = os.environ.get("CREDITLENS_USER")
            os.environ["CREDITLENS_LLM_TRACE_PATH"] = str(trace_file)
            os.environ["CREDITLENS_USER"] = "tester-user"
            try:
                with mock.patch.object(
                    llm_extract,
                    "call_llm_json",
                    return_value=({"ok": True}, '{"ok": true}', fake_usage),
                ):
                    llm_extract.cached_llm_call(
                        "fin",
                        "test-key",
                        "sys",
                        "usr",
                        cache_dir=None,
                        allow_cache_only=False,
                        base_url="http://user:secret-pass@127.0.0.1:11434?token=abc",
                        provider="ollama",
                        model="qwen3:30b-a3b",
                        step="financial_extraction",
                    )
            finally:
                if old_trace is None:
                    os.environ.pop("CREDITLENS_LLM_TRACE_PATH", None)
                else:
                    os.environ["CREDITLENS_LLM_TRACE_PATH"] = old_trace
                if old_user is None:
                    os.environ.pop("CREDITLENS_USER", None)
                else:
                    os.environ["CREDITLENS_USER"] = old_user

            raw = trace_file.read_text(encoding="utf-8")
            self.assertNotIn("secret-pass", raw)
            self.assertNotIn("super-secret-key", raw)
            self.assertNotIn("token=abc", raw)
            rec = strict_json(raw.strip())
            self.assertEqual(rec["user"], "tester-user")
            self.assertEqual(rec["base_url"], "http://127.0.0.1:11434")
            self.assertEqual(rec["total_tokens"], 150)
            self.assertFalse(rec["from_cache"])


if __name__ == "__main__":
    unittest.main()
