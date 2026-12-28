"""Проверка ссылок на оригиналы от ввода TXT до заключения и метрик."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from creditlens.llm_extract import extract_financial_facts_llm
from creditlens.metrics import evaluate_dataset_runs
from creditlens.pipeline import run_dossier_pipeline
from creditlens.preprocess import build_document_digest, parse_bfo_document_deterministic

DATA = Path(__file__).resolve().parents[1] / "data"
D09 = DATA / "dossiers" / "d09_synth_discrepancy"
D11 = DATA / "dossiers" / "d11_synth_foreign_inn"


class PageEvidenceTest(unittest.TestCase):
    def test_sparse_txt_original_pages_end_to_end(self) -> None:
        gt = json.loads((DATA / "validation/ground_truth.json").read_text(encoding="utf-8"))
        case = next(g for g in gt if g["dossier_id"] == D09.name)
        expected = {
            (e["line_code"], e["period"]): e["expected_page"]
            for e in case["expected_document_facts"]
        }
        for mode in ("deterministic", "llm", "hybrid"):
            with self.subTest(mode=mode):
                result = run_dossier_pipeline(
                    D09,
                    mode=mode,
                    allow_cache_only=True,
                    cache_dir=DATA / "validation/llm_cache",
                )
                facts = result["document_facts"]
                self.assertEqual(len(facts), 8)
                for f in facts:
                    page = expected[(f["line_code"], f["period"])]
                    self.assertTrue(f["source_url"].endswith(f"#page={page}"))
                    self.assertIn(f"стр. {page},", f["locator"])
                    self.assertIn(f["source_url"], result["credit_memo_markdown"])
                self.assertNotIn("#page=3", result["credit_memo_markdown"])
                metrics = evaluate_dataset_runs([case], {D09.name: result}, DATA / "dossiers")
                self.assertEqual(metrics["claim_verifiability"]["verifiability_pct"], 100.0)

    def test_page_numbers_not_indexes_even_after_page_filter(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            txt = Path(folder) / "report.txt"
            txt.write_text(
                "\ufeff===  СТРАНИЦА  2 ===\nИНН 7700000009\npage=5\nПриложение\n"
                "=== СТРАНИЦА 9 ===\nВыручка 2110  50 000   41 000\n",
                encoding="utf-8",
            )
            digest = build_document_digest(txt)
            self.assertEqual(digest["page_count"], 3)
            self.assertEqual([p["page"] for p in digest["relevant_pages"]], [2, 9])
            self.assertEqual(digest["detected_company_inn"], "7700000009")
            txt.write_text("Обычный текст с URL doc.pdf#page=24", encoding="utf-8")
            self.assertEqual(build_document_digest(txt)["page_numbers"], [1])
            for marker in ("0", "-1", "3"):
                txt.write_text(f"=== СТРАНИЦА 3 ===\nЗаголовок\npage={marker}", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "номер страницы"):
                    build_document_digest(txt)

    def test_legacy_replay_only_on_cache_miss_and_exact_match_wins(self) -> None:
        digest = build_document_digest(D09 / "borrower_report.txt")
        args = (digest, digest["detected_company_inn"], [2025, 2024])
        item = {"line_code": "2110", "period": 2025, "value": 50000}

        def reply(page: int) -> tuple[dict, str, dict]:
            return {"facts": [{**item, "page": page}]}, "", {}

        with (
            tempfile.TemporaryDirectory() as folder,
            patch("creditlens.llm_extract._append_usage_trace"),
        ):
            cache = Path(folder)
            legacy = dict(digest, page_numbers=[1, 2, 3])
            legacy["relevant_pages"] = [
                dict(p, page=i) for i, p in enumerate(digest["relevant_pages"], 1)
            ]
            with patch("creditlens.llm_extract.call_llm_json", return_value=reply(3)):
                extract_financial_facts_llm(legacy, *args[1:], cache_dir=cache)
            facts, meta = extract_financial_facts_llm(*args, cache_dir=cache, allow_cache_only=True)
            self.assertEqual(meta["legacy_page_map"][3], 4)
            self.assertTrue(facts[0].source_url.endswith("#page=4"))
            with patch("creditlens.llm_extract.call_llm_json", return_value=reply(4)) as llm:
                extract_financial_facts_llm(*args, cache_dir=cache)
                self.assertIn("=== СТРАНИЦА 4 ===", llm.call_args.args[1])
            facts, meta = extract_financial_facts_llm(*args, cache_dir=cache, allow_cache_only=True)
            self.assertEqual(meta["legacy_page_map"], {})
            self.assertTrue(facts[0].source_url.endswith("#page=4"))

    def test_invented_or_missing_page_never_published_as_page_one(self) -> None:
        digest = build_document_digest(D09 / "borrower_report.txt")
        item = {"line_code": "2110", "period": 2025, "value": 50000}
        items = [dict(item, page=p) for p in (True, None, 3, 4)]
        with (
            patch("creditlens.llm_extract._append_usage_trace"),
            patch(
                "creditlens.llm_extract.call_llm_json",
                return_value=({"facts": items}, "", {}),
            ),
        ):
            facts, meta = extract_financial_facts_llm(digest, "7700000009", [2025, 2024])
        self.assertEqual(meta["dropped_items"], {"invalid_page": 3})
        self.assertEqual(len(facts), 1)
        self.assertTrue(facts[0].source_url.endswith("#page=4"))

    def test_short_year_headers_preserve_foreign_inn_and_filter_years(self) -> None:
        res = run_dossier_pipeline(D11, mode="deterministic")
        self.assertEqual(len(res["document_facts"]), 4)
        self.assertEqual({f["identity_status"] for f in res["document_facts"]}, {"mismatch"})
        self.assertIn("FOREIGN_INN_DOCUMENT", [r["code"] for r in res["risks"]])
        digest = build_document_digest(D11 / "borrower_wrong_company.txt")
        prior = parse_bfo_document_deterministic(digest, res["target_inn"], target_periods=[2024])
        self.assertEqual(
            {(f.line_code, f.period, f.value) for f in prior},
            {
                ("2110", 2024, 850000),
                ("2400", 2024, 95000),
            },
        )

    def test_blank_pdf_pages_keep_their_physical_numbers(self) -> None:
        text = "\fИНН 7700000009\f\fКод За 2025 г.  За 2024 г.\nВыручка 2110  50 000   41 000\f"
        with (
            tempfile.TemporaryDirectory() as folder,
            patch(
                "creditlens.preprocess.shutil.which",
                return_value="pdftotext",
            ),
            patch("creditlens.preprocess.subprocess.run") as run,
        ):
            path = Path(folder) / "report.pdf"
            path.write_bytes(b"%PDF")
            run.return_value.stdout = text.encode("utf-8")
            digest = build_document_digest(path)
        self.assertEqual(digest["detected_company_inn"], "7700000009")
        self.assertEqual(digest["page_count"], 4)
        self.assertEqual([p["page"] for p in digest["relevant_pages"]], [2, 4])

    def test_metrics_verify_original_hash_and_url_even_when_page_matches(self) -> None:
        gt = json.loads((DATA / "validation/ground_truth.json").read_text(encoding="utf-8"))
        case = next(g for g in gt if g["dossier_id"] == D09.name)
        result = run_dossier_pipeline(D09, mode="deterministic")
        fact = next(
            f for f in result["document_facts"] if f["line_code"] == "2110" and f["period"] == 2025
        )
        for changes in (
            {"source_url": "local://unrelated.txt#page=4"},
            {"source_url": fact["source_url"].replace("#page=4", "#page=3")},
            {"sha256": "0" * 64},
            {"locator": "borrower_report.txt, стр. 3, строка 2110"},
            {"value": 41000, "value_rub": 41000000},  # правильная строка, другой год
            {"line_code": "9999"},
        ):
            with self.subTest(changes=changes):
                pred = {"document_facts": [{**fact, **changes}]}
                report = evaluate_dataset_runs([case], {D09.name: pred}, DATA / "dossiers")
                self.assertEqual(report["claim_verifiability"]["total_claims"], 1)
                self.assertEqual(report["claim_verifiability"]["verified_claims"], 0)
