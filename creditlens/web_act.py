"""Один произвольный акт. Этот экран не читает эталонную разметку и кэш экспериментов."""

from __future__ import annotations

from html import escape

from creditlens.contracts import court_paragraphs
from creditlens.court_policy import display_fact
from creditlens.dashboard import ROLES, icon, money
from creditlens.llm_extract import DEFAULT_LLM_MODEL, DEFAULT_PROVIDER

_SAMPLE = {
    "company": "ООО «Пример-А»",
    "inn": "7800000010",
    "case_number": "SYNTH-01",
    "court_text": """Ответчик: ООО «Пример-А» (ИНН 7800000010).
Сумма исковых требований составляет 10 000 000 руб.
РЕШИЛ:
Взыскать с ООО «Пример-А» 3 000 000 руб. В остальной части иска отказать.""",
}
_LABELS = {
    "company_role": "Роль",
    "identity_status": "ИНН",
    "claim_amount_rub": "Требования",
    "outcome": "Исход",
    "awarded_against_target_rub": "Взыскание",
}


def court_fields(values=None, *, required=False):
    v = values or {}
    return f"""<label for="company">Компания как в тексте акта</label>
      <input id="company" name="company" maxlength="180" {"required" if required else ""}
        value="{escape(v.get("company", ""))}" placeholder="ООО «Пример»">
      <label for="case_number">Номер дела · если известен</label>
      <input id="case_number" name="case_number" value="{escape(v.get("case_number", ""))}"
        maxlength="60" placeholder="А40-12345/2025">
      <label for="court_file">Один акт · текстовый PDF или TXT</label>
      <input id="court_file" name="court_file" type="file" accept=".pdf,.txt">
      <label for="court_text">Или вставьте текст решения</label>
      <textarea id="court_text" name="court_text" rows="6" maxlength="120000"
        placeholder="Укажите состав сторон и резолютивную часть"
        >{escape(v.get("court_text", ""))}</textarea>"""


def _form(sample, values=None):
    fields = _SAMPLE if sample else (values or {})
    hint = (
        "<strong>Вымышленное дело для проверки парсера.</strong> Измените сумму или скройте ИНН "
        "в тексте."
        if sample
        else 'Начните с файла или <a href="/court?example=1">заполните учебный пример</a>.'
    )
    if values:
        hint = "Исправьте текст или очистите его перед загрузкой другого файла."
    return f"""<div class="panels"><section class="card"><h2>Проверяемая компания</h2><p>{hint}</p>
      <form method="post" action="/court" enctype="multipart/form-data">
        <label for="inn">ИНН юридического лица</label>
        <input id="inn" name="inn" inputmode="numeric" pattern="[0-9]{{10}}" placeholder="10 цифр"
            required value="{escape(fields.get("inn", ""))}">
        {court_fields(fields, required=True)}
        <label for="mode">Способ разбора</label>
        <select id="mode" name="mode">
          <option value="deterministic">Локальный парсер · без сети</option>
          <option value="llm">Модель · {escape(DEFAULT_LLM_MODEL)}</option>
        </select>
        <p class="hint">В режиме модели текст, ИНН и название компании передаются на сервер
        {escape(DEFAULT_PROVIDER)}. Используйте опубликованные или вымышленные данные.</p>
        <button type="submit">Разобрать решение</button>
      </form></section>
      <section class="card"><h2>Что будет проверено</h2>
      <p>Посмотрим, кем компания выступает в деле, подтверждён ли её ИНН и какая сумма взыскана
        именно с неё.</p>
      <p>Для надёжного вывода нужны участники и текст после «РЕШИЛ». Если основания неясны, сумму
        оставим на проверку.</p>
      <p>Каждая непустая строка считается абзацем. Для PDF нумеруются строки извлечённого текста.
        Лимит загрузки — 12 МБ, 100 страниц, 120 000 символов. Сканы требуют распознавания.</p>
      <p>Запросов в ФНС и автоматического поиска дел здесь нет.</p>
      <a href="/courts">Сравнение на 30 решениях →</a></section></div>"""


def _result(result):
    fact = display_fact(result["court_facts"][0])
    number = fact["case_number"]
    lines = court_paragraphs({"text": result["uploaded_acts"][number]})
    manual = fact["review_required"]
    status = "Нужна проверка" if manual else "Проверено по тексту"
    direct = fact["extraction_mode"] == "deterministic"
    method = "Локальный парсер" if direct else escape(result["llm_model"] or "Модель")
    amount = "Не подтверждено" if manual else money(fact["awarded_against_target_rub"])
    identity = {"verified": "Подтверждён", "mismatch": "Другой ИНН"}.get(
        fact["identity_status"], "Не подтверждён"
    )
    outcome = fact["outcome"] if fact["outcome"] not in ("unknown", "") else "Не установлен"
    values = {
        "company_role": ROLES.get(fact["company_role"], "Не установлена"),
        "identity_status": identity,
        "claim_amount_rub": money(fact["claim_amount_rub"]),
        "outcome": outcome,
        "awarded_against_target_rub": amount,
    }
    refs = {}
    rows = []
    for key, label in _LABELS.items():
        citation = fact["evidence"].get(key)
        ref = ""
        if citation:
            n, quote = citation["paragraph"], citation["quote"]
            if 1 <= n <= len(lines) and quote in lines[n - 1]:
                ref = f'<a href="#p{n}">Абз. {n}</a>'
                if n not in refs or key == "awarded_against_target_rub":
                    refs[n] = quote
        rows.append(f"<tr><td>{label}</td><td><b>{escape(values[key])}</b></td><td>{ref}</td></tr>")
    blocks = []
    for n, line in enumerate(lines, 1):
        content = escape(line)
        if n in refs:
            quote = escape(refs[n])
            content = content.replace(quote, f"<mark>{quote}</mark>", 1)
        blocks.append(
            f'<div class="para" id="p{n}"><a href="#p{n}">{n}</a><div>{content}</div></div>'
        )
    warnings = []
    if fact["extraction_mode"] == "unavailable":
        warnings.append(
            "Сервер модели не вернул результат. Проверьте подключение или выберите локальный "
            "парсер."
        )
    if fact["identity_status"] != "verified":
        warnings.append("ИНН компании не подтверждён. Связь с заёмщиком требует проверки.")
    if fact["evidence_errors"]:
        warnings.append("Не все выводы подтверждены цитатами. Проверьте абзацы решения.")
    for item in result["escalations"]:
        if item["code"] in ("COURT_AMOUNT_CONFLICT", "COURT_ACCRUAL_BASE"):
            warnings.append(item["detail"])
    if manual and not warnings:
        warnings.append("Сверьте роль компании, исход и основание суммы в резолютивной части.")
    detail = "".join(f"<p>{escape(reason)}</p>" for reason in warnings)
    calls = result["telemetry"]["llm_calls_live"]
    extra = f" · запросов к модели {calls}" if not direct else ""
    fields = dict(
        inn=result["target_inn"],
        company=result["company_name"],
        case_number=number if number != "Без номера" else "",
        court_text=result["uploaded_acts"][number],
    )
    explanation = (
        f'<div class="warning">{detail}</div>'
        if detail
        else "<p>Сумма и роль компании подтверждены фрагментами ниже.</p>"
    )
    return f"""<div class="panels act-result"><section class="card">
       <div class="title"><h2>{escape(result["company_name"])}</h2>
       <span class="badge {"b-warn" if manual else "b-ok"}">{status}</span></div>
       <p>ИНН {escape(result["target_inn"])} · Дело {escape(number)}</p>
       <table class="act-facts"><tbody>{"".join(rows)}</tbody></table>
       <small>{method}{extra}</small>
       <p>Исход по одному акту. Обжалование и исполнение не проверялись.</p>
       <a class="btn" href="/court">Другой акт</a>
       </section><section class="card"><h2>Проверка оснований</h2>
       {explanation}
       <p>Ссылки в таблице ведут к дословным выдержкам. Проверьте, кому присуждена каждая сумма.</p>
       <a class="btn" href="#decision">Читать решение {icon("arrow")}</a></section></div>
       <details class="card" id="edit-act"><summary>Изменить данные и проверить ещё раз</summary>
       {_form(False, fields)}</details>
       <section class="card" id="decision"><h2>Текст акта</h2>{"".join(blocks)}</section>"""


def render_act(brand, css, *, result=None, error="", sample=False, values=None):
    title = "Разбор судебного решения" if result else "Своё судебное решение"
    body = _result(result) if result else _form(sample, values)
    alert = f'<div role="alert" class="warning">{escape(error)}</div>' if error else ""
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>CreditLens · {title}</title><style>{css}</style></head>
    <body class="courts act"><header>{brand}<a href="/">К досье</a>
      <a href="/courts">Все 30 решений</a></header>
    <main><div class="heading"><div class="company-icon">{icon("court")}</div><h1>{title}</h1></div>
    {alert}{body}</main></body></html>"""
