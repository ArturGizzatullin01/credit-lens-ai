"""Офлайн-проверки дополнительного OCR и режима без кэша."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from creditlens.ocr import _layout, transcribe
from creditlens.preprocess import build_document_digest, parse_bfo_document_deterministic
from scripts.run_validation import run_benchmark


def word(index: int, left: int, width: int, text: str) -> str:
    return f"5\t1\t1\t1\t1\t{index}\t{left}\t10\t{width}\t26\t90\t{text}"


class OcrAndValidationTests(unittest.TestCase):
    def test_spacing_keeps_groups_and_columns(self) -> None:
        tsv = "\n".join(
            [
                word(1, 467, 74, "1300"),
                word(2, 578, 103, "14000"),
                word(3, 717, 27, "11"),
                word(4, 762, 56, "500"),
            ]
        )
        self.assertEqual(_layout(tsv), "1300   14000   11 500")
        with tempfile.TemporaryDirectory() as folder:
            doc = Path(folder) / "ocr.txt"
            header = "ИНН 7700000009\nКод За 2025 г. За 2024 г.\nКапитал "
            doc.write_text(header + _layout(tsv), encoding="utf-8")
            facts = parse_bfo_document_deterministic(build_document_digest(doc), "7700000009")
            self.assertEqual([f.value for f in facts], [14000, 11500])
            doc.write_text(header + "1300 14000 11 500", encoding="utf-8")
            self.assertEqual(
                parse_bfo_document_deterministic(build_document_digest(doc), "7700000009"), []
            )

    def test_physical_pages_and_refusals(self) -> None:
        data = ["Pages: 3", "", word(1, 0, 40, "ИНН"), "", "", "", word(1, 0, 40, "Баланс")]
        with patch("creditlens.ocr._read", side_effect=data):
            text = transcribe(Path(__file__))
            self.assertIn("=== СТРАНИЦА 3 ===\nБаланс", text)
        for data in (
            ["Pages: 16"],
            ["Pages: 1", "", ""],
            ["Pages: 1", "", word(1, 0, 40, "page=4")],
        ):
            with patch("creditlens.ocr._read", side_effect=data), self.assertRaises(ValueError):
                transcribe(Path(__file__))

    def test_fresh_never_reuses_cache(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with patch(
                "scripts.run_validation.run_dossier_pipeline", side_effect=RuntimeError("stop")
            ) as run:
                with self.assertRaisesRegex(RuntimeError, "stop"):
                    run_benchmark(("llm",), fresh=True, output_dir=Path(folder))
                self.assertIsNone(run.call_args.kwargs["cache_dir"])
            with self.assertRaises(ValueError):
                run_benchmark(cache_only=True, fresh=True, output_dir=Path(folder))
