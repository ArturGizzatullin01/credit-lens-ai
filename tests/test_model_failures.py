import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from creditlens.pipeline import run_dossier_pipeline

CASE = Path(__file__).resolve().parents[1] / "data/dossiers/d09_synth_discrepancy"


class ModelFailureTest(unittest.TestCase):
    def test_timeout_without_network_retry(self):
        for mode in ("hybrid", "llm"):
            with (
                self.subTest(mode=mode),
                patch(
                    "creditlens.llm_extract.call_llm_json", side_effect=TimeoutError("secret")
                ) as call,
            ):
                with self.assertLogs("creditlens.llm_extract") as logs:
                    r = run_dossier_pipeline(CASE, mode=mode)
                call.assert_called_once()
                self.assertNotIn("secret", str(logs.output) + str(r))
                tel = r["telemetry"]
                self.assertEqual(tel["llm_calls_failed"], 1)
                self.assertEqual(tel["calls"][0]["error_type"], "timeout")
                self.assertIsNone(tel["total_tokens"])
                self.assertTrue(r["registry_facts"])
                self.assertEqual(bool(r["document_facts"]), mode == "hybrid")
                self.assertEqual(bool(tel["fallbacks"]), mode == "hybrid")
                if mode == "llm":
                    self.assertTrue(r["escalations"])

    @patch("creditlens.llm_extract.call_llm_json", side_effect=ValueError("bad response"))
    def test_invalid_reply_bounded(self, call):
        with self.assertLogs("creditlens.llm_extract"):
            r = run_dossier_pipeline(CASE, mode="hybrid")
        self.assertEqual(call.call_count, 2)
        self.assertEqual(r["telemetry"]["llm_calls_failed"], 2)
        self.assertTrue(r["document_facts"])

    @patch("creditlens.llm_extract.call_llm_json")
    def test_cache_miss_is_not_network_failure(self, call):
        with tempfile.TemporaryDirectory() as tmp:
            r = run_dossier_pipeline(
                CASE, mode="hybrid", cache_dir=Path(tmp), allow_cache_only=True
            )
        call.assert_not_called()
        self.assertEqual(r["telemetry"]["llm_calls"], 0)
        self.assertEqual(r["telemetry"]["cache_errors"], ["cache_miss"])
        self.assertTrue(r["document_facts"])
