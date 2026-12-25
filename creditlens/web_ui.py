"""Рабочее место аналитика. Собственное досье и автономная демонстрация."""
from __future__ import annotations

import argparse
import html
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import re
from pathlib import Path
import logging
from creditlens.dossier import InputError, MAX_BODY, MODES, parse_form, run_custom
import urllib.parse

from creditlens.contracts import strict_json
from creditlens.llm_extract import CP3_MODELS, DEFAULT_LLM_MODEL, DEFAULT_PROVIDER
from creditlens.pipeline import run_dossier_pipeline
from creditlens.preprocess import build_document_digest
from creditlens.web_evidence import render_history, render_pages

REPO_ROOT = Path(__file__).resolve().parent.parent
DOSSIERS_DIR = REPO_ROOT / "data" / "dossiers"
VALIDATION_DIR = REPO_ROOT / "data" / "validation"
CACHE_DIR = VALIDATION_DIR / "llm_cache"
DEMO_MODEL = DEFAULT_LLM_MODEL if DEFAULT_LLM_MODEL in CP3_MODELS else "qwen3:30b-a3b"

CSS = """
:root {
  --bg: #f4f6f9; --card: #ffffff; --navy: #162436; --teal: #0e7c7b;
  --text: #1c2833; --muted: #5d6d7e; --border: #dce2e8;
  --red-bg: #fdecea; --red: #b02a37; --green-bg: #e8f5e9; --green: #1e7e34;
  --amber-bg: #fff8e1; --amber: #996500;
}
* { box-sizing: border-box; }
body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); line-height: 1.45; }
header { background: var(--navy); color: #fff; padding: 14px 28px; display: flex; justify-content: space-between; align-items: center; }
header h1 { margin: 0; font-size: 19px; font-weight: 600; letter-spacing: 0.2px; }
header .sub { font-size: 13px; color: #a9cce3; }
main { max-width: 1320px; margin: 22px auto; padding: 0 20px 40px; }
.grid { display: grid; grid-template-columns: 340px 1fr; gap: 20px; align-items: start; }
.card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 18px 20px; margin-bottom: 18px; box-shadow: 0 1px 3px rgba(0,0,0,0.04); }
.card h2 { margin: 0 0 12px; font-size: 16px; color: var(--navy); border-bottom: 1px solid var(--border); padding-bottom: 8px; }
label { display: block; font-size: 13px; font-weight: 600; margin: 10px 0 4px; color: var(--navy); }
select, input[type=text], textarea { width: 100%; padding: 8px 10px; border: 1px solid #cbd5e1; border-radius: 6px; font-size: 13.5px; }
button { background: var(--teal); color: #fff; border: none; border-radius: 6px; padding: 10px 16px; font-size: 14px; font-weight: 600; cursor: pointer; width: 100%; margin-top: 14px; }
button:hover { background: #0b6160; }
table { width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 6px; }
th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }
th { background: #f8fafc; color: var(--navy); font-weight: 600; }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.badge { white-space: nowrap; display: inline-block; padding: 2px 8px; border-radius: 12px; font-size: 11.5px; font-weight: 600; }
.b-ok { background: var(--green-bg); color: var(--green); }
.b-err { background: var(--red-bg); color: var(--red); }
.b-warn { background: var(--amber-bg); color: var(--amber); }
.risk-item { padding: 10px 12px; border-radius: 8px; margin-bottom: 8px; font-size: 13.5px; border: 1px solid var(--border); }
.risk-high { background: var(--red-bg); border-color: #f5c2c7; }
.risk-medium { background: var(--amber-bg); border-color: #ffecb5; }
.risk-info { background: #f1f5f9; }
pre.memo { background: #f8fafc; border: 1px solid var(--border); border-radius: 8px; padding: 14px; white-space: pre-wrap; font-size: 12.5px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; max-height: 440px; overflow-y: auto; }
.kpi-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin-bottom: 14px; }
.kpi { background: #f8fafc; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; }
.kpi .val { font-size: 20px; font-weight: 700; color: var(--navy); }
.kpi .lbl { font-size: 12px; color: var(--muted); }
a { color: var(--teal); text-decoration: none; }

.history { font-size: 13px; }
.history p:last-child { color: var(--muted); margin-bottom: 0; }
.original { display: none; }
.original:target { display: block; }
.original pre.memo { white-space: pre; overflow: auto; }
@media (max-width: 940px) { .grid { grid-template-columns: minmax(0, 1fr); } }
a:hover { text-decoration: underline; }
.grid > div { min-width: 0; }
.card { overflow-x: auto; overflow-wrap: break-word; }
select, input, textarea { max-width: 100%; }
small, .hint { color: var(--muted); font-size: 13px; }
summary { cursor: pointer; font-weight: 600; color: var(--teal); }
summary + * { margin-top: 12px; }
@media (max-width: 860px) { .grid { grid-template-columns: 1fr; } header .sub { display:none; } main { padding: 0 10px; } }
"""


def _badge(state: str) -> str:
    cls = "b-ok" if state in ("found", "match", "verified", "OK") else (
        "b-err" if state in ("mismatch", "high") else "b-warn"
    )
    labels = {"found": "Получено", "not_found": "Нет сведений", "not_checked": "Не проверялось",
              "not_integrated": "Не подключено", "needs_review": "Проверить вручную",
              "unavailable": "Недоступно", "verified": "ИНН подтверждён", "match": "Совпадает",
              "not_comparable": "Нет сверки", "mismatch": "Расхождение", "unverified": "ИНН не подтверждён"}
    return f'<span class="badge {cls}">{html.escape(labels.get(state, state))}</span>'


def _fmt_mln(rub: int | None) -> str:
    if rub is None:
        return "н/д"
    return f"{rub / 1_000_000:,.3f} млн ₽".replace(",", " ")


def _list_dossiers() -> list[tuple[str, str]]:
    if not DOSSIERS_DIR.exists():
        return []
    out: list[tuple[str, str]] = []
    for d in sorted(DOSSIERS_DIR.iterdir()):
        if not d.is_dir():
            continue
        meta_p = d / "dossier_meta.json"
        label = d.name
        if meta_p.exists():
            m = strict_json(meta_p.read_text(encoding="utf-8"))
            prefix = d.name.split("_")[0] + (" · Синтетика" if m.get("is_synthetic") else "")
            label = f"{prefix} · {m.get('company_name') or d.name}"
        out.append((d.name, label))
    return out


def _render_metrics_banner(cp3: bool = False) -> str:
    label = "Архив ЧП2"
    mfile = VALIDATION_DIR / "metrics_report_llm.json"
    if cp3:
        label = f"ЧП3 · Кэш {html.escape(DEMO_MODEL)}"
        name = CP3_MODELS.get(DEMO_MODEL)
        mfile = VALIDATION_DIR / "checkpoint3" / f"summary_{name}.json"
        if not mfile.exists():
            return f'<div class="card">{label} · сводка недоступна</div>'
    if not mfile.exists():
        return ""
    m = strict_json(mfile.read_text(encoding="utf-8"))
    ext = m["extraction"]
    disc = m["discrepancy_detection"]
    rk = m["risk_detection"]
    crit = m["critical_errors"]
    eff = m.get("efficiency") or {}
    eff_tokens = (eff.get("tokens_per_dossier") or {}).get("median")
    eff_tokens = f"{eff_tokens:g}" if isinstance(eff_tokens, (int, float)) else "н/д"
    eff_src = html.escape(", ".join(eff.get("tokens_sources") or []) or "нет данных")
    return f"""
    <div class="card">
      <h2>{label} · Сводка валидационного набора ({m['dossiers_count']} досье, режим LLM + Verifier Loop)</h2>
      <div class="kpi-row">
        <div class="kpi"><div class="val">{ext['text_pdf_accuracy_pct']}% ({ext['text_pdf_correct']}/{ext['text_pdf_total']})</div><div class="lbl">Извлечение (текстовые PDF), скан без OCR: {ext['scan_pdf_correct']}/{ext['scan_pdf_total']}</div></div>
        <div class="kpi"><div class="val">R {disc['recall_pct']}% · P {disc['precision_pct']}%</div><div class="lbl">Расхождения с ГИР БО (TP={disc['tp']}, FP={disc['fp']}, FN={disc['fn']})</div></div>
        <div class="kpi"><div class="val">R {rk['recall_pct']}% · P {rk['precision_pct']}%</div><div class="lbl">Маркеры риска (TP={rk['tp']}, FP={rk['fp']}, FN={rk['fn']})</div></div>
        <div class="kpi"><div class="val">{crit['count']}</div><div class="lbl">Критических ошибок (цель: 0)</div></div>
        <div class="kpi"><div class="val">{eff_tokens}</div><div class="lbl">Токенов на досье, медиана ({eff_src})</div></div>
      </div>
    </div>
    """


def render_page(selected_dossier: str | None, mode: str, result: dict | None, error_msg: str | None = None, *, pages: list[dict] | None = None, cp3: bool = False) -> str:
    dossiers = _list_dossiers()
    opts = []
    for did, lbl in dossiers:
        sel = "selected" if did == selected_dossier else ""
        opts.append(f'<option value="{html.escape(did)}" {sel}>{html.escape(lbl)}</option>')

    mode_llm = "selected" if mode == "llm" else ""
    mode_hyb = "selected" if mode == "hybrid" else ""
    mode_det = "selected" if mode == "deterministic" else ""

    right_html = ""
    if error_msg:
        right_html += f'<div class="card"><div class="risk-item risk-high"><strong>Ошибка:</strong> {html.escape(error_msg)}</div></div>'

    if result:
        prof = result.get("profile")
        prof_html = "<p>Профиль ЕГРЮЛ не загружен.</p>"
        if prof:
            prof_html = f"""
            <table>
              <tr><th>Наименование</th><td>{html.escape(prof['full_name'])} ({html.escape(prof.get('short_name') or '—')})</td></tr>
              <tr><th>ИНН / ОГРН</th><td><code>{html.escape(prof['inn'])}</code> / <code>{html.escape(str(prof.get('ogrn') or 'н/д'))}</code> {_badge(prof['identity_status'])}</td></tr>
              <tr><th>Статус и дата рег.</th><td>{html.escape(prof['status'])} · {html.escape(str(prof.get('registration_date') or 'н/д'))}</td></tr>
              <tr><th>Руководитель</th><td>{html.escape(str(prof.get('director_name') or 'н/д'))} ({html.escape(str(prof.get('director_title') or '—'))})</td></tr>
              <tr><th>ОКВЭД</th><td>{html.escape(str(prof.get('okved_code') or '—'))} {html.escape(str(prof.get('okved_name') or ''))}</td></tr>
              <tr><th>Первоисточник</th><td><code>{html.escape(prof['source_locator'])}</code> (SHA-256: <code>{html.escape(prof['sha256'][:14])}…</code>)</td></tr>
            </table>
            """

        st_rows = []
        for st in result.get("source_statuses") or []:
            det = st.get("last_error") or st.get("artifact_path") or "—"
            if st.get("details", {}).get("mode") == "uploaded_acts":
                det = "Только приложенные акты"
            st_rows.append(f"<tr><td>{html.escape(st['source'])}</td><td>{_badge(st['state'])}</td><td>{html.escape(det)}</td></tr>")

        page_ids = {f"page={p['page']}" for p in pages or []}
        rec_rows = []
        for r in result.get("reconciliation") or []:
            d_str = f"{r['delta_rub']/1_000_000:+,.3f} млн ₽".replace(",", " ") if r.get("delta_rub") is not None else (r.get("reason") or "—")
            d_str = {"missing_in_document": "Нет в документе", "missing_in_registry": "Нет в реестре",
                     "foreign_inn_document": "Чужой ИНН"}.get(d_str, d_str)
            links = []
            if r.get("document_ref"):
                ref = r["document_ref"]
                anchor = urllib.parse.urlsplit(ref).fragment
                if anchor in page_ids:
                    links.append(f'<a href="#{anchor}">стр. {anchor[5:]}</a>')
                elif ref.startswith("https://"):
                    links.append(f'<a href="{html.escape(ref)}" target="_blank" rel="noopener">док</a>')
            if (r.get("registry_ref") or "").startswith("local://"):
                links.append("Локальная выгрузка")
            elif r.get("registry_ref"):
                links.append(f'<a href="{html.escape(r["registry_ref"])}" target="_blank">ГИР БО</a>')
            rec_rows.append(
                f"<tr><td>{html.escape(r['metric'])} (<code>{html.escape(r['line_code'])}</code>)</td>"
                f"<td class='num'>{r['period']}</td>"
                f"<td class='num'>{_fmt_mln(r.get('document_value_rub'))}</td>"
                f"<td class='num'>{_fmt_mln(r.get('registry_value_rub'))}</td>"
                f"<td class='num'>{html.escape(d_str)}</td>"
                f"<td>{_badge(r['status'])}</td>"
                f"<td>{' · '.join(links) or '—'}</td></tr>"
            )

        risk_blocks = []
        for rk in result.get("risks") or []:
            sev = rk.get("severity", "info")
            refs = ", ".join(f"<code>{html.escape(u)}</code>" for u in rk.get("evidence_refs") or [])
            risk_blocks.append(
                f'<div class="risk-item risk-{html.escape(sev)}">'
                f'<strong>[{html.escape(sev.upper())}] {html.escape(rk["title"])}</strong> (<code>{html.escape(rk["code"])}</code>)<br>'
                f'{html.escape(rk["description"])}'
                + (f'<br><small>Ссылки: {refs}</small>' if refs else '')
                + '</div>'
            )
        if not risk_blocks:
            risk_blocks.append('<div class="risk-item risk-info">По доступным данным правила риска не сработали. Учитывайте ограничения проверки.</div>')

        trace_rows = []
        for tr in result.get("verification_trace") or []:
            st_lbl = "OK" if tr.get("passed") else "Не пройдена"
            iss = ", ".join(tr.get("issues") or []) or "замечаний нет"
            trace_rows.append(f"<tr><td>#{tr['attempt']}</td><td><code>{html.escape(tr['extractor'])}</code></td><td>{_badge(st_lbl)}</td><td>{html.escape(iss)}</td></tr>")

        tel = result.get("telemetry") or {}
        src = ", ".join(tel.get("tokens_sources") or []) or "—"
        llm_s = tel.get("llm_seconds")
        stage_rows = "".join(
            f"<tr><td>{html.escape(name)}</td><td class='num'>{sec:.3f}</td></tr>"
            for name, sec in (tel.get("stage_seconds") or {}).items()
        )
        call_rows = "".join(
            f"<tr><td>{html.escape(c['step'])}</td><td>{html.escape(c['trigger'])}</td>"
            f"<td class='num'>{c.get('prompt_tokens') or '—'}</td><td class='num'>{c.get('completion_tokens') or '—'}</td>"
            f"<td class='num'>{c['llm_seconds'] if c.get('llm_seconds') is not None else 'н/д'}</td>"
            f"<td>{c['wall_seconds']:.3f}</td>"
            f"<td>{html.escape(c.get('error') or c['tokens_source'])}{' · кэш' if c.get('from_cache') else ''}</td></tr>"
            for c in tel.get("calls") or []
        )
        review_rows = []
        for rnd in result.get("review_trace") or []:
            codes = ", ".join(i["code"] for i in rnd.get("issues") or []) or "замечаний нет"
            acts = "; ".join(
                a["step"]
                + (" (парсер)" if a.get("extractor") == "deterministic_fallback" else "")
                + (f" (пропущен: {a['skipped']})" if a.get("skipped") else "")
                for a in rnd.get("actions") or []
            ) or "—"
            review_rows.append(f"<tr><td>#{rnd['round']}</td><td>{html.escape(codes)}</td><td>{html.escape(acts)}</td></tr>")
        esc_html = "".join(
            f'<div class="risk-item risk-medium"><code>{html.escape(e["code"])}</code>: {html.escape(e["detail"])}</div>'
            for e in result.get("escalations") or []
        )
        notes = "".join(f"<p>{html.escape(note)}</p>" for note in result["notes"])
        counts = result["counts"]
        memo = result["credit_memo_markdown"]
        download = urllib.parse.quote(memo, safe="")
        source = "Демонстрация · офлайн" if selected_dossier else "Собственное досье"
        tokens = tel.get("total_tokens")
        right_html += f"""
        <div class="card">
          <small>{source} · {html.escape(result['mode'])} · {html.escape(result['target_year'])}</small>
          <h2>{html.escape(result['company_name'])} · ИНН {html.escape(result['target_inn'])}</h2>
          {notes}
          <div class="kpi-row">
            <div class="kpi"><div class="val">{counts['extracted']}</div><div class="lbl">Извлечено из документа</div></div>
            <div class="kpi"><div class="val">{counts['compared']}</div><div class="lbl">Сопоставлено · совпало {counts['matched']}</div></div>
            <div class="kpi"><div class="val">{counts['mismatched']}</div><div class="lbl">Расхождений · без сверки {counts['unavailable']}</div></div>
          </div>
          <strong>Контролёр</strong> · <code>{html.escape(result['review_status'])}</code>
          <details><summary>Регистрационный профиль</summary>{prof_html}</details>
        </div>
        {render_history(result.get("girbo_history"))}
        <div class="card" id="reconciliation">
          <h2>Финансовые показатели по годам</h2>
          <table><tr><th>Показатель</th><th>Год</th><th>Документ</th><th>ГИР БО</th><th>Разница</th><th>Статус</th><th>Источник</th></tr>
          {''.join(rec_rows) or '<tr><td colspan="7">Нет финансовых данных</td></tr>'}</table>
        </div>
        <div class="card">
          <h2>Риски и ограничения</h2>{''.join(risk_blocks)}
          <h2>Требует решения аналитика</h2>{esc_html or "Нет открытых вопросов контролёра."}
        </div>
        <div class="card">
          <h2>Источники</h2>
          <table><tr><th>Источник</th><th>Статус</th><th>Файл или причина</th></tr>{''.join(st_rows)}</table>
        </div>
        {render_pages(pages or [])}
        <div class="card">
          <h2>Черновик заключения</h2>
          <a download="creditlens-{html.escape(result['target_inn'])}.md" href="data:text/markdown;charset=utf-8,{download}">Скачать Markdown ↓</a>
          <pre class="memo">{html.escape(memo)}</pre>
        </div>
        <details class="card"><summary>Диагностика · {tel['wall_seconds']:.2f} с · вызовов LLM {tel['llm_calls']}</summary>
          <p>{html.escape(result['provider'])} · {html.escape(result['llm_model'] or 'без модели')} ·
          успешных {tel['llm_calls_successful']}, ошибок {tel['llm_calls_failed']}, из кэша {tel['llm_calls_cached']},
          повторов {tel['retries']}, резервных запусков {len(tel['fallbacks'])}</p>
          <p>Известно токенов: {tokens if tokens is not None else 'н/д'} ({html.escape(src)}).
          Без данных о расходе: {tel['unknown_usage']}. Время модели: {llm_s if llm_s is not None else 'н/д'} с.</p>
          <table><tr><th>Шаг</th><th>Причина</th><th>Вход</th><th>Выход</th><th>LLM, с</th><th>Всего, с</th><th>Источник / ошибка</th></tr>{call_rows}</table>
          <table><tr><th>Попытка</th><th>Экстрактор</th><th>Проверка</th><th>Замечания</th></tr>{''.join(trace_rows)}</table>
          <table><tr><th>Раунд</th><th>Замечания контролёра</th><th>Перезапуски</th></tr>{''.join(review_rows)}</table>
          <table><tr><th>Этап</th><th>Секунды</th></tr>{stage_rows}</table>
        </details>
        """

    options = f"""<option value="hybrid" {mode_hyb}>Hybrid · модель и резервный парсер</option>
                  <option value="llm" {mode_llm}>LLM · только модель</option>
                  <option value="deterministic" {mode_det}>Табличный парсер без модели</option>"""
    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>CreditLens AI · Досье компании</title>
  <style>{CSS}</style>
</head>
<body>
  <header><h1>CreditLens AI · Досье компании</h1><div class="sub">ИТМО · Чекпоинт 3</div></header>
  <main>
    <div class="grid">
      <div>
        <div class="card">
          <h2>Собственное досье</h2>
          <form method="POST" action="/custom" enctype="multipart/form-data">
            <label for="inn">ИНН юридического лица</label>
            <input id="inn" name="inn" type="text" inputmode="numeric" pattern="[0-9]{{10}}" placeholder="10 цифр" required>
            <label for="year">Отчётный год</label>
            <input id="year" name="year" type="text" inputmode="numeric" pattern="20[0-9]{{2}}" placeholder="Последний доступный">
            <p class="hint">Для предварительного анализа по ФНС достаточно ИНН. Для сверки приложите один документ или вставьте текст.</p>
            <label for="file">Отчётность · PDF или TXT до 12 МБ</label>
            <input type="file" id="file" name="file" accept=".pdf,.txt">
            <label for="text">Фрагмент отчётности</label>
            <textarea id="text" name="text" rows="4" placeholder="ИНН, единицы измерения, годы и строки таблицы"></textarea>
            <label><input type="checkbox" name="check_pdf" value="1"> Сравнить PDF и JSON ГИР БО вместо своего документа</label>
            <label for="custom-mode">Извлечение из документа</label>
            <select id="custom-mode" name="mode">{options}</select>
            <p class="hint">ИНН отправляется в ФНС. В режимах Hybrid и LLM текст страниц передаётся настроенному серверу модели ({html.escape(DEFAULT_PROVIDER)} · {html.escape(DEFAULT_LLM_MODEL)}).</p>
            <button type="submit">Проверить компанию</button>
          </form>
        </div>
        <div class="card">
          <h2>Демонстрация · без сети</h2>
          <small>{"ЧП3 · " + DEMO_MODEL if cp3 else "Архив ЧП2 · qwen3:30b-a3b"}</small>
          <form method="GET" action="/">
            <label for="dossier">Локальное досье</label>
            <select id="dossier" name="dossier">{''.join(opts)}</select>
            <label for="mode">Режим извлечения</label>
            <select id="mode" name="mode">{options}</select>
            <button type="submit">Запустить демо</button>
          </form>
        </div>
        <details class="card"><summary>Метрики набора</summary>{_render_metrics_banner(cp3)}</details>
      </div>
      <div>
        {right_html}
      </div>
    </div>
  </main>
</body>
</html>"""


class CreditLensHandler(BaseHTTPRequestHandler):
    cache_dir = CACHE_DIR

    def log_message(self, fmt: str, *args) -> None:
        return

    def _send_html(self, body: str, status: int = 200) -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/api/health":
            payload = json.dumps({"ok": True, "dossiers": len(_list_dossiers())}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        qs = urllib.parse.parse_qs(parsed.query)
        dossiers = _list_dossiers()
        default_id = dossiers[0][0] if dossiers else None
        selected = qs.get("dossier", [default_id])[0]
        mode = qs.get("mode", ["hybrid"])[0]
        if mode not in MODES:
            mode = "hybrid"

        result = None
        err = None
        pages = []
        if parsed.path != "/" or selected not in dict(dossiers):
            self._send_html("Досье не найдено", 404)
            return
        if selected:
            try:
                result = run_dossier_pipeline(
                    DOSSIERS_DIR / selected,
                    mode=mode,
                    cache_dir=self.cache_dir, llm_model=DEMO_MODEL if self.cache_dir != CACHE_DIR else "qwen3:30b-a3b", provider="ollama",
                    allow_cache_only=True,
                )
                directory = DOSSIERS_DIR / selected
                meta = strict_json((directory / "dossier_meta.json").read_text(encoding="utf-8"))
                if meta.get("borrower_document"):
                    pages = build_document_digest(directory / meta["borrower_document"])["relevant_pages"]
            except Exception as exc:
                logging.getLogger(__name__).error("demo_failed type=%s", type(exc).__name__)
                err = "Не удалось открыть пример. Проверьте выгрузки и наличие pdftotext."
        self._send_html(render_page(selected, mode, result, err, pages=pages, cp3=self.cache_dir != CACHE_DIR))

    def do_POST(self) -> None:
        if self.path != "/custom":
            self._send_html("Not found", 404)
            return
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + self.headers.get("Host", ""):
            self._send_html("Запрос с другого сайта отклонён", 403)
            return
        mode = "hybrid"
        cp3 = self.cache_dir != CACHE_DIR
        try:
            length = self.headers.get("Content-Length", "")
            if not length.isdecimal() or len(length) > 10 or not 0 < int(length) <= MAX_BODY:
                self._send_html(render_page(None, mode, None, "Размер запроса вне допустимого диапазона.", cp3=cp3), 413)
                return
            raw = self.rfile.read(int(length))
            if len(raw) != int(length):
                raise InputError("Загрузка прервалась.")
            fields, suffix, data = parse_form(self.headers.get("Content-Type", ""), raw)
            mode = fields.get("mode", mode)
            result = run_custom(fields, suffix, data)
            body = render_page(None, mode, result, pages=result.get("pages"), cp3=cp3)
        except InputError as exc:
            self._send_html(render_page(None, mode, None, str(exc), cp3=cp3), 400)
            return
        except Exception as exc:
            logging.getLogger(__name__).error("custom_failed type=%s", type(exc).__name__)
            self._send_html(render_page(None, mode, None, "Не удалось обработать досье. Проверьте входные данные.", cp3=cp3), 500)
            return
        self._send_html(body)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--cp3", action="store_true", help="Воспроизвести ответы ЧП3 без подключения к модели")
    args = parser.parse_args()


    class Handler(CreditLensHandler):
        cache_dir = VALIDATION_DIR / "checkpoint3" / "llm_cache" if args.cp3 else CACHE_DIR

    server = HTTPServer((args.host, args.port), Handler)
    print(f"CreditLens AI UI запущен: http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
