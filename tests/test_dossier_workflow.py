"""Полный HTTP-сценарий с локальным сервером и изолированными провайдерами."""

import http.client
import json
import re
import shutil
import tempfile
import threading
import unittest
from http.server import HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlencode

from creditlens.contracts import SourceStatus
from creditlens.dossier import MAX_BODY, run_custom
from creditlens.ingest import fetch_company_online
from creditlens.web_ui import DOSSIERS_DIR, VALIDATION_DIR, CreditLensHandler

CEK = DOSSIERS_DIR / "d01_cek"
INN = "7714426397"
TEXT = """ИНН 7714426397
Единица измерения: тыс. руб.
Код строки   За 2025 год   За 2024 год
Выручка   2110   50 000   42 000
Чистая прибыль   2400   (1 250)   3 100
"""


def offline(*args, **kwargs):
    return [
        SourceStatus(source, "unavailable", "2026-12-24", last_error="Тайм-аут ФНС")
        for source in ("ГИР БО ФНС", "ЕГРЮЛ ФНС")
    ]


def registry(inn, folder, *, target_year, download_pdf):
    for name in ("girbo_card.json", "girbo_bfo.json", f"egrul_{inn}.pdf"):
        shutil.copyfile(CEK / name, folder / name)
    if download_pdf:
        shutil.copyfile(CEK / "cek_2025.pdf", folder / "girbo_2025.pdf")
    return [
        SourceStatus("ГИР БО ФНС", "found", "2026-12-24", artifact_path="girbo_bfo.json"),
        SourceStatus("ЕГРЮЛ ФНС", "found", "2026-12-24", artifact_path=f"egrul_{inn}.pdf"),
    ]


class WorkflowTest(unittest.TestCase):
    @patch("creditlens.ingest.save_pdf_checked", side_effect=TimeoutError("timeout"))
    @patch("creditlens.ingest.get_json_checked")
    def test_download_error_keeps_json(self, get, pdf):
        card = json.loads((CEK / "girbo_card.json").read_text())
        bfo = json.loads((CEK / "girbo_bfo.json").read_text())
        get.side_effect = [{"content": [card]}, card, bfo, TimeoutError()]
        with tempfile.TemporaryDirectory() as tmp:
            statuses = fetch_company_online(INN, Path(tmp))
            self.assertTrue((Path(tmp) / "girbo_bfo.json").exists())
            states = {st.source: st.state for st in statuses}
            self.assertEqual(states["ГИР БО ФНС"], "found")
            self.assertEqual(states["ГИР БО ФНС PDF 2025"], "unavailable")

    @patch("creditlens.pipeline.fetch_company_online", side_effect=offline)
    @patch("creditlens.llm_extract._post_json")
    def test_custom_model_response(self, post, fetch):
        reply = {
            "company_inn": INN,
            "unit": "тыс. руб.",
            "facts": [
                {"line_code": code, "period": year, "value": val, "page": 1}
                for code, values in [("2110", (50000, 42000)), ("2400", (-1250, 3100))]
                for year, val in zip((2025, 2024), values, strict=False)
            ],
        }
        post.return_value = {
            "message": {"content": json.dumps(reply)},
            "prompt_eval_count": 100,
            "eval_count": 40,
        }
        r = run_custom({"inn": INN, "year": "2025", "text": TEXT}, "", b"")
        self.assertEqual(r["telemetry"]["total_tokens"], 140)
        self.assertEqual(r["telemetry"]["llm_calls_live"], 1)
        self.assertFalse(r["telemetry"]["fallbacks"])
        self.assertEqual(r["counts"]["extracted"], 4)

    @patch("creditlens.pipeline.fetch_company_online", side_effect=offline)
    def test_no_fake_finances(self, fetch):
        result = run_custom({"inn": INN}, "", b"")
        self.assertEqual(result["review_status"], "accepted_with_escalations")
        self.assertFalse(result["document_facts"] or result["registry_facts"])
        self.assertIn("NO_FINANCIAL_DATA", result["credit_memo_markdown"])
        self.assertIn("Тайм-аут ФНС", result["credit_memo_markdown"])
        self.assertEqual(result["source_statuses"][0]["state"], "unavailable")
        self.assertFalse(fetch.call_args.args[1].exists())

    @patch("creditlens.llm_extract.call_llm_json", side_effect=AssertionError("unexpected network"))
    @patch("creditlens.pipeline.fetch_company_online", side_effect=registry)
    def test_registry_only_and_optional_pdf(self, fetch, llm):
        r = run_custom({"inn": INN}, "", b"")
        self.assertEqual(len(r["registry_facts"]), 8)
        self.assertEqual(r["counts"]["compared"], 0)
        self.assertFalse(fetch.call_args.kwargs["download_pdf"])
        self.assertTrue(r["profile"])
        r = run_custom({"inn": INN, "mode": "deterministic", "check_pdf": "1"}, "", b"")
        self.assertEqual(r["counts"]["matched"], 8)
        self.assertIn("одного источника", r["notes"][0])
        llm.assert_not_called()

    @patch("creditlens.pipeline.fetch_company_online", side_effect=offline)
    def test_document_trust(self, fetch):
        for inn, code in [
            (INN, None),
            ("", "UNVERIFIED_INN"),
            ("1122334455", "FOREIGN_INN_DOCUMENT"),
        ]:
            with self.subTest(inn=inn):
                r = run_custom(
                    {
                        "inn": INN,
                        "mode": "deterministic",
                        "year": "2025",
                        "text": TEXT.replace(INN, inn),
                    },
                    "",
                    b"",
                )
                self.assertEqual(len(r["document_facts"]), 4)
                self.assertEqual(fetch.call_args.kwargs["target_year"], "2025")
                self.assertEqual(any(x["code"] == "NET_LOSS" for x in r["risks"]), not code)
                if code:
                    self.assertIn(code, {x["code"] for x in r["escalations"]})

    @patch("creditlens.pipeline.fetch_company_online", side_effect=registry)
    def test_wrong_year_warns_without_comparing_different_periods(self, fetch):
        r = run_custom(
            {
                "inn": INN,
                "mode": "deterministic",
                "text": TEXT.replace("2025", "2021").replace("2024", "2020"),
            },
            "",
            b"",
        )
        self.assertEqual(r["counts"]["compared"], 0)
        self.assertIn("PERIOD_MISMATCH", r["credit_memo_markdown"])


class FormTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), CreditLensHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def request(self, path, body=None, **headers):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=15)
        try:
            conn.request("GET" if body is None else "POST", path, body, headers)
            response = conn.getresponse()
            return response.status, response.read().decode()
        finally:
            conn.close()

    @patch("creditlens.web_ui.run_dossier_pipeline")
    def test_start_page_has_empty_form_without_running_example(self, run):
        status, page = self.request("/")
        self.assertEqual(status, 200)
        run.assert_not_called()
        self.assertIn('action="/custom"', page)
        self.assertIn("Примеры и валидация", page)
        self.assertNotIn('id="overview"', page)
        self.assertNotIn("Запустить демо", page)
        self.assertEqual(self.request("/?dossier=missing")[0], 404)

    def test_demo_redirect_and_exit(self):
        with patch.object(CreditLensHandler, "demo", True):
            conn = http.client.HTTPConnection(*self.server.server_address, timeout=15)
            try:
                conn.request("GET", "/")
                response = conn.getresponse()
                self.assertEqual(response.status, 302)
                self.assertEqual(
                    response.getheader("Location"), "/?dossier=d06_stroyproekt&mode=hybrid"
                )
            finally:
                conn.close()
            self.assertIn('action="/custom"', self.request("/?new=1")[1])

    def upload(self, name, data, **fields):
        parts = [
            f'Content-Disposition: form-data; name="{key}"\r\n\r\n{value}'.encode()
            for key, value in {"inn": INN, **fields}.items()
        ]
        parts.append(
            f'Content-Disposition: form-data; name="file"; filename="{name}"\r\n\r\n'.encode()
            + data
        )
        body = b"".join(b"--case\r\n" + p + b"\r\n" for p in parts) + b"--case--\r\n"
        return self.request(
            "/custom", body, **{"Content-Type": "multipart/form-data; boundary=case"}
        )

    @patch("creditlens.pipeline.fetch_company_online", side_effect=registry)
    @patch("creditlens.llm_extract.call_llm_json", side_effect=ConnectionRefusedError())
    def test_pdf_hybrid_fallback_and_download(self, llm, fetch):
        with self.assertLogs("creditlens.llm_extract"):
            status, body = self.upload("отчёт.pdf", (CEK / "cek_2025.pdf").read_bytes())
        self.assertEqual(status, 200)
        self.assertIn("совпало 8", body)
        self.assertIn("Документ пользователя · запрос в ФНС · Модель и парсер", body)
        self.assertIn("Сервер модели недоступен", body)
        self.assertIn("deterministic_fallback", body)
        self.assertIn("ошибок 1", body)
        llm.assert_called_once()
        memo = unquote(re.search('href="data:text/markdown;charset=utf-8,([^"]+)"', body)[1])
        self.assertIn(INN, memo)
        self.assertIn("ГИР БО ФНС", memo)
        self.assertIn("Статус контролёра", memo)
        self.assertFalse(fetch.call_args.args[1].exists())

    @patch("creditlens.pipeline.fetch_company_online", side_effect=offline)
    def test_text_formats_and_scan(self, fetch):
        status, body = self.upload("fragment.txt", TEXT.encode(), mode="deterministic")
        self.assertEqual(status, 200)
        self.assertIn("NET_LOSS", body)
        self.assertIn("Тайм-аут ФНС", body)
        self.assertIn("accepted_with_escalations", body)
        status, body = self.request(
            "/custom",
            urlencode({"inn": INN, "text": TEXT, "mode": "deterministic"}),
            **{"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 200)
        self.assertIn("NET_LOSS", body)
        scan = next((DOSSIERS_DIR / "d12_synth_scan_no_ocr").glob("borrower*.pdf"))
        status, body = self.upload("scan.pdf", scan.read_bytes())
        self.assertEqual(status, 200)
        self.assertIn("OCR_REQUIRED", body)

    @patch("creditlens.pipeline.fetch_company_online", side_effect=registry)
    def test_original_hint_and_origin(self, fetch):
        text = """=== СТРАНИЦА 1 ===
ИНН 7714426397
Единица измерения: тыс. руб.
=== СТРАНИЦА 6 ===
Код За 2025 г. За 2024 г.
Выручка 2110  337 759   365 255
Чистая прибыль (убыток) 2400  (13 333)   15 911"""
        body = urlencode({"inn": INN, "text": text, "mode": "deterministic"})
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        self.assertEqual(self.request("/custom", body, Origin="null", **headers)[0], 403)
        fetch.assert_not_called()
        host, port = self.server.server_address
        origin = f"http://{host}:{port}"
        status, page = self.request("/custom", body, Origin=origin, **headers)
        self.assertEqual(status, 200)
        self.assertIn("совпало 4", page)
        self.assertEqual(page.count('href="#page=6"'), 4)
        self.assertIn('id="page=6"', page)

    @patch("creditlens.pipeline.fetch_company_online")
    def test_rejected_before_fetch(self, fetch):
        for fields in (
            {"inn": "xxx"},
            {"year": "23"},
            {"mode": "invalid"},
            {"text": TEXT},
            {"check_pdf": "1"},
        ):
            self.assertEqual(self.upload("t.txt", TEXT.encode(), **fields)[0], 400)
        for name, data in [
            ("t.pdf", b"txt"),
            ("x.jpg", b"jpg"),
            ("a.txt", b"\xff"),
            ("b.txt", b""),
        ]:
            self.assertEqual(self.upload(name, data)[0], 400)
        self.assertEqual(
            self.request("/custom", b"", **{"Content-Length": str(MAX_BODY + 1)})[0], 413
        )
        fetch.assert_not_called()

    @patch.object(CreditLensHandler, "cache_dir", VALIDATION_DIR / "checkpoint3" / "llm_cache")
    def test_cp3_demo_stays_selected_when_custom_form_fails(self):
        status, page = self.upload("t.txt", TEXT.encode(), inn="xxx")
        self.assertEqual(status, 400)
        self.assertIn("ЧП3 · ", page)

        status, page = self.request("/custom", b"", **{"Content-Length": str(MAX_BODY + 1)})
        self.assertEqual(status, 413)
        self.assertIn("ЧП3 · ", page)

        with (
            patch("creditlens.web_ui.run_custom", side_effect=RuntimeError),
            self.assertLogs("creditlens.web_ui"),
        ):
            status, page = self.upload("t.txt", TEXT.encode())
        self.assertEqual(status, 500)
        self.assertIn("ЧП3 · ", page)

    @patch("urllib.request.urlopen", side_effect=AssertionError("network forbidden"))
    def test_all_offline_cases(self, network):
        cases = sorted(DOSSIERS_DIR.glob("d*/dossier_meta.json"))
        self.assertEqual(len(cases), 12)
        for case in cases:
            for mode in ("hybrid", "llm", "deterministic"):
                with self.subTest(case=case.parent.name, mode=mode):
                    status, body = self.request(f"/?dossier={case.parent.name}&mode={mode}")
                    self.assertEqual(status, 200)
                    self.assertIn("Скачать Markdown", body)
                    self.assertNotIn("отсутствует в кэше", body)
                    if "synth" in case.parent.name:
                        self.assertIn("Синтетическое демонстрационное досье", body)
        network.assert_not_called()
