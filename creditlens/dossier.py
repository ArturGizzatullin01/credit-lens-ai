"""Приём одного пользовательского досье. Валидационные данные здесь не используются."""
from __future__ import annotations

from datetime import date
from email import policy
from email.parser import BytesParser
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import parse_qsl

from creditlens.pipeline import run_dossier_pipeline

MAX_FILE = 12_000_000
MAX_BODY = MAX_FILE + 64_000
MODES = ("hybrid", "deterministic", "llm")


class InputError(ValueError):
    pass


def _text(data: bytes) -> str:
    try:
        value = data.decode("utf-8-sig").strip()
    except UnicodeError:
        raise InputError("Ожидается текст UTF-8.") from None
    if "\x00" in value:
        raise InputError("Файл содержит двоичные данные.")
    return value


def parse_form(content_type: str, raw: bytes) -> tuple[dict[str, str], str, bytes]:
    """Декодирует стандартную HTML-форму. Имя файла клиента на диск не переносится."""
    fields = {}
    suffix, data = "", b""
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
            if name == "file":
                if not part.get_filename() and not payload:
                    continue
                if suffix or not payload:
                    raise InputError("Загрузите один непустой документ.")
                suffix = Path(part.get_filename() or "").suffix.lower()
                if suffix not in (".pdf", ".txt"):
                    raise InputError("Допустимы только PDF и TXT.")
                data = payload
            else:
                pairs.append((name, _text(payload)))
    else:
        raise InputError("Неизвестный формат формы.")
    for name, value in pairs:
        if name not in ("inn", "year", "mode", "text", "check_pdf") or name in fields:
            raise InputError("Неизвестное или повторяющееся поле.")
        fields[name] = value.strip()
    return fields, suffix, data


def run_custom(fields: dict[str, str], suffix: str, data: bytes) -> dict:
    inn = fields.get("inn", "")
    year = fields.get("year", "")
    mode = fields.get("mode", "hybrid")
    text = fields.get("text", "")
    check_pdf = fields.get("check_pdf") == "1"
    if not re.fullmatch("[0-9]{10}", inn):
        raise InputError("Введите 10 цифр ИНН юридического лица.")
    if year and (not re.fullmatch("20[0-9]{2}", year) or int(year) > date.today().year):
        raise InputError("Укажите отчётный год с 2000 по текущий.")
    if mode not in MODES:
        raise InputError("Неизвестный режим извлечения.")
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
        if year:
            meta["target_year"] = year
        if suffix:
            filename = "borrower_custom" + suffix
            (directory / filename).write_bytes(data)
            meta.update(borrower_document=filename, borrower_document_url=f"local://upload/{filename}")
        (directory / "dossier_meta.json").write_text(json.dumps(meta), encoding="utf-8")
        return run_dossier_pipeline(
            directory, mode=mode if suffix or check_pdf else "deterministic",
            online_inn=inn, check_registry_pdf=check_pdf, cache_dir=None,
        )
