"""Генератор презентации CreditLens_CP2.pptx (8 слайдов) в точной дизайн-системе CreditLens_CP1.pptx.

Наследует theme1.xml, slideMaster1.xml, slideLayouts, размер слайда (19799300 x 11160125 EMU),
шрифт T-Sans и палитру (#333333, #FFDD2D, #F3F3F5, #585958, #FFFFFF).
Использует только стандартную библиотеку Python (zipfile + OOXML).
"""
from __future__ import annotations

import argparse
import html
from pathlib import Path
import zipfile


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


class SlideBuilder:
    def __init__(self) -> None:
        self._id = 5001
        self.shapes: list[str] = []

    def _next_id(self) -> int:
        val = self._id
        self._id += 1
        return val

    def rect(
        self,
        x: int,
        y: int,
        cx: int,
        cy: int,
        *,
        fill: str | None = "F3F3F5",
        border: str | None = None,
        border_w: int = 12700,
        rounded: bool = True,
    ) -> None:
        sid = self._next_id()
        geom = "roundRect" if rounded else "rect"
        av = '<a:gd name="adj" fmla="val 6000"/>' if rounded else ""
        fill_xml = f'<a:solidFill><a:srgbClr val="{fill}"/></a:solidFill>' if fill else "<a:noFill/>"
        ln_xml = (
            f'<a:ln w="{border_w}"><a:solidFill><a:srgbClr val="{border}"/></a:solidFill></a:ln>'
            if border
            else "<a:ln><a:noFill/></a:ln>"
        )
        self.shapes.append(
            f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="Shape {sid}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            f'<a:prstGeom prst="{geom}"><a:avLst>{av}</a:avLst></a:prstGeom>{fill_xml}{ln_xml}</p:spPr>'
            f'<p:txBody><a:bodyPr wrap="square" lIns="0" tIns="0" rIns="0" bIns="0" anchor="t"><a:noAutofit/></a:bodyPr>'
            f'<a:lstStyle/><a:p><a:endParaRPr lang="ru-RU" sz="1000"/></a:p></p:txBody></p:sp>'
        )

    def line(self, x: int, y: int, cx: int, cy: int = 0, *, color: str = "585958", w: int = 12700) -> None:
        sid = self._next_id()
        self.shapes.append(
            f'<p:cxnSp><p:nvCxnSpPr><p:cNvPr id="{sid}" name="Connector {sid}"/><p:cNvCxnSpPr/><p:nvPr/></p:nvCxnSpPr>'
            f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            f'<a:prstGeom prst="line"><a:avLst/></a:prstGeom>'
            f'<a:ln w="{w}"><a:solidFill><a:srgbClr val="{color}"/></a:solidFill></a:ln></p:spPr></p:cxnSp>'
        )

    def text(
        self,
        x: int,
        y: int,
        cx: int,
        cy: int,
        paragraphs: list[list[tuple[str, int, str, bool]]],
        *,
        align: str = "l",
        line_pct: int = 108000,
        space_after_pts: int = 600,
    ) -> None:
        """paragraphs: список абзацев; каждый абзац — список кортежей (text, sz_hundredths, hex_color, bold)."""
        sid = self._next_id()
        p_xmls: list[str] = []
        for idx, runs in enumerate(paragraphs):
            aft = space_after_pts if idx < len(paragraphs) - 1 else 0
            r_xmls: list[str] = []
            last_sz = 1600
            for txt, sz, col, bold in runs:
                last_sz = sz
                b_attr = ' b="1"' if bold else ' b="0"'
                r_xmls.append(
                    f'<a:r><a:rPr lang="ru-RU" sz="{sz}"{b_attr} dirty="0">'
                    f'<a:solidFill><a:srgbClr val="{col}"/></a:solidFill>'
                    f'<a:latin typeface="T-Sans"/><a:ea typeface="T-Sans"/><a:cs typeface="T-Sans"/></a:rPr>'
                    f'<a:t>{_esc(txt)}</a:t></a:r>'
                )
            p_xmls.append(
                f'<a:p><a:pPr marL="0" indent="0" algn="{align}">'
                f'<a:lnSpc><a:spcPct val="{line_pct}"/></a:lnSpc>'
                f'<a:spcBef><a:spcPts val="0"/></a:spcBef>'
                f'<a:spcAft><a:spcPts val="{aft}"/></a:spcAft><a:buNone/></a:pPr>'
                f'{"".join(r_xmls)}<a:endParaRPr lang="ru-RU" sz="{last_sz}" dirty="0"/></a:p>'
            )
        self.shapes.append(
            f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="Shape {sid}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/><a:ln><a:noFill/></a:ln></p:spPr>'
            f'<p:txBody><a:bodyPr wrap="square" lIns="0" tIns="0" rIns="0" bIns="0" rtlCol="0" anchor="t"><a:noAutofit/></a:bodyPr>'
            f'<a:lstStyle/>{"".join(p_xmls)}</p:txBody></p:sp>'
        )

    def header_and_footer(self, title: str, page_num: int) -> None:
        self.text(
            740664,
            640000,
            18315432,
            1380000,
            [[(title, 3400, "333333", True)]],
            line_pct=98000,
        )
        # Жёлтая акцентная плашка слева у заголовка
        self.rect(360000, 680000, 180000, 960000, fill="FFDD2D", rounded=True)
        self.text(
            17922240,
            10515600,
            1133856,
            274320,
            [[(str(page_num), 1600, "585958", False)]],
            align="r",
        )

    def to_xml(self) -> str:
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            '<p:cSld><p:spTree>'
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            f'{"".join(self.shapes)}'
            '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
        )


def build_slides() -> list[str]:
    slides: list[str] = []

    # --- СЛАЙД 1: Титульный (тёмный #333333 + #FFDD2D) ---
    s1 = SlideBuilder()
    s1.rect(0, 0, 19799300, 11160125, fill="333333", rounded=False)
    s1.rect(740664, 2150000, 4300000, 560000, fill="FFDD2D", rounded=True)
    s1.text(880000, 2240000, 4100000, 420000, [[("ЧЕКПОИНТ 2 · РАБОЧИЙ ПАЙПЛАЙН", 1700, "333333", True)]])
    s1.text(740664, 3050000, 16459200, 1463040, [[("CreditLens AI", 7600, "FFFFFF", True)]])
    s1.text(
        740664,
        4750000,
        16500000,
        1700000,
        [
            [
                (
                    "Сквозной конвейер с циклом самопроверки (Verifier Loop), валидационный набор из 12 досье, первые метрики на Qwen3-30B и прототип веб-интерфейса аналитика",
                    2800,
                    "E6E6E6",
                    False,
                )
            ]
        ],
        line_pct=108000,
    )
    s1.line(740664, 7863840, 18315432, 0, color="585958", w=12700)
    s1.text(740664, 8183880, 11887200, 365760, [[("Команда", 2200, "FFDD2D", True)]])
    s1.text(
        740664,
        8595360,
        11887200,
        1097280,
        [[("Данил Черник, Михаил Полуянов, Артур Гиззатуллин, Яков Марченков", 2200, "FFFFFF", False)]],
    )
    s1.text(13898880, 8183880, 5120640, 365760, [[("Ментор", 2200, "FFDD2D", True)]])
    s1.text(13898880, 8595360, 5120640, 1097280, [[("Игорь Макаров", 2200, "FFFFFF", False)]])
    slides.append(s1.to_xml())

    # --- СЛАЙД 2: Статус проекта и что изменилось с ЧП1 ---
    s2 = SlideBuilder()
    s2.header_and_footer(
        "От концепции и 1 примера в ЧП1 перешли к рабочему пайплайну с Verifier Loop, 12 досье и Web UI",
        2,
    )
    cards_s2 = [
        (
            "1 · Предобработка данных",
            "ВЫПОЛНЕНО",
            [
                "Парсеры ЕГРЮЛ PDF (разрежённые ИНН/ОГРН, статус, директор) и ГИР БО JSON/PDF (формы 0710099 и 0710096)",
                "Страничный дайджест PDF через Poppler pdftotext, фильтр ИНН аудитора на стр. 1 и детектор сканов",
                "Раздельные статусы: found, not_found, not_checked, unavailable, needs_review",
            ],
        ),
        (
            "2 · Пайплайн + Verifier Loop",
            "ВЫПОЛНЕНО + ФИДБЕК ЧП1",
            [
                "Подключена LLM Qwen3-30B-A3B (temp=0) для извлечения Баланса (1600, 1300), ОФР (2110, 2400) и судов",
                "По совету с защиты ЧП1 добавлен цикл самопроверки: контролёр сверяет ИНН, #page=N и пропуски и перезапускает шаг",
                "Три режима работы: llm, deterministic, hybrid",
            ],
        ),
        (
            "3 · Валидация и первые метрики",
            "12 ДОСЬЕ · 87 СЛОТОВ",
            [
                "8 реальных действующих компаний РФ (ЕГРЮЛ + ГИР БО 2024–2025) + 4 синтетических стресс-досье",
                "Текстовые PDF: 100% (83/83) на LLM vs 95,18% на парсере; скан без OCR: 0/4 (0 галлюцинаций)",
                "Расхождения и риски: Recall / Precision 100% / 100%, критических ошибок — 0",
            ],
        ),
        (
            "4 · Прототип UI и репозиторий",
            "13/13 АВТОТЕСТОВ",
            [
                "Модульный пакет creditlens без сторонних Python-зависимостей (стандартная библиотека + pdftotext)",
                "Веб-интерфейс аналитика (creditlens.web_ui): выбор досье, загрузка своего текста, сверка и черновик",
                "Закэшированы ответы LLM в data/validation/llm_cache — прогон проверяющим за 0,5 с без ключей",
            ],
        ),
    ]
    coords_2x2 = [
        (740664, 2350000, 8950000, 3800000),
        (10105000, 2350000, 8950000, 3800000),
        (740664, 6450000, 8950000, 3800000),
        (10105000, 6450000, 8950000, 3800000),
    ]
    for (x, y, cx, cy), (ctitle, badge, bullets) in zip(coords_2x2, cards_s2):
        s2.rect(x, y, cx, cy, fill="F3F3F5", rounded=True)
        s2.rect(x + cx - 2850000, y + 220000, 2600000, 420000, fill="FFDD2D", rounded=True)
        s2.text(x + cx - 2800000, y + 290000, 2500000, 320000, [[(badge, 1300, "333333", True)]], align="c")
        s2.text(x + 280000, y + 240000, cx - 3200000, 480000, [[(ctitle, 2200, "333333", True)]])
        b_paras = [[("• " + b, 1650, "333333", False)] for b in bullets]
        s2.text(x + 280000, y + 900000, cx - 560000, cy - 1100000, b_paras, space_after_pts=500)
    slides.append(s2.to_xml())

    # --- СЛАЙД 3: Архитектура пайплайна C4 — Containers ---
    s3 = SlideBuilder()
    s3.header_and_footer(
        "C4 Containers: управляемый кодом конвейер с циклом самопроверки Verifier Loop вокруг LLM",
        3,
    )
    # Верхний ряд контейнеров пайплайна (5 блоков слева направо)
    step_boxes = [
        ("1. Web UI & CLI", "creditlens.web_ui", "Ввод ИНН и файлов, карточка сверки, флаги рисков и черновик"),
        ("2. Source Ingest", "creditlens.ingest", "ЕГРЮЛ/ГИР БО или офлайн-срез. Статусы found / unavailable"),
        ("3. Preprocessor", "creditlens.preprocess", "Poppler pdftotext, парсер ЕГРЮЛ PDF и ГИР БО JSON, фильтр ИНН аудитора"),
        ("4. LLM Extractor", "creditlens.llm_extract", "Qwen3-30B (temp=0): строки 2110, 2400, 1600, 1300 + роль в суде"),
        ("5. Reconcile & Memo", "reconcile + verifier", "Перевод в ₽, сверка с ГИР БО, правила риска, сборка черновика"),
    ]
    bx_w = 3450000
    bx_gap = 260000
    start_x = 740664
    for i, (st_title, st_mod, st_desc) in enumerate(step_boxes):
        bx = start_x + i * (bx_w + bx_gap)
        fill_c = "333333" if i == 3 else "F3F3F5"
        txt_c = "FFFFFF" if i == 3 else "333333"
        sub_c = "FFDD2D" if i == 3 else "585958"
        s3.rect(bx, 2450000, bx_w, 3300000, fill=fill_c, rounded=True)
        s3.text(bx + 200000, 2650000, bx_w - 400000, 420000, [[(st_title, 2000, txt_c, True)]])
        s3.text(bx + 200000, 3100000, bx_w - 400000, 340000, [[(st_mod, 1400, sub_c, True)]])
        s3.text(bx + 200000, 3550000, bx_w - 400000, 2000000, [[(st_desc, 1550, txt_c, False)]])

    # Нижний левый блок: Цикл самопроверки Verifier Loop (жёлтый акцентный бордер/блок)
    s3.rect(740664, 6150000, 11400000, 4000000, fill="333333", rounded=True)
    s3.rect(1020000, 6420000, 4200000, 420000, fill="FFDD2D", rounded=True)
    s3.text(1120000, 6490000, 4000000, 320000, [[("VERIFIER LOOP · РЕАЛЬНЫЙ ЭФФЕКТ", 1400, "333333", True)]], align="c")
    s3.text(
        1020000,
        7000000,
        10800000,
        2950000,
        [
            [("Контролёр ", 1800, "FFDD2D", True), ("verify_extraction_and_build_feedback", 1700, "FFFFFF", True), (" проверяет после ответа LLM:", 1800, "FFFFFF", False)],
            [("1) не перепутан ли ИНН заёмщика с ИНН аудитора на стр. 1;  2) есть ли код строки на странице #page=N;  3) не пропущены ли строки таблицы.", 1650, "E6E6E6", False)],
            [("Результат на прогоне: ", 1750, "FFDD2D", True), ("в 2 длинных 12-страничных PDF (d01 ЦЭК и d07 Агропром) 1-я попытка LLM пропустила строки — Verifier сформировал корректирующий промпт и со 2-й попытки получил 8/8.", 1650, "FFFFFF", False)],
        ],
        space_after_pts=450,
    )

    # Нижний правый блок: Внешние системы и хранилище артефактов
    s3.rect(12450000, 6150000, 6606096, 4000000, fill="F3F3F5", rounded=True)
    s3.text(12750000, 6420000, 6000000, 420000, [[("Внешние системы и хранилище", 2100, "333333", True)]])
    s3.text(
        12750000,
        7000000,
        6000000,
        3000000,
        [
            [("• Реестры ФНС: ", 1650, "333333", True), ("egrul.nalog.ru и bo.nalog.gov.ru (HTTPS + SHA-256 срезов)", 1650, "333333", False)],
            [("• Контуры расширения: ", 1650, "333333", True), ("КАД, ФССП (474), Федресурс (401), ФНП (403) → явный статус unavailable", 1650, "333333", False)],
            [("• LLM Inference: ", 1650, "333333", True), ("Ollama API (Qwen3-30B-A3B) + локальный кэш llm_cache/", 1650, "333333", False)],
        ],
        space_after_pts=450,
    )
    slides.append(s3.to_xml())

    # --- СЛАЙД 4: Предобработка, парсинг источников и краевые случаи ---
    s4 = SlideBuilder()
    s4.header_and_footer(
        "Предобработка разделяет статусы источников и защищает пайплайн от чужого ИНН и ловушек БФО",
        4,
    )
    cols_s4 = [
        (
            "ЕГРЮЛ PDF и ГИР БО JSON",
            [
                ("Разрежённый шрифт ФНС: ", True, "парсинг ИНН «7 7 1 4 4 2 6 3 9 7» и ОГРН на стр. 1 выписки ЕГРЮЛ, извлечение статуса ЮЛ, даты и ФИО директора."),
                ("Выбор корректировки БФО: ", True, "строгая проверка совпадения ИНН в карточке, годовом отчёте и финансовой корректировке (select_girbo_report)."),
                ("Нормализация к рублям: ", True, "единый перевод руб., тыс. руб. и млн руб. в целые рубли (Decimal) без потерь точности."),
            ],
        ),
        (
            "Текстовые PDF и сканы заёмщика",
            [
                ("Два ИНН на титульном листе: ", True, "автоматическое отсечение блока «Аудиторская организация» (исключает подмену ИНН заёмщика на ИНН аудитора)."),
                ("Две формы КНД (0710099 и 0710096): ", True, "поддержка полных 12-страничных и упрощённых 3-страничных отчётов, скобок (13 333) для убытка и прочерков «-»."),
                ("Детектор сканов: ", True, "при отсутствии текстового слоя пайплайн не галлюцинирует нули, а поднимает флаг OCR_REQUIRED."),
            ],
        ),
        (
            "5 статусов источника и судебные роли",
            [
                ("Не путаем ошибку с отсутствием риска: ", True, "различаем found, not_found (пустой полный поиск), not_checked, unavailable (401/403/474) и needs_review."),
                ("Блокировка чужого файла: ", True, "при ИНН документа ≠ ИНН заявки сверка ставит not_comparable и критический риск FOREIGN_INN_DOCUMENT."),
                ("Роль в арбитраже: ", True, "третье лицо со скрытым ИНН (0 ₽ взыскания с заёмщика) отделено от ответчика с присуждённым долгом."),
            ],
        ),
    ]
    col_w4 = 5900000
    for idx, (ct, items) in enumerate(cols_s4):
        cx_x = 740664 + idx * (col_w4 + 305000)
        s4.rect(cx_x, 2400000, col_w4, 7800000, fill="F3F3F5", rounded=True)
        s4.rect(cx_x, 2400000, col_w4, 750000, fill="333333", rounded=True)
        s4.text(cx_x + 240000, 2560000, col_w4 - 480000, 450000, [[(ct, 2000, "FFDD2D", True)]])
        paras4 = [[(lead, 1650, "333333", True), (rest, 1650, "333333", False)] for lead, _, rest in items]
        s4.text(cx_x + 240000, 3400000, col_w4 - 480000, 6500000, paras4, space_after_pts=750)
    slides.append(s4.to_xml())

    # --- СЛАЙД 5: Валидационный набор (12 досье) ---
    s5 = SlideBuilder()
    s5.header_and_footer(
        "Валидационный набор: 12 досье (8 реальных компаний из ФНС + 4 синтетических стресс-сценария)",
        5,
    )
    # Левая широкая карточка: 8 реальных компаний
    s5.rect(740664, 2350000, 11300000, 7850000, fill="F3F3F5", rounded=True)
    s5.text(1020000, 2580000, 10700000, 450000, [[("8 реальных действующих компаний РФ (ЕГРЮЛ PDF + ГИР БО JSON/PDF)", 2100, "333333", True)]])
    real_lines = [
        ("d01 · ООО «ЦЭК» (7714426397): ", "выручка 337,8 млн ₽, убыток −13,3 млн ₽, ИНН аудитора на стр. 1 + дело А40-122335/2024 (3-е лицо)"),
        ("d02 · ООО «АУДИТ-ГАРАНТ» (3812006989): ", "малое предприятие, выход из убытка (−207 тыс. ₽) в прибыль (+7 тыс. ₽)"),
        ("d03 · АО «НК-ИНЖИНИРИНГ» (1651077855): ", "инжиниринг, выручка 855,1 млн ₽, активы 577,2 млн ₽ (12 стр.)"),
        ("d04 · АО «РТ-ЛОГИСТИКА» (7727739580): ", "крупный бизнес, выручка 2,86 млрд ₽, ОФР на стр. 10–11"),
        ("d05 · АО «ЭЛЕКТРОСЕТЬ» (2501005797): ", "реальный дефолт-профиль: падение выручки до 0 ₽, убыток и капитал −28,5 млн ₽"),
        ("d06 · ООО «СТРОЙПРОЕКТ» (7805212917): ", "снижение выручки на −39,1% г/г (срабатывание маркера REVENUE_DROP)"),
        ("d07 · АО «АГРОПРОМ» (6382059501): ", "агросектор, рост выручки до 108,2 млн ₽ (сработал retry Verifier Loop → 8/8)"),
        ("d08 · ООО «ФАРМА.Л» (5032211229): ", "упрощённая БФО (КНД 0710096 на 3 стр.), отчётный срез 2024/2023 гг."),
    ]
    s5.text(
        1020000,
        3200000,
        10750000,
        6800000,
        [[(k, 1550, "333333", True), (v, 1550, "333333", False)] for k, v in real_lines],
        space_after_pts=420,
    )

    # Правая карточка: 4 синтетических стресс-досье + принцип разметки
    s5.rect(12350000, 2350000, 6706096, 7850000, fill="333333", rounded=True)
    s5.text(12630000, 2580000, 6150000, 450000, [[("4 синтетических стресс-досье и разметка", 2100, "FFDD2D", True)]])
    synth_lines = [
        ("d09 · Расхождение с ГИР БО: ", "50 000 тыс. ₽ в документе vs 48 млн ₽ в реестре → извлечено 50 млн ₽, расхождение +2 млн ₽."),
        ("d10 · Единицы + пропуск + суд: ", "отчёт в млн руб. vs реестр в тыс. руб., прочерк «-» без галлюцинации 0, ответчик в суде на 6,45 млн ₽."),
        ("d11 · Чужой ИНН в файле: ", "отчёт другого ЮЛ (5499999911) блокируется от сверки флагом FOREIGN_INN_DOCUMENT."),
        ("d12 · Растровый скан без текста: ", "проверка честного отказа 0/4 без выдуманных цифр + статус OCR_REQUIRED."),
        ("Итоговая разметка ground_truth.json: ", "87 целевых финансовых значений + 1 контрольный пропуск + 2 арбитражных дела, все файлы с SHA-256."),
    ]
    s5.text(
        12630000,
        3250000,
        6150000,
        6750000,
        [[(k, 1550, "FFDD2D", True), (v, 1550, "FFFFFF", False)] for k, v in synth_lines],
        space_after_pts=550,
    )
    slides.append(s5.to_xml())

    # --- СЛАЙД 6: Первые метрики и их интерпретация (в точном стиле слайда 8 ЧП1!) ---
    s6 = SlideBuilder()
    s6.header_and_footer(
        "Первые метрики на 12 досье (Qwen3-30B + Verifier): текстовые PDF 100%, критических ошибок 0",
        6,
    )
    kpis = [
        ("100%", "Извлечение (текст PDF)", "83/83 слотов (цель ≥95%); со сканом без OCR: 83/87 (95,4%)"),
        ("100% / 100%", "Расхождения с ГИР БО", "Recall / Precision (TP=2, FP=0, FN=0; цель ≥90% / ≥85%)"),
        ("100% / 100%", "Обнаружение рисков", "Recall / Precision (TP=12, FP=0, FN=0; цель ≥90% / ≥85%)"),
        ("97,8%", "Подтверждаемость", "175/179 фактов с валидной страницей #page=N и SHA-256"),
        ("100%", "Полнота черновика", "45/45 обязательных фактов и рисков; суды — 2/2 (100%)"),
    ]
    kx_positions = [740664, 4449470, 8158277, 11867083, 15575890]
    for kx, (kval, ktitle, ksub) in zip(kx_positions, kpis):
        s6.rect(kx, 2450000, 3480206, 2950000, fill="F3F3F5", rounded=True)
        s6.rect(kx, 2450000, 3480206, 140000, fill="FFDD2D", rounded=False)
        s6.text(kx + 220000, 2720000, 3040000, 720000, [[(kval, 3400, "333333", True)]])
        s6.text(kx + 220000, 3550000, 3040000, 620000, [[(ktitle, 1850, "333333", True)]])
        s6.text(kx + 220000, 4250000, 3040000, 1050000, [[(ksub, 1450, "585958", False)]])

    # Нижние 3 блока интерпретации
    s6.rect(740664, 5715000, 6500000, 4343400, fill="F3F3F5", rounded=True)
    s6.text(1020000, 5960000, 5950000, 400000, [[("Сравнение: LLM + Verifier vs Табличный парсер", 1950, "333333", True)]])
    s6.text(
        1020000,
        6520000,
        5950000,
        3350000,
        [
            [("• Табличный парсер (0,5 с): ", 1600, "333333", True), ("95,18% (79/83) на текстовых документах, но 5 критических пропусков на нетиповой шапке d11.", 1600, "333333", False)],
            [("• Qwen3-30B + Verifier Loop: ", 1600, "333333", True), ("100% (83/83) на текстовых PDF и 0 критических ошибок — модель читает нетиповую вёрстку, а Verifier добирает пропуски.", 1600, "333333", False)],
        ],
        space_after_pts=550,
    )

    s6.rect(7520000, 5715000, 6250000, 4343400, fill="FFFFFF", border="D9D9D9", rounded=True)
    s6.text(7800000, 5960000, 5700000, 400000, [[("Почему сквозная 95,4% и ссылки 97,8%", 1950, "333333", True)]])
    s6.text(
        7800000,
        6520000,
        5700000,
        3350000,
        [
            [("• Скан без текста (d12): ", 1600, "333333", True), ("даёт 0/4 извлечения из файла до подключения OCR, но 0 выдуманных чисел (галлюцинаций на пропусках: 0/1).", 1600, "333333", False)],
            [("• Подтверждаемость 175/179: ", 1600, "333333", True), ("4 синтетических факта с чужим ИНН (d11) заблокированы; все реальные показатели имеют точный #page=N.", 1600, "333333", False)],
        ],
        space_after_pts=550,
    )

    s6.rect(14090904, 5715000, 4965192, 4343400, fill="333333", rounded=True)
    s6.text(14456664, 5960000, 4233672, 380000, [[("Критические ошибки", 2000, "FFDD2D", True)]])
    s6.text(14456664, 6420000, 1463040, 1188720, [[("0", 6000, "FFDD2D", True)]])
    s6.text(15650000, 6620000, 3050000, 900000, [[("на всём наборе из 12 досье (цель: 0)", 1650, "FFFFFF", False)]])
    s6.text(
        14456664,
        7750000,
        4233672,
        2150000,
        [
            [("✓ 0 присоединений чужого ИНН", 1550, "E6E6E6", False)],
            [("✓ 0 приписанных долгов 3-му лицу", 1550, "E6E6E6", False)],
            [("✓ 0 пропусков критических рисков", 1550, "E6E6E6", False)],
        ],
        space_after_pts=300,
    )
    slides.append(s6.to_xml())

    # --- СЛАЙД 7: Прототип интерфейса и структура репозитория ---
    s7 = SlideBuilder()
    s7.header_and_footer(
        "Прототип веб-интерфейса аналитика и воспроизводимый репозиторий (запуск одной командой)",
        7,
    )
    # Левая карточка: Web UI
    s7.rect(740664, 2350000, 9100000, 7850000, fill="F3F3F5", rounded=True)
    s7.text(1020000, 2600000, 8500000, 450000, [[("Веб-интерфейс аналитика (creditlens.web_ui)", 2200, "333333", True)]])
    ui_points = [
        ("Вход аналитика: ", "выбор любого из 12 предсобранных досье либо ввод ИНН + загрузка собственного фрагмента БФО; переключение режимов LLM + Verifier / Hybrid / Deterministic."),
        ("Панель контроля источников: ", "наглядные бейджи found, unavailable (401/403/474), needs_review и трасса попыток Verifier Loop."),
        ("Таблица сверки с ГИР БО: ", "суммы документа и реестра в млн ₽, подсветка дельты расхождений и прямые ссылки на страницу PDF (#page=N) и карточку ФНС."),
        ("Готовый черновик досье: ", "Markdown-заключение по шаблону (профиль ЕГРЮЛ, финансы, суды, маркеры риска и вопросы к заёмщику)."),
    ]
    s7.text(
        1020000,
        3250000,
        8500000,
        6700000,
        [[(k, 1650, "333333", True), (v, 1650, "333333", False)] for k, v in ui_points],
        space_after_pts=600,
    )

    # Правая тёмная карточка: структура репо и команды запуска
    s7.rect(10150000, 2350000, 8906096, 7850000, fill="333333", rounded=True)
    s7.text(10450000, 2600000, 8300000, 450000, [[("Структура репозитория и проверка без ключей", 2200, "FFDD2D", True)]])
    repo_lines = [
        ("creditlens/ ", "— contracts, ingest, preprocess, llm_extract, verifier, reconcile, pipeline, web_ui"),
        ("data/dossiers/ ", "— 12 досье (PDF ЕГРЮЛ, JSON/PDF ГИР БО, судебные акты)"),
        ("data/validation/ ", "— ground_truth.json, llm_cache/, metrics_report_*.json"),
        ("scripts/ & tests/ ", "— сборка датасета, бенчмарк метрик, 13 автотестов unittest"),
        ("Команды воспроизведения (0 внешних pip-пакетов):", ""),
        ("  python3 -m unittest discover -s tests -v", ""),
        ("  python3 scripts/run_validation.py --cache-only", ""),
        ("  python3 -m creditlens.web_ui --port 8765", ""),
    ]
    s7.text(
        10450000,
        3250000,
        8300000,
        6700000,
        [[(k, 1600, "FFDD2D" if not v and "python3" in k else "FFFFFF", True), (v, 1550, "E6E6E6", False)] for k, v in repo_lines],
        space_after_pts=420,
    )
    slides.append(s7.to_xml())

    # --- СЛАЙД 8: Что не работает, открытые вопросы и план к ЧП3 ---
    s8 = SlideBuilder()
    s8.header_and_footer(
        "Ограничения текущего прототипа, блокеры внешних реестров и план работ к Чекпоинту 3",
        8,
    )
    # Левая колонка: Что сейчас не работает
    s8.rect(740664, 2350000, 8950000, 7850000, fill="F3F3F5", rounded=True)
    s8.rect(740664, 2350000, 8950000, 720000, fill="333333", rounded=True)
    s8.text(1020000, 2510000, 8400000, 420000, [[("Что пока не работает (честные ограничения)", 2050, "FFDD2D", True)]])
    not_working = [
        ("1. Растровые сканы без текстового слоя (0/4 на d12): ", "OCR ещё не подключён; система безопасно блокирует галлюцинации и ставит флаг OCR_REQUIRED."),
        ("2. Автопоиск в защищённых реестрах без платных ключей: ", "КАД Арбитр (антибот), ФССП (HTTP 474), Федресурс (HTTP 401), ФНП Залоги (HTTP 403) → статус unavailable и ручная загрузка актов."),
        ("3. Прямые запросы к ФНС чувствительны к IP/сети: ", "возможны тайм-ауты и CAPTCHA (обход защит не используется; эталонный прогон идёт по сохранённым срезам с SHA-256)."),
        ("4. Продуктовый замер времени аналитика (−30%): ", "гипотеза пока не измерялась на пользователях."),
    ]
    s8.text(
        1020000,
        3320000,
        8400000,
        6650000,
        [[(k, 1650, "333333", True), (v, 1650, "333333", False)] for k, v in not_working],
        space_after_pts=600,
    )

    # Правая колонка: Открытые вопросы и фокус ЧП3
    s8.rect(10105000, 2350000, 8950000, 7850000, fill="F3F3F5", rounded=True)
    s8.rect(10105000, 2350000, 8950000, 720000, fill="FFDD2D", rounded=True)
    s8.text(10385000, 2510000, 8400000, 420000, [[("Открытые вопросы и план к Чекпоинту 3", 2050, "333333", True)]])
    next_steps = [
        ("1. Подключение OCR / VLM для сканов отчётности: ", "интеграция Tesseract / PaddleOCR или мультимодальной модели по рендерам страниц PDF и замер прироста на сканах."),
        ("2. Многоинстанционные судебные дела и агент добора: ", "расширение судебной выборки цепочками «1-я инстанция → апелляция/отмена», проверка гипотезы агента спорных дел."),
        ("3. RAG по пояснительным запискам к БФО: ", "чанкинг многостраничных PDF пояснений (расшифровки кредитов, ковенантов и связанных сторон)."),
        ("4. Замер времени подготовки досье (−30%): ", "эксперимент «ручная сборка vs проверка черновика в Web UI CreditLens» на новых компаниях."),
    ]
    s8.text(
        10385000,
        3320000,
        8400000,
        6650000,
        [[(k, 1650, "333333", True), (v, 1650, "333333", False)] for k, v in next_steps],
        space_after_pts=600,
    )
    slides.append(s8.to_xml())

    return slides


def generate_pptx(template_pptx: Path, out_pptx: Path) -> None:
    slides_xml = build_slides()
    assert len(slides_xml) == 8
    out_pptx.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(template_pptx, "r") as zin, zipfile.ZipFile(
        out_pptx, "w", compression=zipfile.ZIP_DEFLATED
    ) as zout:
        for item in zin.infolist():
            name = item.filename
            if name == "docProps/thumbnail.jpeg":
                continue
            if name.startswith("ppt/slides/slide") and name.endswith(".xml"):
                idx = int(name.replace("ppt/slides/slide", "").replace(".xml", ""))
                zout.writestr(name, slides_xml[idx - 1].encode("utf-8"))
            elif name == "[Content_Types].xml":
                ct = zin.read(name).decode("utf-8")
                ct = ct.replace(
                    '<Override PartName="/docProps/thumbnail.jpeg" ContentType="image/jpeg"/>', ""
                )
                zout.writestr(name, ct.encode("utf-8"))
            elif name == "_rels/.rels":
                rels = zin.read(name).decode("utf-8")
                import re
                rels = re.sub(r'<Relationship[^>]*thumbnail\.jpeg[^>]*/>', "", rels)
                zout.writestr(name, rels.encode("utf-8"))
            else:
                zout.writestr(name, zin.read(name))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("template_pptx", type=Path)
    parser.add_argument("output_pptx", type=Path)
    args = parser.parse_args()
    generate_pptx(args.template_pptx, args.output_pptx)
    print(f"Сформирована презентация ЧП2: {args.output_pptx} ({args.output_pptx.stat().st_size} байт)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
