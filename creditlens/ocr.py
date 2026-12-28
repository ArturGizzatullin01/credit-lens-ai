"""Локальная расшифровка растрового PDF для проверки аналитиком до загрузки в CreditLens."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import tempfile
from pathlib import Path

from creditlens.preprocess import _TEXT_PAGE


def _layout(tsv: str) -> str:
    """Сохранить широкие пробелы между колонками, не сливая разряды и ячейки."""
    lines: list[str] = []
    previous = None
    right = 0
    for row in tsv.splitlines():
        fields = row.split("\t", 11)
        if len(fields) != 12 or fields[0] != "5" or not fields[-1].strip():
            continue
        key = fields[1:5]
        left, _, width, height = map(int, fields[6:10])
        if key != previous:
            lines.append("")
        else:
            lines[-1] += "   " if left - right >= height else " "
        lines[-1] += fields[-1].strip()
        previous, right = key, left + width
    return "\n".join(lines)


def _read(args: list[str]) -> str:
    result = subprocess.run(
        args,
        check=True,
        capture_output=True,
        timeout=90,
        env={**os.environ, "LC_ALL": "C", "OMP_THREAD_LIMIT": "1"},
    )
    return result.stdout.decode("utf-8")


def transcribe(pdf: Path) -> str:
    """Вернуть TXT с физическими страницами, включая пустые. Ничего не брать из реестра."""
    source = str(pdf.resolve(strict=True))
    info = _read(["pdfinfo", source])
    match = re.search(r"^Pages:\s+(\d+)", info, re.M)
    if not match or not 1 <= int(match[1]) <= 15:
        raise ValueError("Поддерживаются PDF от 1 до 15 страниц.")
    pages = []
    with tempfile.TemporaryDirectory(prefix="creditlens_ocr_") as folder:
        prefix = str(Path(folder) / "sheet")
        for number in range(1, int(match[1]) + 1):
            _read(
                [
                    "pdftoppm",
                    "-scale-to",
                    "3000",
                    "-f",
                    str(number),
                    "-l",
                    str(number),
                    "-singlefile",
                    "-png",
                    source,
                    prefix,
                ]
            )
            text = _layout(
                _read(
                    [
                        "tesseract",
                        prefix + ".png",
                        "stdout",
                        "-l",
                        "rus",
                        "--psm",
                        "6",
                        "-c",
                        "tessedit_create_tsv=1",
                    ]
                )
            )
            if _TEXT_PAGE.search(text):
                raise ValueError(
                    "Распознан внутренний маркер страницы. Проверьте нумерацию вручную."
                )
            pages.append(text)
    if not any(pages):
        raise ValueError("Текст не распознан. Запросите читаемый оригинал.")
    return "\n\n".join(f"=== СТРАНИЦА {n} ===\n{t}" for n, t in enumerate(pages, 1)) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        text = transcribe(args.pdf)
        with args.output.open("x", encoding="utf-8") as file:
            file.write(text)
    except FileExistsError:
        parser.error("Выберите новый файл TXT. Существующий файл сохранён.")
    except (OSError, subprocess.SubprocessError):
        parser.error("Проверьте доступ к файлам, PDF, Poppler и Tesseract с языком rus.")
    except ValueError as exc:
        parser.error(str(exc))
    print("Черновик OCR готов. Сверьте ИНН, страницы, годы, единицы и суммы с PDF перед вводом.")


if __name__ == "__main__":
    main()
