"""Проверки повторной сборки и сохранности опубликованных результатов."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from creditlens.web_ui import _render_metrics_banner
from scripts.build_validation_dataset import SOURCE_DIR, main


class ValidationDatasetTests(unittest.TestCase):
    def test_build_into_new_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            target = Path(tmp) / "copy"
            self.assertEqual(main(["--output-dir", str(target)]), 0)
            self.assertEqual(
                sorted(d.name for d in (target / "dossiers").iterdir()),
                sorted(d.name for d in SOURCE_DIR.iterdir() if d.is_dir() and d.name.startswith("d")),
            )
            labels = Path("validation/ground_truth.json")
            self.assertEqual(json.loads((target / labels).read_bytes()),
                             json.loads((SOURCE_DIR.parent / labels).read_bytes()))

    def test_build_refuses_existing_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(StringIO()):
            original = Path(tmp) / "dossiers" / "example.txt"
            original.parent.mkdir()
            original.write_bytes(b"keep")
            with self.assertRaises(SystemExit) as exc:
                main(["--output-dir", tmp])
            self.assertEqual(exc.exception.code, 2)
            self.assertEqual(original.read_bytes(), b"keep")

    def test_archived_metrics_load_without_local_runs(self) -> None:
        self.assertIn("83/83", _render_metrics_banner(cp3=False))
        self.assertIn("12 досье", _render_metrics_banner(cp3=True))
