"""Автономный просмотр сравнения на 30 судебных решениях."""

from functools import lru_cache
from html import escape
from pathlib import Path
from urllib.parse import urlencode

from creditlens.contracts import court_paragraphs
from creditlens.court_control import AWARD, COSTS
from creditlens.court_report import EXTRA
from creditlens.court_report import report as build_report
from creditlens.courts30 import DATA, load
from creditlens.dashboard import ROLES, icon, money

STYLE = Path(__file__).with_name("courts.css").read_text(encoding="utf-8")
LABELS = {
    **ROLES,
    "granted": "Удовлетворён",
    "denied": "Отказано",
    "partially_granted": "Удовлетворён частично",
    "terminated_and_denied": "Частично прекращён, в остальном отказ",
    "awarded_unspecified": "Взыскано, без уточнения",
    "unknown": "Не определено",
    "verified": "Подтверждён",
    "unverified": "Не подтверждён",
    "mismatch": "Другой ИНН",
}
FIELDS = {
    "awarded_against_target_rub": "Взыскано по иску",
    "outcome": "Исход иска",
    "company_role": "Роль компании",
    "identity_status": "ИНН",
}
METRICS = {**FIELDS, "outcome_and_amount": "Исход и сумма", "all_four": "Все четыре поля"}


@lru_cache(maxsize=1)
def _dataset():
    return build_report()


@lru_cache(maxsize=1)
def _original():
    return load(DATA / "qwen_demo.json")


def _results(row):
    body = []
    for key, title in {**FIELDS, COSTS: "Судебные расходы"}.items():

        def display(val, key=key):
            if val is None:
                return "Нет ответа"
            return money(val) if key in (AWARD, COSTS) else LABELS[val]

        cells = [
            f'<td>{title}</td><td data-label="Разметка Якова">'
            f"<b>{display(row['expected'][key])}</b></td>"
        ]
        for col, name in (("parser", "Парсер ЧП3"), ("qwen", "Qwen 27B")):
            if key not in row[col]["observed"]:
                cells.append(f'<td data-label="{name}">Не извлекает</td>')
                continue
            value = row[col]["observed"][key]
            mismatch = row[col]["matches"][key] is False
            tag = "<small>Расхождение</small>" if mismatch else ""
            cells.append(
                f'<td data-label="{name}" class="{"wrong" if mismatch else ""}">'
                f"<span>{display(value)}{tag}</span></td>"
            )
        body.append("<tr>" + "".join(cells) + "</tr>")
    return f"""<div class="scroll"><table class="comparison"><thead><tr>
      <th>Показатель</th><th>Разметка Якова</th><th>Парсер ЧП3</th><th>Qwen 27B</th>
      </tr></thead><tbody>{"".join(body)}</tbody></table></div>"""


def _trace(row):
    records = []
    for i, attempt in enumerate(row["attempts"]):
        selected = " · в таблице" if row["chosen"] == i else ""
        notes = " ".join(attempt["check"]["issues"]) or "Замечаний к формату и цитатам нет."
        records.append(f"<b>Ответ {i + 1}{selected}</b><p>{escape(notes)}</p>")
    if row["changes"]:
        records.append("<b>После разбора ошибок</b><p>" + escape(" ".join(row["changes"])) + "</p>")
    for item in _original():
        if item["case_number"] == row["case_number"]:
            records.append(
                f"<b>Пример из архива Михаила</b><p>Сумма {money(item[AWARD])} совпала. "
                "Модель ошибочно подтвердила скрытый ИНН. В новом прогоне ИНН отмечен как "
                "неподтверждённый.</p>"
            )
    return (
        '<details class="attempts"><summary>Как получен результат</summary>'
        + "".join(records)
        + "</details>"
    )


def _checks(row):
    updated = row["revision"]
    model = updated["raw"]
    check = updated["check"]
    parts = []
    if row.get("method") == "rule":
        components = " + ".join(money(v) for v in model["components_rub"])
        bases = ", ".join(money(v) for v in row["bases"])
        parts.append(f"""<div class="warning"><b>Перепроверить сумму</b>
          <p>Qwen учла {bases} как отдельное взыскание. Это база для будущей неустойки.</p>
          <p>Повторный ответ модели не исправил ошибку.</p></div>
          <div class="calculation"><b>Расчёт контролёра после доработки</b>
          <p>{components}</p><strong class="total">= {money(model[AWARD])}</strong>
          <small>Предварительная сумма для ручной проверки</small></div>""")
    for item in row["arithmetic"]:
        conflict = item["difference_rub"]
        calc = " + ".join(money(v) for v in item["components_rub"])
        parts.append(f"""<div class="{"warning" if conflict else "calculation"}">
          <b>Абзац {item["paragraph"]} ·
            {"Проверить расхождение" if conflict else "Итог совпал"}</b>
          <p>В тексте {money(item["stated_total_rub"])}</p>
          <p>{calc} = {money(item["components_total_rub"])}</p>
          {f"<strong>Разница {money(conflict)}</strong>" if conflict else ""}</div>""")
    if (
        updated["review_required"]
        and row.get("method") != "rule"
        and not check.get("source_conflict")
    ):
        reasons = " ".join(check["manual"] + check["issues"])
        parts.append(f'<div class="warning"><b>Ручная проверка</b><p>{escape(reasons)}</p></div>')
    if updated["matches"]["quote"]:
        parts.append("<p>Цитата дословно совпала с текстом резолюции.</p>")
    links = [
        f'<a href="#p{model[k]}">{label} · {model[k]}</a>'
        for k, label in (
            ("party_paragraph", "Роль"),
            ("outcome_paragraph", "Исход"),
            ("paragraph", "Сумма" if model[AWARD] else "Основание"),
        )
    ]
    parts.append('<div class="sources">' + " ".join(links) + "</div>")
    if row["changes"] and not row.get("bases"):
        parts.append("<small>Ссылки уточнены после разбора ошибок.</small>")
    if not updated["matches"]["party_paragraph"]:
        parts.append("<p>Абзац о роли компании отличается от выбранного в разметке.</p>")
    parts.append(_trace(row))
    return "".join(parts)


def _paragraphs(case, act, row):
    refs = case["evidence_paragraphs"]
    selected = set(refs["role_and_identity"] + refs["disposition"] + refs["context"])
    selected.update(r["paragraph"] for r in row["arithmetic"])
    model = row["revision"]["raw"]
    selected.update(model[k] for k in ("party_paragraph", "outcome_paragraph", "paragraph"))
    blocks = []
    for n, line in enumerate(court_paragraphs(act), 1):
        content = escape(line)
        if n == model.get("paragraph") and model.get("quote") and model["quote"] in line:
            quote = escape(model["quote"])
            content = content.replace(quote, f"<mark>{quote}</mark>", 1)
        blocks.append(
            f'<div class="para" id="p{n}"><a href="#p{n}">{n}</a><div>{content}</div></div>'
        )
    # Ссылки из выдержек открывают нужный абзац в полном тексте с помощью :target.
    excerpts = "".join(blocks[i - 1].replace(f' id="p{i}"', "") for i in sorted(selected))
    excerpts = excerpts.replace("<mark>", '<mark id="quote">', 1)
    return f"""<section class="card" id="quotes"><h2>Абзацы решения</h2>
      <p>Цитата выделена жёлтым. Нажмите номер абзаца, чтобы открыть его в полном тексте.</p>
      {excerpts}</section>
      <section class="card fulltext"><a href="#full" id="full">Показать весь текст решения</a>
      <div class="all-lines"><h2>Текст из набора</h2>{"".join(blocks)}</div></section>"""


def _metrics(report, query):
    results = report["summary"]

    def table(group):
        body = []
        for key, title in {**METRICS, **EXTRA}.items():
            cells = []
            for col in ("parser", "first", "qwen"):
                stats = results[col][group]["metrics"].get(key)
                text = f"{stats['correct']} из {stats['total']}" if stats else "—"
                cells.append(f"<td>{text}</td>")
            body.append(f"<tr><td>{title}</td>{''.join(cells)}</tr>")
        return f"""<div class="scroll"><table><tr><th>Показатель</th><th>Парсер ЧП3</th>
          <th>Qwen · первый ответ</th><th>Qwen · после проверки</th></tr>{"".join(body)}</table>
            </div>"""

    retries = [r for r in report["cases"] if r["split"] == "held_out" and len(r["attempts"]) > 1]
    chosen = sum(r["chosen"] == 1 for r in retries)
    original = results["qwen"]["held_out"]
    updated = results["revision"]["held_out"]
    diag = report["diagnostic"]["held_out"]
    total = diag["cases"]
    rules = len(diag["rules_correct"])
    return f"""<section class="card" id="scores"><h2>Совпадения с разметкой · дела 11–30</h2>
      <p>Для сравнения сохранён исходный парсер ЧП3. В форме собственного акта работает новая
        версия.
      Прочерк означает, что парсер не извлекает поле.</p>
      {table("held_out")}
      <p>Контролёр запросил повторный ответ в {len(retries)} делах и выбрал его в {chosen} из них.
      На ручную проверку отправлено {original["manual"]} из 20 дел. Пропущенную ошибку в сумме
        можно увидеть
      в <a href="?{query}case=29">деле «Аркады»</a>.</p>
      <p>После доработки на этих же данных исход и сумма совпали в
        {updated["metrics"]["outcome_and_amount"]["correct"]} из 20 дел.
      Это повторная проверка на знакомом наборе. Автоматически принято {total - updated["manual"]}
        из {total} дел,
      для остальных требуется аналитик.</p>
      <h3>Что можно получить без модели</h3>
      <p>После разбора ошибок мы отдельно проверили правила, которые ищут должника и сумму в
        резолютивной части.
      Исход и сумма совпали в <b>{rules} из {total}</b> дел. Правила написаны после просмотра
        решений.
      Их результаты не участвуют в проверке досье.</p>
      <p>В {diag["defendants"]} из {total} дел компания выступала ответчиком, в
        {diag["unverified"]} из {total}
      её ИНН не подтверждён. На этой группе сложно оценить распознавание других ролей и открытого
        ИНН.</p>
      <details><summary>Дела 1–10 · настройка запроса</summary>{table("development")}</details>
      <p>Группы разделены по решениям. Компании могут повторяться. Подтверждение ИНН означает
        наличие номера в тексте акта.</p>
      </section>"""


def render_courts(index, brand, css, *, back=None):
    _, cases, _ = _dataset()
    title = escape(cases[index - 1]["case_number"])
    context = dict(zip(("dossier", "mode"), back, strict=False)) if back else {}
    query = escape(urlencode(context))
    home = "/?" + query if query else "/"
    view = case_view(index, context)
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>CreditLens · {title}</title><style>{css}{STYLE}</style></head>
    <body class="courts">
    <header>{brand}<a href="{home}">К досье</a><a href="#scores">Результаты</a>
    <a class="btn" href="/court" target="_blank" rel="noopener">Свой акт</a></header>
    {view}</body></html>"""


def case_view(index, context=None):
    acts, cases, report = _dataset()
    case, row = cases[index - 1], report["cases"][index - 1]
    expected = case["expected"]
    act = acts[case["case_number"]]
    options = "".join(
        f'<option value="{c["id"]}" {"selected" if index == c["id"] else ""}>'
        f"{c['id']:02} · {escape(c['target'])} · {escape(c['case_number'])}</option>"
        for c in cases
    )
    tags = [
        "Солидарное взыскание" if expected["joint_and_several"] else "",
        "Есть дальнейшие начисления" if expected["ongoing_accrual"] else "",
    ]
    subtitle = "Настройка" if case["split"] == "development" else "Отложенное дело"
    qwen = "Qwen3.8 27B · " + ("первый ответ" if not row["chosen"] else "повторный ответ")
    if len(row["attempts"]) == 2:
        qwen += " · две попытки"
    note = f"<b>Комментарий к разметке</b><p>{escape(case['note'])}</p>" if case["note"] else ""
    hidden = "".join(
        f'<input type="hidden" name="{k}" value="{escape(v)}">' for k, v in (context or {}).items()
    )
    query = escape(urlencode(context)) + "&amp;" if context else ""
    examples = (
        (1, "Два ответчика"),
        (10, "Ошибка в сумме"),
        (16, "Судебные расходы"),
        (25, "Солидарное взыскание"),
        (26, "Отказ в ходатайстве"),
        (29, "База неустойки"),
    )
    links = "".join(f'<a href="?{query}case={i}">{label}</a>' for i, label in examples)
    return f"""<main>
    <div class="heading"><div class="company-icon">{icon("court")}</div>
    <div><h1>Судебные решения</h1><div class="subtitle">30 дел · первая инстанция · без сети</div>
      </div>
    <form action="?">{hidden}<select aria-label="Судебное дело" name="case">{options}</select>
    <button type="submit">Открыть</button></form></div>
    <div class="examples">{links}</div>
    <div class="panels"><section class="card"><div class="title">
    <h2>{escape(case["target"])}</h2><span class="badge b-ok">{subtitle} · {index:02}</span></div>
    <p><a href="{escape(act["source_url"])}" target="_blank" rel="noopener">№
      {escape(case["case_number"])} ↗</a>
    · {act["date"]}</p>
    {_results(row)}<small>{qwen}</small>
    <footer>{note}
    <p>{" · ".join(filter(None, tags))}</p></footer></section>
    <section class="card"><h2>Проверка по тексту</h2>{_checks(row)}
    <a class="btn outline" href="#quote">Показать цитату {icon("arrow")}</a></section></div>
    {_paragraphs(case, act, row)}{_metrics(report, query)}
    <p>Суммы относятся к представленному акту. Обжалование и исполнение не проверялись.</p>
      </main>"""
