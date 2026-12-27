"""Автономный просмотр сравнения на 30 судебных решениях."""
from functools import lru_cache
from html import escape
from pathlib import Path

from creditlens.contracts import court_paragraphs
from creditlens.courts30 import DATA, compare, load, load_dataset
from creditlens.dashboard import ROLES, icon, money


STYLE = Path(__file__).with_name("courts.css").read_text(encoding="utf-8")
LABELS = {
    **ROLES, "granted": "Удовлетворён", "denied": "Отказано",
    "partially_granted": "Удовлетворён частично", "terminated_and_denied": "Частично прекращён, в остальном отказ",
    "awarded_unspecified": "Взыскано, без уточнения", "unknown": "Не определено",
    "verified": "Подтверждён", "unverified": "Не подтверждён", "mismatch": "Другой ИНН",
}
FIELDS = {"awarded_against_target_rub": "Взыскано по иску", "outcome": "Исход иска",
          "company_role": "Роль компании", "identity_status": "ИНН"}
METRICS = {**FIELDS, "outcome_and_amount": "Исход и сумма", "all_four": "Все четыре поля"}


@lru_cache(maxsize=1)
def _dataset():
    acts, cases = load_dataset()
    return acts, cases, compare(acts, cases, load(DATA / "qwen_demo.json"))


def _results(row):
    has_model = row["qwen"]["raw"] is not None
    cols = ("parser", "qwen") if has_model else ("parser",)
    body = []
    for key, title in FIELDS.items():
        def display(val):
            if val is None:
                return "Нет ответа"
            return money(val) if key == "awarded_against_target_rub" else LABELS[val]

        cells = [f'<td>{title}</td><td data-label="Разметка Якова"><b>{display(row["expected"][key])}</b></td>']
        for col in cols:
            value = row[col]["observed"][key]
            mismatch = row[col]["matches"][key] is False
            tag = '<small>Расхождение</small>' if mismatch else ''
            name = "Парсер" if col == "parser" else "Qwen 27B"
            cells.append(f'<td data-label="{name}" class="{"wrong" if mismatch else ""}">'
                         f'<span>{display(value)}{tag}</span></td>')
        body.append('<tr>' + ''.join(cells) + '</tr>')
    return f"""<div class="scroll"><table class="comparison"><thead><tr>
      <th>Показатель</th><th>Разметка Якова</th><th>Парсер</th>{'<th>Qwen 27B</th>' if has_model else ''}
      </tr></thead><tbody>{''.join(body)}</tbody></table></div>"""


def _checks(row):
    checks = row["control"]
    parts = []
    if row["qwen"]["raw"]:
        quote_ok = row["qwen"]["citation_status"] == "verbatim_in_disposition"
        paragraph = row["qwen"]["raw"]["paragraph"]
        if quote_ok:
            parts.append(f'<p>Цитата о взыскании совпадает с текстом абзаца {paragraph} резолюции.</p>')
        if checks["prediction_errors"]:
            problems = {e.split(":")[0] for e in checks["prediction_errors"]}
            explanations = {
                "identity_status": "Модель подтвердила ИНН, хотя в цитате он скрыт.",
                "company_role": "Отдельной цитаты для роли нет.",
                "outcome": "Исход иска не указан.",
                "awarded_against_target_rub": "Проверьте сумму взыскания.",
            }
            detail = " ".join(text for key, text in explanations.items() if key in problems)
            parts.append(f'<div class="warning"><b>Ответ модели требует проверки</b><p>{detail}</p></div>')
    for item in checks["arithmetic"]:
        conflict = item["difference_rub"]
        calc = " + ".join(money(v) for v in item["components_rub"])
        parts.append(f"""<div class="{'warning' if conflict else 'calculation'}">
          <b>Абзац {item['paragraph']} · {'Проверить расхождение' if conflict else 'Итог совпал'}</b>
          <p>В тексте {money(item['stated_total_rub'])}</p>
          <p>{calc} = {money(item['components_total_rub'])}</p>
          {f'<strong>Разница {money(conflict)}</strong>' if conflict else ''}</div>""")
    if not checks["arithmetic"]:
        parts.append("<p>В резолюции не найдено перечисление с явным итогом для автоматической сверки.</p>")
    return "".join(parts)


def _paragraphs(case, act, row):
    refs = case["evidence_paragraphs"]
    selected = set(refs["role_and_identity"] + refs["disposition"] + refs["context"])
    selected.update(r["paragraph"] for r in row["control"]["arithmetic"])
    model = row["qwen"]["raw"] or {}
    blocks = []
    for n, line in enumerate(court_paragraphs(act), 1):
        content = escape(line)
        if n == model.get("paragraph") and model.get("quote") and model["quote"] in line:
            quote = escape(model["quote"])
            content = content.replace(quote, f"<mark>{quote}</mark>", 1)
        blocks.append(f'<div class="para" id="p{n}"><a href="#p{n}">{n}</a><div>{content}</div></div>')
    # Ссылки из выдержек открывают нужный абзац в полном тексте с помощью :target.
    excerpts = "".join(blocks[i-1].replace(f' id="p{i}"', "") for i in sorted(selected))
    return f"""<section class="card" id="quotes"><h2>Абзацы решения</h2>
      <p>Фрагменты выбраны по разметке и проверке сумм. Нажмите номер абзаца для перехода к полному тексту.</p>
      {excerpts}</section>
      <section class="card fulltext"><a href="#full" id="full">Показать весь текст решения</a>
      <div class="all-lines"><h2>Текст из набора</h2>{''.join(blocks)}</div></section>"""


def _metrics(report):
    results = report["summary"]["parser"]
    body = []
    for key, title in METRICS.items():
        cells = ''.join(f'<td>{r["metrics"][key]["correct"]} из {r["cases"]}</td>' for r in results.values())
        body.append(f"<tr><td>{title}</td>{cells}</tr>")
    return f"""<section class="card" id="scores"><h2>Парсер · совпадения с разметкой</h2>
      <div class="scroll"><table><tr><th>Показатель</th><th>Настройка · 1–10</th>
      <th>Отложенные · 11–30</th><th>Все дела</th></tr>{''.join(body)}</table></div>
      <p>Набор разделён по решениям. Компании могут повторяться. На отложенных делах нет поштучных ответов Qwen.</p>
      </section>"""


def render_courts(index, brand, css):
    acts, cases, report = _dataset()
    case, row = cases[index-1], report["cases"][index-1]
    expected = case["expected"]
    act = acts[case["case_number"]]
    options = "".join(f'<option value="{c["id"]}" {"selected" if index == c["id"] else ""}>'
                      f'{c["id"]:02} · {escape(c["target"])} · {escape(c["case_number"])}</option>' for c in cases)
    tags = ["Солидарное взыскание" if expected["joint_and_several"] else "",
            "Есть дальнейшие начисления" if expected["ongoing_accrual"] else ""]
    subtitle = "Настройка" if case["split"] == "development" else "Отложенное дело"
    qwen = ("Сохранённый ответ Qwen 27B. Цитата модели выделена в тексте."
            if row["qwen"]["raw"] else "Ответ модели для этого дела не приложен.")
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>CreditLens · {escape(case["case_number"])}</title><style>{css}{STYLE}</style></head>
    <body class="courts">
    <header>{brand}<a href="/">К досье</a><a href="#scores">Метрики парсера</a></header>
    <main>
    <div class="heading"><div class="company-icon">{icon("court")}</div>
    <div><h1>Судебные решения</h1><div class="subtitle">30 дел · первая инстанция · без сети</div></div>
    <form action="/courts"><select aria-label="Судебное дело" name="case">{options}</select>
    <button type="submit">Открыть</button></form></div>
    <div class="examples"><a href="/courts?case=1">Два ответчика</a><a href="/courts?case=10">Ошибка в сумме</a>
    <a href="/courts?case=16">Судебные расходы</a><a href="/courts?case=25">Солидарное взыскание</a>
    <a href="/courts?case=26">Отказ в ходатайстве</a></div>
    <div class="panels"><section class="card"><div class="title">
    <h2>{escape(case["target"])}</h2><span class="badge b-ok">{subtitle} · {index:02}</span></div>
    <p><a href="{escape(act['source_url'])}" target="_blank" rel="noopener">№ {escape(case['case_number'])} ↗</a>
    · {act['date']}</p>
    {_results(row)}<small>{qwen}</small>
    <footer><b>Комментарий к разметке</b><p>{escape(case['note'])}</p>
    Судебные расходы с компании · <b>{money(expected["court_costs_against_target_rub"])}</b>
    <p>{' · '.join(filter(None,tags))}</p></footer></section>
    <section class="card"><h2>Проверка по тексту</h2>{_checks(row)}
    <a class="btn outline" href="#quotes">Перейти к абзацам {icon('arrow')}</a></section></div>
    {_paragraphs(case,act,row)}{_metrics(report)}
    <p>Суммы относятся к представленному акту. Обжалование и исполнение не проверялись.</p></main></body></html>"""
