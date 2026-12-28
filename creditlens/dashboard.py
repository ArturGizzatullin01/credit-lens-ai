"""Компоненты сводки досье. Все суммы берутся из результата текущего запуска."""

from html import escape
from math import ceil, cos, floor, log10, pi, sin

from creditlens.court_policy import display_fact

ICONS = {
    "overview": "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
    "finance": "M4 20V10m6 10V4m6 16v-7m5 7H2",
    "history": "M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v5l3 2",
    "risk": "M12 3 2 21h20ZM12 10v4m0 3v.2",
    "court": "M12 3v17m-5 1h10M3 7l9-2 9 2M5 7l-4 8a5 5 0 0 0 8 0L5 7m14 0-4 8a5 5 0 0 0 8 0l-4-8",
    "sources": "M2 5h8l2 3h10v12H2z",
    "memo": "M5 3h10l4 4v14H5z M14 3v5h5M9 12h6m-6 4h5",
    "plus": "M5 12h14M12 5v14",
    "close": "M6 6l12 12M6 18 18 6",
    "download": "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
    "building": "M4 21V4h11v17M15 10h5v11M2 21h20M8 8h3m-3 4h3m-3 4h3",
    "arrow": "M5 12h14m-6-6 6 6-6 6",
    "external": "M6 18 18 6M7 6h11v11",
    "check": "M4 12l5 5L20 6",
    "down": "M5 9l7 7 7-7",
    "settings": "M3 7h3m4 0h11M3 17h11m4 0h3M6 5h4v4H6zm8 10h4v4h-4z",
    "menu": "M3 6h18M3 12h18M3 18h18",
}


def icon(key):
    return (
        f'<svg class="icon" aria-hidden="true" viewBox="0 0 24 24"><path d="{ICONS[key]}"/></svg>'
    )


def money(value):
    return "Нет данных" if value is None else f"{value:,.2f} ₽".replace(",", " ").replace(".", ",")


def plot(result):
    year = int(result["target_year"])
    rows = result["reconciliation"]
    field, source = "registry_value_rub", "ГИР БО"
    if not any(r.get(field) is not None for r in rows):
        field, source = "document_value_rub", "Документ заёмщика"
        if any(f.get("identity_status") != "verified" for f in result["document_facts"]):
            return '<p class="empty">Принадлежность документа не подтверждена</p>'
    values = {
        (r["line_code"], r["period"]): r[field] / 1e6 for r in rows if r.get(field) is not None
    }
    if not values:
        return '<p class="empty">Нет данных для сравнения по годам</p>'
    low, high = min(0, *values.values()), max(0, *values.values())
    unit = (high - low or 1) / 4
    power = 10 ** floor(log10(unit))
    step = next(n * power for n in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10) if n * power >= unit)
    top, bottom = max(1, ceil(high / step)), floor(low / step)

    def y(v):
        return 24 + 174 * (top - v / step) / (top - bottom)

    def fmt(v):
        return (
            f"{v:,.{max(1, 1 - floor(log10(step)))}f}".replace(",", " ")
            .rstrip("0")
            .rstrip(".")
            .replace(".", ",")
        )

    parts = []
    for n in range(top, bottom - 1, -1):
        pos = y(n * step)
        parts.append(
            f'<path d="M66 {pos}H614" class="{"axis" if n == 0 else "line"}"/>'
            f'<text x="54" y="{pos + 4}" text-anchor="end">{fmt(n * step)}</text>'
        )
    labels = {"2110": "Выручка", "2400": "Чистая прибыль", "1600": "Активы", "1300": "Капитал"}
    summary = []
    compact = []
    for j, (code, label) in enumerate(labels.items()):
        x = 134 + j * 137
        parts.append(f'<text class="category" text-anchor="middle" x="{x}" y="226">{label}</text>')
        cells = []
        for i, period in enumerate((year - 1, year)):
            v = values.get((code, period))
            val = fmt(v) if v is not None else "—"
            if v and val in ("0", "-0"):
                val = f"{v:.3g}".replace(".", ",")
            cells.append(f'<td class="num">{val}</td>')
            cx = x + (26 if i else -26)
            summary.append(f"{label} {period}: {val}")
            if v:
                pos = min(y(0), y(v))
                height = abs(y(v) - y(0))
                parts.append(
                    f'<rect x="{cx - 16}" y="{pos}" width="32" height="{height}" '
                    f'rx="{min(4, height / 2)}" '
                    f'fill="{"#00886b" if i else "#a5dfcb"}"><title>{period} · '
                    f"{money(v * 1e6)}</title></rect>"
                )
            ty = y(v or 0) + (15 if v and v < 0 else -8)
            parts.append(f'<text class="value" text-anchor="middle" x="{cx}" y="{ty}">{val}</text>')
        compact.append(f"<tr><td>{label}</td>{''.join(cells)}</tr>")
    return f"""<div class="legend"><b>{source} · млн ₽</b><span></span><i></i>{year - 1}<i>
      </i>{year}</div>
    <table class="compact"><tr><th>Строка</th><th class="num">{year - 1}</th>
      <th class="num">{year}</th></tr>
    {"".join(compact)}</table><div class="scroll"><svg class="plot" viewBox="0 0 624 236" role="img"
    aria-label="{" • ".join(summary)}">{"".join(parts)}</svg></div>"""


def gauge(counts, *, registry_document=False):
    total = counts["compared"] + counts["unavailable"]
    matched = counts["matched"]
    caption = "совпало"
    if registry_document and total:
        noun = "значения" if total == 1 else "значений"
        verb = "совпадает" if matched == 1 else "совпадают"
        caption = f"{noun} одной публикации {verb}"
    segments = []
    for i in range(60):
        angle = pi * (1 + i / 59)
        tone = "neutral"
        if total:
            if i < round(60 * matched / total):
                tone = "green"
            elif i < round(60 * counts["compared"] / total):
                tone = "red"
        segments.append(
            f'<path class="{tone}" d="M{132 + 91 * cos(angle)} {124 + 91 * sin(angle)} '
            f'L{132 + 112 * cos(angle)} {124 + 112 * sin(angle)}"/>'
        )
    return f"""<div class="meter">
      <svg viewBox="0 0 264 132" aria-hidden="true">{"".join(segments)}</svg>
      <div><b>{matched if total else "—"}</b>{f" из {total}" if total else ""}</div>
      <small>{caption}</small></div>
      <div class="stat"><i></i>Совпадения<b>{matched}</b></div>
      <div class="stat"><i></i>Расхождения<b>{counts["mismatched"]}</b></div>
      <div class="stat"><i></i>Без сверки<b>{counts["unavailable"]}</b></div>"""


ROLES = {
    "third_party": "Третье лицо",
    "plaintiff": "Истец",
    "defendant": "Ответчик",
    "unknown": "Не установлена",
}


def court_cards(facts, acts):
    blocks = []
    for raw in facts:
        f = display_fact(raw)
        verified = f["identity_status"] == "verified"
        review = f.get("review_required") or not verified
        link = f["source_url"]
        source = (
            f'<a href="{escape(link)}" target="_blank" rel="noopener">Открыть решение '
            f"{icon('external')}</a>"
            if link.startswith("https://")
            else escape(f["source_id"])
        )
        refs = []
        fields = {
            "company_role": "Роль",
            "identity_status": "ИНН",
            "claim_amount_rub": "Требования",
            "awarded_against_target_rub": "Взыскание",
            "outcome": "Исход",
        }
        for k, citation in f.get("evidence", {}).items():
            refs.append(
                f"<p>{fields[k]} · абзац {int(citation['paragraph'])}</p>"
                f"<blockquote>{escape(citation['quote'])}</blockquote>"
            )
        origin = (
            "Цитаты нашёл локальный парсер"
            if f.get("extraction_mode") == "legacy"
            else "Цитаты из акта"
        )
        evidence = (
            f"<details><summary>{origin}</summary>" + "".join(refs) + "</details>" if refs else ""
        )
        if f["case_number"] in acts:
            text = acts[f["case_number"]]
            paragraphs = "".join(
                f"<li>{escape(line.strip())}</li>" for line in text.splitlines() if line.strip()
            )
            evidence += f"<details><summary>Текст из досье</summary><ol>{paragraphs}</ol></details>"
        note = (
            "ИНН не подтверждён"
            if not verified
            else "Нужна проверка"
            if review
            else "ИНН подтверждён"
        )
        outcome = "Нужна проверка" if review else escape(f["outcome"])
        amount = "Не подтверждено" if review else money(f["awarded_against_target_rub"])
        if f.get("decision_date"):
            note = f"{f['decision_date']} · {note}"
        blocks.append(f"""<article class="case"><b>№ {escape(f["case_number"])}</b>
          <p>{escape(f["instance"].capitalize())} · {escape(note)}</p>
          <div class="stat">Роль компании<b>{ROLES[f["company_role"]]}</b></div>
          <div class="stat">Сумма иска<b>{money(f["claim_amount_rub"])}</b></div>
          <div class="stat">Исход<b>{outcome}</b></div>
          <div class="stat">Взыскание<b>{amount}</b></div>
          {evidence}<footer>{source}</footer></article>""")
    return "".join(blocks) or (
        '<p class="empty">Акты не приложены. Автоматический поиск по картотеке не выполнялся.</p>'
    )


def review_focus(result):
    """На первом экране — проверяемое расхождение и ближайшее действие аналитика."""
    codes = {i["code"] for i in result["escalations"]}
    history = (result.get("girbo_history") or {}).get("comparisons", [])
    differences = [r for r in history if r["status"] == "mismatch"]
    mismatches = [r for r in result["reconciliation"] if r["status"] == "mismatch"]
    href, action = "#reconciliation", "Открыть сверку"
    if "FOREIGN_INN_DOCUMENT" in codes:
        title = "ИНН в документе не совпадает с заявкой"
        detail = "Сверка заблокирована. Запросите отчётность нужной компании."
    elif "UNVERIFIED_INN" in codes:
        title = "Не удалось установить ИНН компании в отчётности"
        detail = "Сверка заблокирована. Проверьте титульный лист и реквизиты компании."
    elif "FINANCIAL_UNIT_UNVERIFIED" in codes:
        title = "Не удалось подтвердить единицу измерения"
        detail = "Проверьте масштаб сумм в документе. Эти данные исключены из сверки."
    elif any(c.startswith("UNGROUNDED_VALUE:") for c in codes):
        title = "Часть сумм не подтверждена документом"
        detail = "Эти суммы исключены из сверки. Проверьте год и исходные строки."
        href, action = "#risk", "Проверить строки"
    elif codes & {"FINANCIAL_COLUMN_AMBIGUOUS", "FINANCIAL_VALUE_CONFLICT"}:
        title = "В отчётности есть неоднозначные значения"
        detail = "Спорные ячейки исключены из сверки. Проверьте исходные строки и подписи годов."
        href, action = "#risk", "Проверить строки"
    elif "OCR_REQUIRED" in codes:
        title = "В документе нет доступного текста"
        detail = "Для сверки потребуется текстовая версия или проверенная расшифровка скана."
        href, action = "#risk", "Открыть вопросы"
    elif mismatches:
        row = max(mismatches, key=lambda x: abs(x["delta_rub"]))
        title = f"{row['metric']} за {row['period']} год · разница {money(abs(row['delta_rub']))}"
        detail = "Сверьте сумму в документе с реестром и запросите объяснение расхождения."
    elif differences:
        row = max(differences, key=lambda x: abs(x["delta_rub"]))
        difference = money(abs(row["delta_rub"])).replace(",00 ₽", " ₽")
        title = f"Расхождение между годовыми отчётами на {difference}"
        detail = f"{row['metric']} за {row['period']} год. Уточните причину изменения суммы."
        href, action = "#history", "Сравнить отчёты"
    elif any(c["review_required"] for c in result["court_facts"]):
        title = "Судебный акт требует проверки"
        detail = "Уточните состав участников и основание суммы перед подготовкой заключения."
        href, action = "#court", "Перейти к делу"
    elif "NO_FINANCIAL_DATA" in codes:
        title = "Для сверки недостаточно подтверждённых данных"
        detail = "Проверьте документы и доступность источников."
        href, action = "#sources", "Проверить источники"
    else:
        return ""
    return f"""<div class="focus-note">{icon("risk")}<div><strong>{escape(title)}</strong>
        <span>{escape(detail)}</span></div><a href="{href}">{action} {icon("arrow")}</a></div>"""
