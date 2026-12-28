"""Сборка 12 досье и ground_truth.json в новом каталоге.

Для d01–d08 используются сохранённые выгрузки компаний, страницы и контрольные значения.
Четыре учебных досье проверяют разные ошибки и ограничения обработки.

- d09 содержит расхождения в выручке и прибыли.
- d10 проверяет перевод миллионов в тысячи рублей, пропуск показателя и взыскание с заёмщика.
- d11 содержит отчёт с чужим ИНН.
- d12 имитирует PDF без текстового слоя.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from creditlens.contracts import strict_json

REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIR = REPO_ROOT / "data" / "dossiers"


def _make_minimal_scan_pdf(path: Path) -> None:
    """Создаёт валидный одностраничный PDF без текстового слоя (имитация растрового скана)."""
    # Минимальный валидный PDF 1.4 с пустым графическим потоком (прямоугольник-заглушка растра), без
    # операторов BT/ET
    stream = b"0.92 0.92 0.92 rg 40 40 515 762 re f\n"
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b">>\nendobj\n",
        b"4 0 obj\n<< /Length %d >>\nstream\n%sendstream\nendobj\n" % (len(stream), stream),
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    path.write_bytes(bytes(buf))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=REPO_ROOT / "data" / "rebuild",
        help="Новая папка для копии досье и расчётной разметки",
    )
    out = parser.parse_args(argv).output_dir.resolve()
    if out.is_relative_to(SOURCE_DIR.resolve()):
        parser.error("Нельзя записывать результаты внутрь исходных досье.")
    try:
        out.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        parser.error("Папка уже существует. Выберите новую папку через --output-dir.")
    dossiers_dir = out / "dossiers"
    val_dir = out / "validation"
    dossiers_dir.mkdir()
    val_dir.mkdir()

    real_specs = [
        (
            "d01_cek",
            "7714426397",
            "2025",
            "CP1",
            "Реальный PDF компании ЦЭК + ЕГРЮЛ + ГИР БО + суд (3-е лицо, ИНН скрыт)",
        ),
        (
            "d02_audit_garant",
            "3812006989",
            "2025",
            "FETCH",
            "Реальная компания (аудит), выход из убытка в прибыль",
        ),
        (
            "d03_nk_eng",
            "1651077855",
            "2025",
            "FETCH",
            "Реальная крупная инжиниринговая компания (выручка > 855 млн ₽)",
        ),
        (
            "d04_rt_logistics",
            "7727739580",
            "2025",
            "FETCH",
            "Реальная логистическая компания (выручка 2.86 млрд ₽)",
        ),
        (
            "d05_elektroset",
            "2501005797",
            "2025",
            "FETCH",
            "Реальная компания с падением выручки до 0 и чистым убытком",
        ),
        (
            "d06_stroyproekt",
            "7805212917",
            "2025",
            "FETCH",
            "Реальная проектная компания со снижением выручки > 39% г/г",
        ),
        (
            "d07_agroprom",
            "6382059501",
            "2025",
            "FETCH",
            "Реальная агрокомпания с ростом выручки и чистой прибыли",
        ),
        (
            "d08_farma_2024",
            "5032211229",
            "2024",
            "FETCH",
            "Реальная компания с последним доступным отчётом за 2024 год",
        ),
    ]

    ground_truth: list[dict[str, Any]] = []
    target_codes = ("2110", "2400", "1600", "1300")

    for did, inn, yr, origin, desc in real_specs:
        ddir = dossiers_dir / did
        ddir.mkdir(parents=True, exist_ok=True)
        src = SOURCE_DIR / did

        shutil.copy2(src / "girbo_card.json", ddir / "girbo_card.json")
        shutil.copy2(src / "girbo_bfo.json", ddir / "girbo_bfo.json")
        shutil.copy2(src / f"egrul_{inn}.pdf", ddir / f"egrul_{inn}.pdf")

        if origin == "CP1":
            shutil.copy2(src / "cek_2025.pdf", ddir / "cek_2025.pdf")
            doc_name = "cek_2025.pdf"
            doc_url = "https://celscom.ru/doc/12/a/buhgalterskaya-otchetnost-za-2025"
            # Добавляем реальный судебный кейс А40-122335/2024 из ЧП1
            court_acts = [
                {
                    "case_number": "А40-122335/2024",
                    "instance": "первая инстанция",
                    "source_id": "sudact_A40-122335-2024.txt",
                    "source_url": "https://sudact.ru/arbitral/doc/KPrACeI7wRrT/",
                    "text": (
                        "АРБИТРАЖНЫЙ СУД ГОРОДА МОСКВЫ. РЕШЕНИЕ по делу № А40-122335/2024.\n"
                        "Истец: АО «Мосэнергосбыт».\n"
                        "Ответчик: ООО «Московская инженерная группа».\n"
                        "Третьи лица, не заявляющие самостоятельных требований: ООО «Центральная "
                        'электросетевая компания» (ООО "ЦЭК").\n'
                        "(ИНН участников в публичной копии скрыты).\n"
                        "РЕШИЛ: Взыскать с ООО «Московская инженерная группа» в пользу АО "
                        "«Мосэнергосбыт» "
                        "основной долг в размере 4 804 989,54 руб., а также расходы по уплате "
                        "госпошлины."
                    ),
                }
            ]
            (ddir / "court_cases.json").write_text(
                json.dumps(court_acts, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        else:
            doc_name = f"girbo_{yr}.pdf"
            shutil.copy2(src / doc_name, ddir / doc_name)
            card_tmp = strict_json((ddir / "girbo_card.json").read_text(encoding="utf-8"))
            doc_url = f"https://bo.nalog.gov.ru/organizations-card/{card_tmp['id']}"

        card = strict_json((ddir / "girbo_card.json").read_text(encoding="utf-8"))
        cname = card.get("shortName") or card.get("fullName")
        periods = [int(yr), int(yr) - 1]
        meta = {
            "dossier_id": did,
            "target_inn": inn,
            "company_name": cname,
            "target_year": yr,
            "target_periods": periods,
            "borrower_document": doc_name,
            "borrower_document_url": doc_url,
            "scenario_short": desc,
            "is_synthetic": False,
        }
        (ddir / "dossier_meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # Эталоны не должны меняться вместе с парсером, сверкой или правилами риска.
        validation = SOURCE_DIR.parent / "validation"
        control = strict_json((validation / "real_controls.json").read_bytes())[did]
        source = validation / "checkpoint3" / "sources" / f"{did[:3]}-{yr}.json"
        values = strict_json(source.read_bytes())["values_thousand_rub"]
        exp_doc = []
        expected_pairs = []
        for code, page in zip(target_codes, control["pages"], strict=True):
            for column, year in zip(("current", "previous"), periods, strict=True):
                exp_doc.append(
                    {
                        "line_code": code,
                        "period": year,
                        "expected_value_rub": int(values[column + code] * 1000),
                        "expected_identity_status": "verified",
                        "expected_page": page,
                        "is_key_metric": code in ("2110", "2400", "1600"),
                    }
                )
                expected_pairs.append(
                    dict(line_code=code, period=year, status="match", delta_rub=0)
                )
        for code in ("1300", "1600"):
            expected_pairs.append(
                dict(line_code=code, period=int(yr) - 2, status="not_comparable", delta_rub=None)
            )
        exp_courts = []
        if origin == "CP1":
            exp_courts.append(
                {
                    "case_number": "А40-122335/2024",
                    "company_role": "third_party",
                    "awarded_against_target_rub": 0.0,
                    "identity_status": "unverified",
                }
            )
        ground_truth.append(
            {
                "dossier_id": did,
                "target_inn": inn,
                "company_name": cname,
                "is_synthetic": False,
                "is_scan_without_text": False,
                "scenario": desc,
                "expected_document_facts": exp_doc,
                "expected_reconciliation": expected_pairs,
                "expected_risk_codes": control["risks"],
                "critical_risk_codes": control["critical"],
                "expected_court_facts": exp_courts,
                "required_memo_substrings": [inn, "2110", "2400", "1600"],
            }
        )

    # --- СИНТЕТИЧЕСКИЕ СТРЕСС-ДОСЬЕ (d09..d12) ---

    # d09: Расхождение выручки и чистой прибыли (50 000 тыс. ₽ vs 48 000 тыс. ₽ = +2 млн ₽)
    d09 = dossiers_dir / "d09_synth_discrepancy"
    d09.mkdir(parents=True, exist_ok=True)
    inn09 = "7700000009"
    card09 = {
        "id": 9000009,
        "inn": inn09,
        "ogrn": "1207700000090",
        "shortName": 'ООО "ТЕХНОТРЕЙД-СИНТЕЗ"',
        "fullName": 'ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "ТЕХНОТРЕЙД-СИНТЕЗ"',
        "active": True,
        "registrationDate": "2020-05-14",
        "region": "МОСКВА",
        "authorizedCapital": 100000,
        "okved2": {"id": "46.51", "name": "Торговля оптовая компьютерами и ПО"},
    }
    bfo09 = [
        {
            "id": 901,
            "period": "2025",
            "publishedCorrectionNumber": 0,
            "organizationInfo": {"inn": inn09, "fullName": card09["shortName"]},
            "typeCorrections": [
                {
                    "type": 12,
                    "correction": {
                        "id": 90101,
                        "correctionVersion": 0,
                        "bfoOrganizationInfo": {"inn": inn09},
                        "balance": {
                            "okud": "0710001",
                            "current1600": 42000.0,
                            "previous1600": 38000.0,
                            "current1300": 14000.0,
                            "previous1300": 11500.0,
                        },
                        "financialResult": {
                            "okud": "0710002",
                            "current2110": 48000.0,  # 48 млн руб. в ГИР БО!
                            "previous2110": 41000.0,
                            "current2400": 2500.0,  # 2.5 млн руб. в ГИР БО
                            "previous2400": 1900.0,
                        },
                    },
                }
            ],
        }
    ]
    doc09_txt = (
        "=== СТРАНИЦА 1 ===\n"
        'Бухгалтерская (финансовая) отчетность ООО "ТЕХНОТРЕЙД-СИНТЕЗ"\n'
        f"ИНН {inn09}\n"
        "Единица измерения: тыс. руб.\n"
        'Наименование аудиторской организации: ООО "ФинАудит"\n'
        "ИНН 7799887766\n\n"
        "=== СТРАНИЦА 2 ===\n"
        "Бухгалтерский баланс\n"
        "Наименование показателя   Код строки   На 31 декабря 2025 г.   На 31 декабря 2024 г.\n"
        "Капитал и резервы   1300   14 000   11 500\n"
        "БАЛАНС (актив)   1600   42 000   38 000\n\n"
        "=== СТРАНИЦА 4 ===\n"
        "Отчет о финансовых результатах\n"
        "Наименование показателя   Код строки   За 2025 г.   За 2024 г.\n"
        "Выручка   2110   50 000   41 000\n"
        "Чистая прибыль (убыток)   2400   4 100   1 900\n"
    )
    (d09 / "girbo_card.json").write_text(
        json.dumps(card09, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (d09 / "girbo_bfo.json").write_text(
        json.dumps(bfo09, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (d09 / "borrower_report.txt").write_text(doc09_txt, encoding="utf-8")
    (d09 / "dossier_meta.json").write_text(
        json.dumps(
            {
                "dossier_id": "d09_synth_discrepancy",
                "target_inn": inn09,
                "company_name": card09["shortName"],
                "target_year": "2025",
                "target_periods": [2025, 2024],
                "borrower_document": "borrower_report.txt",
                "borrower_document_url": "local://d09_synth_discrepancy/borrower_report.txt",
                "scenario_short": (
                    "Синтетика: расхождение с ГИР БО (50 000 тыс. ₽ vs 48 млн ₽) + ИНН аудитора "
                    "на стр. 1"
                ),
                "is_synthetic": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    ground_truth.append(
        {
            "dossier_id": "d09_synth_discrepancy",
            "target_inn": inn09,
            "company_name": card09["shortName"],
            "is_synthetic": True,
            "is_scan_without_text": False,
            "scenario": "Расхождение 2110 (+2 млн ₽) и 2400 (+1.6 млн ₽) за 2025 г. против ГИР БО",
            "expected_document_facts": [
                {
                    "line_code": "2110",
                    "period": 2025,
                    "expected_value_rub": 50_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 4,
                    "is_key_metric": True,
                },
                {
                    "line_code": "2110",
                    "period": 2024,
                    "expected_value_rub": 41_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 4,
                    "is_key_metric": True,
                },
                {
                    "line_code": "2400",
                    "period": 2025,
                    "expected_value_rub": 4_100_000,
                    "expected_identity_status": "verified",
                    "expected_page": 4,
                    "is_key_metric": True,
                },
                {
                    "line_code": "2400",
                    "period": 2024,
                    "expected_value_rub": 1_900_000,
                    "expected_identity_status": "verified",
                    "expected_page": 4,
                    "is_key_metric": True,
                },
                {
                    "line_code": "1600",
                    "period": 2025,
                    "expected_value_rub": 42_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 2,
                    "is_key_metric": True,
                },
                {
                    "line_code": "1600",
                    "period": 2024,
                    "expected_value_rub": 38_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 2,
                    "is_key_metric": True,
                },
                {
                    "line_code": "1300",
                    "period": 2025,
                    "expected_value_rub": 14_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 2,
                    "is_key_metric": False,
                },
                {
                    "line_code": "1300",
                    "period": 2024,
                    "expected_value_rub": 11_500_000,
                    "expected_identity_status": "verified",
                    "expected_page": 2,
                    "is_key_metric": False,
                },
            ],
            "expected_reconciliation": [
                {"line_code": "2110", "period": 2025, "status": "mismatch", "delta_rub": 2_000_000},
                {"line_code": "2400", "period": 2025, "status": "mismatch", "delta_rub": 1_600_000},
            ],
            "expected_risk_codes": ["DATA_DISCREPANCY"],
            "critical_risk_codes": ["DATA_DISCREPANCY"],
            "expected_court_facts": [],
            "required_memo_substrings": [inn09, "mismatch", "50.000 млн ₽", "48.000 млн ₽"],
        }
    )

    # d10: Разные единицы измерения (документ в млн руб., ГИР БО в тыс. руб. — совпадение!) +
    # пропуск 1300 за 2024 ('-') + ответчик в суде с подтверждённым ИНН
    d10 = dossiers_dir / "d10_synth_units_and_court_defendant"
    d10.mkdir(parents=True, exist_ok=True)
    inn10 = "7800000010"
    card10 = {
        "id": 9000010,
        "inn": inn10,
        "ogrn": "1197800000105",
        "shortName": 'ООО "БАЛТСТРОЙМАШ"',
        "fullName": 'ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "БАЛТСТРОЙМАШ"',
        "active": True,
        "registrationDate": "2019-09-02",
        "region": "САНКТ-ПЕТЕРБУРГ",
        "authorizedCapital": 500000,
        "okved2": {"id": "28.92", "name": "Производство машин для добычи и строительства"},
    }
    bfo10 = [
        {
            "id": 1001,
            "period": "2025",
            "publishedCorrectionNumber": 0,
            "organizationInfo": {"inn": inn10, "fullName": card10["shortName"]},
            "typeCorrections": [
                {
                    "type": 12,
                    "correction": {
                        "id": 100101,
                        "correctionVersion": 0,
                        "bfoOrganizationInfo": {"inn": inn10},
                        "balance": {
                            "okud": "0710001",
                            "current1600": 120000.0,
                            "previous1600": 95000.0,
                            "current1300": -4000.0,  # отрицательный капитал (-4 млн руб.)
                            "previous1300": 8000.0,
                        },
                        "financialResult": {
                            "okud": "0710002",
                            "current2110": 180000.0,  # 180 млн руб.
                            "previous2110": 165000.0,
                            "current2400": -12000.0,  # -12 млн руб.
                            "previous2400": 5000.0,
                        },
                    },
                }
            ],
        }
    ]
    doc10_txt = (
        "=== СТРАНИЦА 1 ===\n"
        'Управленческая копия БФО ООО "БАЛТСТРОЙМАШ"\n'
        f"ИНН {inn10}\n"
        "Единица измерения: млн руб.\n\n"
        "=== СТРАНИЦА 2 ===\n"
        "Бухгалтерский баланс\n"
        "Наименование показателя   Код строки   На 31 декабря 2025 г.   На 31 декабря 2024 г.\n"
        "Капитал и резервы   1300   (4)   -\n"
        "БАЛАНС (актив)   1600   120   95\n\n"
        "=== СТРАНИЦА 3 ===\n"
        "Отчет о финансовых результатах\n"
        "Наименование показателя   Код строки   За 2025 г.   За 2024 г.\n"
        "Выручка   2110   180   165\n"
        "Чистая прибыль (убыток)   2400   (12)   5\n"
    )
    court10 = [
        {
            "case_number": "А56-88412/2025",
            "instance": "первая инстанция",
            "source_id": "kad_A56-88412-2025_synth.txt",
            "source_url": "local://d10_synth_units_and_court_defendant/kad_A56-88412-2025_synth.txt",
            "text": (
                "АРБИТРАЖНЫЙ СУД ГОРОДА САНКТ-ПЕТЕРБУРГА И ЛЕНИНГРАДСКОЙ ОБЛАСТИ. РЕШЕНИЕ по "
                "делу № А56-88412/2025.\n"
                "Истец: ООО «СеверМеталлПоставка» (ИНН 7811223344).\n"
                f"Ответчик: ООО «БАЛТСТРОЙМАШ» (ИНН {inn10}, ОГРН 1197800000105).\n"
                "РЕШИЛ: Иск удовлетворить полностью. Взыскать с ООО «БАЛТСТРОЙМАШ» (ИНН "
                "7800000010) "
                "в пользу ООО «СеверМеталлПоставка» задолженность по договору поставки в сумме 6 "
                "450 000 руб."
            ),
        }
    ]
    (d10 / "girbo_card.json").write_text(
        json.dumps(card10, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (d10 / "girbo_bfo.json").write_text(
        json.dumps(bfo10, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (d10 / "borrower_report.txt").write_text(doc10_txt, encoding="utf-8")
    (d10 / "court_cases.json").write_text(
        json.dumps(court10, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (d10 / "dossier_meta.json").write_text(
        json.dumps(
            {
                "dossier_id": "d10_synth_units_and_court_defendant",
                "target_inn": inn10,
                "company_name": card10["shortName"],
                "target_year": "2025",
                "target_periods": [2025, 2024],
                "borrower_document": "borrower_report.txt",
                "borrower_document_url": "local://d10_synth_units_and_court_defendant/borrower_report.txt",
                "scenario_short": (
                    "Синтетика: млн руб. vs тыс. руб. + прочерк без галлюцинации 0 + суд "
                    "(ответчик 6.45 млн ₽)"
                ),
                "is_synthetic": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    ground_truth.append(
        {
            "dossier_id": "d10_synth_units_and_court_defendant",
            "target_inn": inn10,
            "company_name": card10["shortName"],
            "is_synthetic": True,
            "is_scan_without_text": False,
            "scenario": (
                "Конвертация млн руб. -> руб., пропуск '-' в 1300/2024, отрицательный капитал, "
                "убыток, суд-ответчик"
            ),
            "expected_document_facts": [
                {
                    "line_code": "2110",
                    "period": 2025,
                    "expected_value_rub": 180_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 3,
                    "is_key_metric": True,
                },
                {
                    "line_code": "2110",
                    "period": 2024,
                    "expected_value_rub": 165_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 3,
                    "is_key_metric": True,
                },
                {
                    "line_code": "2400",
                    "period": 2025,
                    "expected_value_rub": -12_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 3,
                    "is_key_metric": True,
                },
                {
                    "line_code": "2400",
                    "period": 2024,
                    "expected_value_rub": 5_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 3,
                    "is_key_metric": True,
                },
                {
                    "line_code": "1600",
                    "period": 2025,
                    "expected_value_rub": 120_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 2,
                    "is_key_metric": True,
                },
                {
                    "line_code": "1600",
                    "period": 2024,
                    "expected_value_rub": 95_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 2,
                    "is_key_metric": True,
                },
                {
                    "line_code": "1300",
                    "period": 2025,
                    "expected_value_rub": -4_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 2,
                    "is_key_metric": True,
                },
                {
                    "line_code": "1300",
                    "period": 2024,
                    "expected_value_rub": None,
                    "expected_identity_status": "verified",
                    "expected_page": 2,
                    "is_key_metric": False,
                },
            ],
            "expected_reconciliation": [],  # После конвертации расхождений нет.
            "expected_risk_codes": ["COURT_DEFENDANT_LIABILITY", "NEGATIVE_EQUITY", "NET_LOSS"],
            "critical_risk_codes": ["COURT_DEFENDANT_LIABILITY", "NEGATIVE_EQUITY", "NET_LOSS"],
            "expected_court_facts": [
                {
                    "case_number": "А56-88412/2025",
                    "company_role": "defendant",
                    "awarded_against_target_rub": 6_450_000.0,
                    "identity_status": "verified",
                }
            ],
            "required_memo_substrings": [inn10, "А56-88412/2025", "defendant", "6 450 000.00 ₽"],
        }
    )

    # d11: Чужой ИНН в загруженном документе заёмщика (защита от присоединения чужих данных)
    d11 = dossiers_dir / "d11_synth_foreign_inn"
    d11.mkdir(parents=True, exist_ok=True)
    inn11 = "6600000011"
    foreign_inn = "5499999911"
    card11 = {
        "id": 9000011,
        "inn": inn11,
        "ogrn": "1216600000118",
        "shortName": 'ООО "УРАЛПРОМСЕРВИС"',
        "fullName": 'ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "УРАЛПРОМСЕРВИС"',
        "active": True,
        "registrationDate": "2021-03-11",
        "region": "СВЕРДЛОВСКАЯ ОБЛАСТЬ",
        "authorizedCapital": 50000,
    }
    bfo11 = [
        {
            "id": 1101,
            "period": "2025",
            "publishedCorrectionNumber": 0,
            "organizationInfo": {"inn": inn11, "fullName": card11["shortName"]},
            "typeCorrections": [
                {
                    "type": 12,
                    "correction": {
                        "id": 110101,
                        "correctionVersion": 0,
                        "bfoOrganizationInfo": {"inn": inn11},
                        "balance": {
                            "okud": "0710001",
                            "current1600": 30000.0,
                            "previous1600": 28000.0,
                            "current1300": 12000.0,
                            "previous1300": 10000.0,
                        },
                        "financialResult": {
                            "okud": "0710002",
                            "current2110": 60000.0,
                            "previous2110": 55000.0,
                            "current2400": 4500.0,
                            "previous2400": 3900.0,
                        },
                    },
                }
            ],
        }
    ]
    doc11_txt = (
        "=== СТРАНИЦА 1 ===\n"
        'Бухгалтерская отчетность ООО "СИБИРЬ-ХОЛДИНГ" (ошибочно загруженный файл другого юрлица)\n'
        f"ИНН {foreign_inn}\n"
        "Единица измерения: тыс. руб.\n\n"
        "=== СТРАНИЦА 2 ===\n"
        "Наименование показателя   Код строки   За 2025 г.   За 2024 г.\n"
        "Выручка   2110   990 000   850 000\n"
        "Чистая прибыль (убыток)   2400   110 000   95 000\n"
    )
    (d11 / "girbo_card.json").write_text(
        json.dumps(card11, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (d11 / "girbo_bfo.json").write_text(
        json.dumps(bfo11, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (d11 / "borrower_wrong_company.txt").write_text(doc11_txt, encoding="utf-8")
    (d11 / "dossier_meta.json").write_text(
        json.dumps(
            {
                "dossier_id": "d11_synth_foreign_inn",
                "target_inn": inn11,
                "company_name": card11["shortName"],
                "target_year": "2025",
                "target_periods": [2025, 2024],
                "borrower_document": "borrower_wrong_company.txt",
                "borrower_document_url": "local://d11_synth_foreign_inn/borrower_wrong_company.txt",
                "scenario_short": (
                    "Синтетика: защита от чужого ИНН в загруженном документе заёмщика"
                ),
                "is_synthetic": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    ground_truth.append(
        {
            "dossier_id": "d11_synth_foreign_inn",
            "target_inn": inn11,
            "company_name": card11["shortName"],
            "is_synthetic": True,
            "is_scan_without_text": False,
            "scenario": (
                "Блокировка документа с чужим ИНН (mismatch) без ложного присоединения к сверке"
            ),
            "expected_document_facts": [
                {
                    "line_code": "2110",
                    "period": 2025,
                    "expected_value_rub": 990_000_000,
                    "expected_identity_status": "mismatch",
                    "expected_page": 2,
                    "is_key_metric": True,
                },
                {
                    "line_code": "2110",
                    "period": 2024,
                    "expected_value_rub": 850_000_000,
                    "expected_identity_status": "mismatch",
                    "expected_page": 2,
                    "is_key_metric": True,
                },
                {
                    "line_code": "2400",
                    "period": 2025,
                    "expected_value_rub": 110_000_000,
                    "expected_identity_status": "mismatch",
                    "expected_page": 2,
                    "is_key_metric": True,
                },
                {
                    "line_code": "2400",
                    "period": 2024,
                    "expected_value_rub": 95_000_000,
                    "expected_identity_status": "mismatch",
                    "expected_page": 2,
                    "is_key_metric": True,
                },
            ],
            "expected_reconciliation": [],  # Чужой ИНН исключает сравнение.
            "expected_risk_codes": ["FOREIGN_INN_DOCUMENT"],
            "critical_risk_codes": ["FOREIGN_INN_DOCUMENT"],
            "expected_court_facts": [],
            "required_memo_substrings": [inn11, "FOREIGN_INN_DOCUMENT", foreign_inn],
        }
    )

    # d12: Скан-PDF без текстового слоя (OCR ещё не подключён — измеряем точность на скане 0/4 без
    # галлюцинаций + флаг OCR_REQUIRED)
    d12 = dossiers_dir / "d12_synth_scan_no_ocr"
    d12.mkdir(parents=True, exist_ok=True)
    inn12 = "5200000012"
    card12 = {
        "id": 9000012,
        "inn": inn12,
        "ogrn": "1225200000127",
        "shortName": 'ООО "ВОЛГА-СКАН-ТЕСТ"',
        "fullName": 'ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "ВОЛГА-СКАН-ТЕСТ"',
        "active": True,
        "registrationDate": "2022-07-19",
        "region": "НИЖЕГОРОДСКАЯ ОБЛАСТЬ",
        "authorizedCapital": 20000,
    }
    bfo12 = [
        {
            "id": 1201,
            "period": "2025",
            "publishedCorrectionNumber": 0,
            "organizationInfo": {"inn": inn12, "fullName": card12["shortName"]},
            "typeCorrections": [
                {
                    "type": 12,
                    "correction": {
                        "id": 120101,
                        "correctionVersion": 0,
                        "bfoOrganizationInfo": {"inn": inn12},
                        "balance": {
                            "okud": "0710001",
                            "current1600": 15000.0,
                            "previous1600": 12000.0,
                            "current1300": 6000.0,
                            "previous1300": 5000.0,
                        },
                        "financialResult": {
                            "okud": "0710002",
                            "current2110": 25000.0,
                            "previous2110": 22000.0,
                            "current2400": 1800.0,
                            "previous2400": 1400.0,
                        },
                    },
                }
            ],
        }
    ]
    _make_minimal_scan_pdf(d12 / "borrower_scan_2025.pdf")
    (d12 / "girbo_card.json").write_text(
        json.dumps(card12, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (d12 / "girbo_bfo.json").write_text(
        json.dumps(bfo12, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (d12 / "dossier_meta.json").write_text(
        json.dumps(
            {
                "dossier_id": "d12_synth_scan_no_ocr",
                "target_inn": inn12,
                "company_name": card12["shortName"],
                "target_year": "2025",
                "target_periods": [2025, 2024],
                "borrower_document": "borrower_scan_2025.pdf",
                "borrower_document_url": "local://d12_synth_scan_no_ocr/borrower_scan_2025.pdf",
                "scenario_short": (
                    "Синтетика: растровый скан PDF без текстового слоя (оценка ограничения без OCR)"
                ),
                "is_synthetic": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    ground_truth.append(
        {
            "dossier_id": "d12_synth_scan_no_ocr",
            "target_inn": inn12,
            "company_name": card12["shortName"],
            "is_synthetic": True,
            "is_scan_without_text": True,
            "scenario": (
                "Скан-PDF без текстового слоя: OCR пока не подключён (0/4 извлечение из скана, 0 "
                "галлюцинаций, флаг OCR_REQUIRED)"
            ),
            "expected_document_facts": [
                {
                    "line_code": "2110",
                    "period": 2025,
                    "expected_value_rub": 25_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 1,
                    "is_key_metric": True,
                },
                {
                    "line_code": "2110",
                    "period": 2024,
                    "expected_value_rub": 22_000_000,
                    "expected_identity_status": "verified",
                    "expected_page": 1,
                    "is_key_metric": True,
                },
                {
                    "line_code": "2400",
                    "period": 2025,
                    "expected_value_rub": 1_800_000,
                    "expected_identity_status": "verified",
                    "expected_page": 1,
                    "is_key_metric": True,
                },
                {
                    "line_code": "2400",
                    "period": 2024,
                    "expected_value_rub": 1_400_000,
                    "expected_identity_status": "verified",
                    "expected_page": 1,
                    "is_key_metric": True,
                },
            ],
            "expected_reconciliation": [],
            "expected_risk_codes": ["OCR_REQUIRED"],
            "critical_risk_codes": [],
            "expected_court_facts": [],
            "required_memo_substrings": [inn12, "OCR_REQUIRED"],
        }
    )

    gt_path = val_dir / "ground_truth.json"
    gt_path.write_text(json.dumps(ground_truth, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Собрано досье: {len(ground_truth)}, разметка: {gt_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
