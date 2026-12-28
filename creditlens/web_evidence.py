"""Представление двух годовых отчётов и исходных страниц без сетевых запросов."""

from html import escape
from typing import Any


def _amount(value: int | None, signed: bool = False) -> str:
    if value is None:
        return "—"
    return format(value, "+," if signed and value else ",").replace(",", " ")


def render_history(history: dict[str, Any] | None) -> str:
    if not history or len(history["reports"]) != 2:
        return ""
    current, previous = history["reports"]
    sources = []
    for report in (previous, current):
        year = int(report["year"])
        if report["state"] == "found":
            url = report.get("source_url") or ""
            label = f"Отчёт за {year}"
            if url.startswith("https://bo.nalog.gov.ru/"):
                label = f'<a href="{escape(url)}" target="_blank" rel="noopener">{label}</a>'
            version = report.get("correction_version")
            detail = (
                f"корр. {version if version is not None else '—'} · ID "
                f"{report.get('correction_id')}"
            )
            if report.get("knd"):
                detail += f" · КНД {report['knd']}"
            sources.append(f"{label} · {escape(detail)}")
        else:
            reason = report.get("last_error") or report.get("error_code") or report["state"]
            sources.append(f"<strong>{year} · нет подтверждения</strong> · {escape(str(reason))}")
    labels = {"match": "Совпадает", "mismatch": "Различие", "not_comparable": "Нет пары"}
    rows = []
    for item in history["comparisons"]:
        status = item["status"]
        cls = "b-ok" if status == "match" else "b-warn"
        values = "".join(
            f'<td class="num">{_amount(item.get(key), key == "delta_rub")}</td>'
            for key in ("annual_value_rub", "comparative_value_rub", "delta_rub")
        )
        rows.append(
            f"<tr><td>{escape(item['metric'])} · {escape(item['line_code'])}</td>{values}"
            f'<td><span class="badge {cls}">{labels[status]}</span></td></tr>'
        )
    prior, latest = int(previous["year"]), int(current["year"])
    return f"""
    <section class="card history" id="history">
      <h2>ГИР БО · Два отчёта за {prior} и {latest} годы</h2>
      <div class="sources">{"<br>".join(sources)}</div>
      <p>Показатели за {prior} год в рублях. Разница показывает, как изменилась
      сумма в сравнительной колонке отчёта за {latest} год.</p>
      <div class="scroll"><table><thead><tr><th>Строка</th><th class="num">За {prior}</th>
      <th class="num">В отчёте {latest}</th><th class="num">Разница</th><th>Сверка</th></tr></thead>
      <tbody>{"".join(rows)}</tbody></table></div>
      <p>Различия между версиями требуют проверки. Сверка документа заёмщика приведена отдельно.</p>
    </section>"""


def render_pages(pages: list[dict[str, Any]]) -> str:
    return "".join(
        f'<section class="card original" id="page={int(p["page"])}">'
        f"<h2>Исходный текст · стр. {int(p['page'])}</h2>"
        f'<pre class="memo">{escape(p["text"])}</pre>'
        '<a href="#reconciliation">Вернуться к сверке</a></section>'
        for p in pages
    )
