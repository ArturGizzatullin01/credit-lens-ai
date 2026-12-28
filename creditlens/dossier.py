"""Приём одного пользовательского досье. Валидационные данные здесь не используются."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import date
from email import policy
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qsl

from creditlens.contracts import court_paragraphs
from creditlens.pipeline import run_dossier_pipeline
from creditlens.preprocess import build_document_digest, extract_pdf_pages

MAX_FILE = 12_000_000
MAX_BODY = MAX_FILE + 64_000
MODES = ("hybrid", "deterministic", "llm")
MAX_ACT = 120_000
FORM_FIELDS = {"inn", "year", "mode", "text", "check_pdf", "court_text", "company", "case_number"}
EXAMPLE = Path(__file__).resolve().parents[1] / "data/dossiers/d09_synth_discrepancy"


class InputError(ValueError):
    pass


def recheck_example(text: str) -> dict:
    """Доступны только вымышленная компания и её локальная выгрузка, без запросов к ФНС и модели."""
    if not text.strip() or len(text) > 20_000 or "\x00" in text:
        raise InputError("Введите отчётность до 20 000 символов.")
    with TemporaryDirectory(prefix="creditlens_example_") as tmp:
        directory = Path(tmp)
        for name in ("girbo_bfo.json", "girbo_card.json"):
            shutil.copyfile(EXAMPLE / name, directory / name)
        meta = json.loads((EXAMPLE / "dossier_meta.json").read_bytes())
        meta.update(
            dossier_id="d09_copy", borrower_document_url="local://d09_copy/borrower_report.txt"
        )
        (directory / "dossier_meta.json").write_text(json.dumps(meta), encoding="utf-8")
        doc = directory / "borrower_report.txt"
        doc.write_text(text, encoding="utf-8")
        try:
            pages = build_document_digest(doc)["relevant_pages"]
        except ValueError as exc:
            raise InputError("Проверьте номера страниц в копии отчёта.") from exc
        result = run_dossier_pipeline(directory, mode="deterministic", allow_cache_only=True)
        return dict(result, pages=pages, edited_text=text)


def _text(data: bytes) -> str:
    try:
        value = data.decode("utf-8-sig").strip()
    except UnicodeError:
        raise InputError("Ожидается текст UTF-8.") from None
    if "\x00" in value:
        raise InputError("Файл содержит двоичные данные.")
    return value


def _act_file(suffix: str, data: bytes) -> str:
    if len(data) > MAX_FILE:
        raise InputError("Размер файла превышает 12 МБ.")
    if suffix == ".txt":
        text = _text(data)
    elif suffix == ".pdf" and data.startswith(b"%PDF-"):
        with TemporaryDirectory(prefix="creditlens_court_") as tmp:
            path = Path(tmp) / "decision.pdf"
            path.write_bytes(data)
            try:
                pages = extract_pdf_pages(path, max_pages=101)
            except (subprocess.SubprocessError, OSError, RuntimeError) as exc:
                raise InputError(
                    "Не удалось прочитать PDF. Проверьте pdftotext или вставьте текст."
                ) from exc
        if len(pages) > 100:
            raise InputError("В PDF более 100 страниц. Загрузите один акт в TXT.")
        if any(not page.strip() for page in pages):
            raise InputError(
                "В PDF есть страницы без текста. Проверьте полноту акта и загрузите TXT."
            )
        text = "\n".join(pages).strip()
    else:
        raise InputError("Для решения нужен текстовый PDF или TXT в UTF-8.")
    if not text:
        raise InputError("В файле нет текста решения. Загрузите TXT или вставьте текст.")
    return text


def parse_form(content_type: str, raw: bytes) -> tuple[dict[str, str], str, bytes]:
    """Декодирует стандартную HTML-форму. Имя файла клиента на диск не переносится."""
    fields = {}
    suffix, data = "", b""
    court_file = None
    kind = content_type.partition(";")[0].strip().lower()
    if kind == "application/x-www-form-urlencoded":
        try:
            pairs = parse_qsl(_text(raw), max_num_fields=10, errors="strict")
        except ValueError:
            raise InputError("Не удалось прочитать поля формы.") from None
    elif kind == "multipart/form-data":
        if "\r" in content_type or "\n" in content_type:
            raise InputError("Некорректный заголовок формы.")
        message = BytesParser(policy=policy.default).parsebytes(
            b"Content-Type: " + content_type.encode("latin-1") + b"\r\n\r\n" + raw
        )
        if message.defects or not message.is_multipart():
            raise InputError("Повреждённая или неполная форма.")
        pairs = []
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if part.is_multipart() or part.defects or part.get("Content-Transfer-Encoding"):
                raise InputError("Не поддерживается вложенная или кодированная форма.")
            payload = part.get_payload(decode=True) or b""
            if name in ("file", "court_file"):
                if not part.get_filename() and not payload:
                    continue
                if (suffix if name == "file" else court_file) or not payload:
                    raise InputError("Загрузите один непустой документ.")
                ext = Path(part.get_filename() or "").suffix.lower()
                if ext not in (".pdf", ".txt"):
                    raise InputError("Допустимы только PDF и TXT.")
                if name == "file":
                    suffix, data = ext, payload
                else:
                    court_file = (ext, payload)
            else:
                pairs.append((name, _text(payload)))
    else:
        raise InputError("Неизвестный формат формы.")
    for name, value in pairs:
        if name not in FORM_FIELDS or name in fields:
            raise InputError("Неизвестное или повторяющееся поле.")
        fields[name] = value.strip()
    if court_file:
        if fields.get("court_text"):
            raise InputError("Выберите файл судебного акта или вставьте его текст.")
        fields["court_text"] = _act_file(*court_file)
    return fields, suffix, data


def _court_input(fields, court_only):
    text = fields.get("court_text", "").strip()
    number = fields.get("case_number", "").strip()
    company = fields.get("company", "").strip()
    if not text:
        if court_only or number or company:
            raise InputError("Приложите решение суда или вставьте текст.")
        return None
    if not re.fullmatch(r"[\w «»\"'.,()&+\-–—№/]{2,180}", company) or not re.search(r"\w", company):
        raise InputError("Укажите название проверяемой компании как в судебном акте.")
    if len(text) > MAX_ACT or "\x00" in text:
        raise InputError("Ожидается текст одного решения до 120 000 символов.")
    if not number:
        match = re.search(r"\b[АA]\d{1,3}[-–]\d+/\d{2,4}\b", text, re.I)
        number = match[0] if match else "Без номера"
    if not re.fullmatch(r"[\w. /№–—-]{1,60}", number):
        raise InputError("Проверьте номер дела.")
    try:
        lines = court_paragraphs({"text": text})
    except ValueError as exc:
        raise InputError(
            "Проверьте нумерацию абзацев решения или уберите номера в квадратных скобках."
        ) from exc
    if not lines or not re.search(r"суд|иск|ответчик|взыск|решил|требован", text, re.I):
        raise InputError("Не найден текст судебного решения. Проверьте файл.")
    return {
        "case_number": number,
        "text": text,
        "instance": "Предоставленный акт",
        "source_id": "decision.txt",
        "source_url": "local://upload/decision.txt",
    }


def run_custom(
    fields: dict[str, str], suffix: str, data: bytes, *, court_only: bool = False
) -> dict:
    inn = fields.get("inn", "")
    year = fields.get("year", "")
    mode = fields.get("mode", "deterministic" if court_only else "hybrid")
    text = fields.get("text", "")
    check_pdf = fields.get("check_pdf") == "1"
    if not re.fullmatch("[0-9]{10}", inn):
        raise InputError("Введите 10 цифр ИНН юридического лица.")
    if year and (not re.fullmatch("20[0-9]{2}", year) or int(year) > date.today().year):
        raise InputError("Укажите отчётный год с 2000 по текущий.")
    if mode not in MODES:
        raise InputError("Неизвестный режим извлечения.")
    if court_only and (text or suffix or check_pdf or year):
        raise InputError("Для отдельного разбора приложите только решение суда.")
    act = _court_input(fields, court_only)
    if sum(map(bool, (text, suffix, check_pdf))) > 1:
        raise InputError("Выберите один источник документа — файл, текст или PDF ГИР БО.")
    if text:
        suffix, data = ".txt", text.encode()
    if len(data) > MAX_FILE:
        raise InputError("Размер документа превышает 12 МБ.")
    if suffix == ".pdf" and not data.startswith(b"%PDF-"):
        raise InputError("Файл не является PDF.")
    if suffix == ".txt" and not _text(data):
        raise InputError("Текстовый документ пуст.")
    if suffix not in ("", ".pdf", ".txt"):
        raise InputError("Формат файла не поддерживается.")
    with TemporaryDirectory(prefix="creditlens_") as tmp:
        directory = Path(tmp)
        meta = {"dossier_id": "custom_upload", "target_inn": inn}
        if act:
            meta["company_name"] = fields["company"].strip()
            (directory / "court_cases.json").write_text(
                json.dumps([act], ensure_ascii=False), encoding="utf-8"
            )
        if year:
            meta["target_year"] = year
        if suffix:
            filename = "borrower_custom" + suffix
            (directory / filename).write_bytes(data)
            meta.update(
                borrower_document=filename, borrower_document_url=f"local://upload/{filename}"
            )
        (directory / "dossier_meta.json").write_text(json.dumps(meta), encoding="utf-8")
        result = run_dossier_pipeline(
            directory,
            mode=mode if suffix or check_pdf or act else "deterministic",
            online_inn=None if court_only else inn,
            check_registry_pdf=check_pdf,
            cache_dir=None,
        )
        if act:
            result["uploaded_acts"] = {act["case_number"]: act["text"]}
        return result
