"""Печатная версия заключения. Значения из досье всегда выводим как текст."""

import re
from html import escape
from urllib.parse import urlsplit

from creditlens.court_policy import display_fact
from creditlens.dashboard import ROLES, money

_STATES = {
    "found": "Получено",
    "not_found": "Не найдено",
    "not_checked": "Не проверено",
    "unavailable": "Недоступно",
    "needs_review": "Нужна проверка",
    "not_integrated": "Проверить вручную",
}


def _text(value):
    return escape(str(value)) if value is not None else "—"


def _link(url, label):
    """Только абсолютные HTTPS-ссылки без учётных данных. Локальные ссылки остаются текстом."""
    label = _text(label)
    if (
        not isinstance(url, str)
        or not url.startswith("https://")
        or re.search(r'[\s\x00-\x1f\x7f\\<>"\']', url)
    ):
        return label
    try:
        parts = urlsplit(url)
        if (
            not parts.hostname
            or parts.username is not None
            or "%" in parts.netloc
            or parts.port == 0
        ):
            return label
    except ValueError:
        return label
    return f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{label}</a>'


def _rub(value):
    if value is None:
        return "—"
    return f"{value:,}".replace(",", " ").replace(".", ",")


def _finances(result):
    rows = []
    statuses = {"match": "Совпало", "mismatch": "Расхождение", "not_comparable": "Без сверки"}
    for row in result.get("reconciliation") or []:
        document = _link(row.get("document_ref"), _rub(row.get("document_value_rub")))
        registry = _link(row.get("registry_ref"), _rub(row.get("registry_value_rub")))
        status = statuses.get(row.get("status"), "Без сверки")
        style = ' class="mr-alert"' if row.get("status") == "mismatch" else ""
        rows.append(f"""<tr{style}><th scope="row">{_text(row.get("metric"))}
            <span>· {_text(row.get("line_code"))}</span></th><td>{_text(row.get("period"))}</td>
            <td>{document}</td><td>{registry}</td><td>{_rub(row.get("delta_rub"))}</td>
              <td>{status}</td></tr>""")
    if not rows:
        return "<p>Нет показателей для сопоставления.</p>"
    history = result.get("girbo_history") or {}
    reports = {r["year"]: r.get("source_url") for r in history.get("reports") or []}
    changes = []
    for item in history.get("comparisons") or []:
        if item.get("status") != "mismatch":
            continue
        year = item["period"]
        before = _link(reports.get(year), _rub(item["annual_value_rub"]))
        after = _link(reports.get(year + 1), _rub(item["comparative_value_rub"]))
        changes.append(f"""<p><b>{_text(item["metric"])} за {_text(year)} год.</b>
          В годовом отчёте указано {before} ₽, в сравнительной колонке следующего отчёта {after} ₽.
          Разница {_rub(item.get("delta_rub"))} ₽.</p>""")
    return f"""<div class="mr-table"><table><thead><tr><th>Показатель</th><th>Год</th>
        <th>Документ</th><th>ГИР БО</th><th>Разница</th><th>Сверка</th></tr></thead>
        <tbody>{"".join(rows)}</tbody></table></div>{"".join(changes)}"""


def _risks(result):
    parts = []
    levels = {"high": "Высокий риск", "medium": "Обратить внимание", "info": "Справочно"}
    for risk in result.get("risks") or []:
        level = levels.get(risk.get("severity"), "Проверить")
        refs = dict.fromkeys(risk.get("evidence_refs") or [])
        sources = []
        for i, url in enumerate(refs, 1):
            link = _link(url, f"Источник {i}")
            sources.append(link if link.startswith("<a ") else _text(url))
        title = risk["title"]
        for key, role in ROLES.items():
            title = title.replace(key, role.lower())
        detail = re.sub(r"(?<=\d)\.(?=\d+ млн)", ",", risk["description"])
        parts.append(f"""<div class="mr-item"><b>{level} · {_text(title)}</b>
            <p>{_text(detail)}</p><small>{" · ".join(sources)}</small></div>""")
    for item in result.get("escalations") or []:
        parts.append(
            f'<div class="mr-item"><b>Проверить вручную</b><p>{_text(item["detail"])}</p></div>'
        )
    return (
        "".join(parts)
        or "<p>По доступным данным правила риска не сработали. Учитывайте ограничения проверки.</p>"
    )


def _cases(result):
    cases = []
    for raw in result.get("court_facts") or []:
        fact = display_fact(raw)
        number = _link(fact.get("source_url"), "Дело № " + str(fact["case_number"]))
        role = ROLES.get(fact.get("company_role"), "Роль не установлена")
        award = fact.get("awarded_against_target_rub")
        if (
            fact.get("review_required")
            or fact.get("identity_status") != "verified"
            or award is None
        ):
            detail = "Взыскание с заёмщика не подтверждено. Проверьте акт вручную."
        else:
            detail = (
                f"Сумма иска {money(fact.get('claim_amount_rub'))}. "
                f"Взыскание с заёмщика {money(award)}. {_text(fact.get('outcome'))}"
            )
            ref = (fact.get("evidence") or {}).get("awarded_against_target_rub")
            if ref:
                detail += (
                    f"<blockquote>Абзац {_text(ref['paragraph'])} · "
                    f"«{_text(ref['quote'])}»</blockquote>"
                )
        cases.append(
            f'<div class="mr-item"><b>{number}</b> · {_text(fact.get("instance"))} · '
            f"{role}<div>{detail}</div></div>"
        )
    return (
        "".join(cases)
        or "<p>Судебные акты не приложены. Автоматический поиск дел не выполнялся.</p>"
    )


def render_memo(result) -> str:
    """Сводка для аналитика из тех же структурированных фактов, что и Markdown."""
    profile = result.get("profile") or {}
    name = (
        result.get("company_name")
        or profile.get("short_name")
        or profile.get("full_name")
        or "Заёмщик"
    )
    info = [
        f"ИНН {_text(result.get('target_inn'))}",
        f"Отчётный год {_text(result.get('target_year'))}",
    ]
    if profile.get("ogrn"):
        info.append(f"ОГРН {_text(profile['ogrn'])}")
    if profile.get("status"):
        info.append(_text(profile["status"]))
    counts = result.get("counts") or {}
    totals = [
        ("Совпадения", "matched"),
        ("Расхождения", "mismatched"),
        ("Без сверки", "unavailable"),
    ]
    stats = "".join(f"<div>{label}<b>{_text(counts.get(key))}</b></div>" for label, key in totals)
    notes = "".join(f"<p>{_text(note)}</p>" for note in result.get("notes") or [])
    sources = []
    for item in result.get("source_statuses") or []:
        source = _link(item.get("source_url"), item["source"])
        status = _STATES.get(item.get("state"), "Не проверено")
        if (item.get("details") or {}).get("mode") == "uploaded_acts":
            status = "Только приложенные акты"
        sources.append(f"<li>{source} · {status}</li>")
    return f"""<article lang="ru">
      <div class="mr-top">
        <div class="mr-label">CreditLens · Черновик кредитного заключения</div>
        <h3>{_text(name)}</h3><div>{" · ".join(info)}</div>
        <div class="mr-stats">{stats}</div>
      </div>
      {notes}
      <h4>Риски и вопросы к заёмщику</h4>{_risks(result)}
      <h4>Финансовые показатели, ₽</h4>{_finances(result)}
      <h4>Судебные дела</h4>{_cases(result)}
      <h4>Источники и ограничения</h4>
      <ul>{"".join(sources) or "<li>Сведения об источниках отсутствуют.</li>"}</ul>
      <p class="mr-end">Учебный проект CreditLens AI. Кредитное решение принимает аналитик после
        проверки источников.</p>
    </article>"""
