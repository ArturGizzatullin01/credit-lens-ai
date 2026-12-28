"""Рабочее место аналитика. Собственное досье и автономная демонстрация."""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import logging
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from creditlens.contracts import strict_json
from creditlens.dashboard import ROLES, court_cards, gauge, icon, plot, review_focus
from creditlens.dossier import (
    EXAMPLE,
    MAX_BODY,
    MODES,
    InputError,
    parse_form,
    recheck_example,
    run_custom,
)
from creditlens.llm_extract import CP3_MODELS, DEFAULT_LLM_MODEL, DEFAULT_PROVIDER
from creditlens.memo_view import render_memo
from creditlens.pipeline import run_dossier_pipeline
from creditlens.preprocess import build_document_digest
from creditlens.web_act import court_fields, render_act
from creditlens.web_courts import STYLE as COURT_STYLE
from creditlens.web_courts import render_courts
from creditlens.web_evidence import render_history, render_pages
from creditlens.web_trace import render_trace

REPO_ROOT = Path(__file__).resolve().parent.parent
DOSSIERS_DIR = REPO_ROOT / "data" / "dossiers"
VALIDATION_DIR = REPO_ROOT / "data" / "validation"
CACHE_DIR = VALIDATION_DIR / "llm_cache"
DEMO_MODEL = DEFAULT_LLM_MODEL if DEFAULT_LLM_MODEL in CP3_MODELS else "qwen3:30b-a3b"

BRAND = """    <a class="brand" href="/" aria-label="CreditLens AI">
      <svg width="35" height="35" viewBox="0 0 36 36" aria-hidden="true">
        <g transform="rotate(24 18 18)" style="isolation:isolate">
          <ellipse cx="12" cy="18" rx="10.5" ry="15" fill="#008268"/>
          <ellipse cx="24" cy="18" rx="10.5" ry="15" fill="#25d39c"
            style="mix-blend-mode:multiply"/>
        </g>
      </svg>CreditLens</a>
"""
CSS = Path(__file__).with_name("dashboard.css").read_text(encoding="utf-8")
MEMO_CSS = Path(__file__).with_name("memo.css").read_text(encoding="utf-8")
SCRIPT = Path(__file__).with_name("dashboard.js").read_text(encoding="utf-8")
SCRIPT_HASH = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()


def _badge(state: str) -> str:
    cls = (
        "b-ok"
        if state in ("found", "match", "verified", "OK")
        else ("b-err" if state in ("mismatch", "high") else "b-warn")
    )
    labels = {
        "found": "Получено",
        "not_found": "Нет сведений",
        "not_checked": "Не проверялось",
        "not_integrated": "Не подключено",
        "needs_review": "Проверить вручную",
        "unavailable": "Недоступно",
        "verified": "ИНН подтверждён",
        "match": "Совпадает",
        "not_comparable": "Нет сверки",
        "mismatch": "Расхождение",
        "unverified": "ИНН не подтверждён",
    }
    return f'<span class="badge {cls}">{html.escape(labels.get(state, state))}</span>'


def _fmt_mln(rub: int | None) -> str:
    if rub is None:
        return "н/д"
    return f"{rub / 1_000_000:,.3f} млн ₽".replace(",", " ").replace(".", ",")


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
    mfile = VALIDATION_DIR / "checkpoint2" / "metrics_report_llm.json"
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
    eff_src = ", ".join(eff.get("tokens_sources") or []) or "нет данных"

    def kpi(value: str, caption: str) -> str:
        return (
            f'<div class="kpi"><div class="val">{html.escape(value)}</div>'
            f'<div class="lbl">{html.escape(caption)}</div></div>'
        )

    def detection(stats: dict, caption: str) -> str:
        tp, fp, fn = stats["tp"], stats["fp"], stats["fn"]
        return kpi(
            f"R {stats['recall_pct']}% ({tp}/{tp + fn}) · "
            f"P {stats['precision_pct']}% ({tp}/{tp + fp})",
            f"{caption} (TP={tp}, FP={fp}, FN={fn})",
        )

    cards = [
        kpi(
            f"{ext['text_pdf_accuracy_pct']}% ({ext['text_pdf_correct']}/{ext['text_pdf_total']})",
            "Извлечение (текстовые PDF), скан без OCR: "
            f"{ext['scan_pdf_correct']}/{ext['scan_pdf_total']}",
        ),
        detection(disc, "Расхождения с ГИР БО"),
        detection(rk, "Маркеры риска"),
        kpi(str(crit["count"]), "Критических ошибок (цель: 0)"),
        kpi(eff_tokens, f"Токенов на досье, медиана ({eff_src})"),
    ]
    return f"""
    <div class="card">
      <h2>{label} · Сводка валидационного набора
      ({m["dossiers_count"]} досье, режим LLM + Verifier Loop)</h2>
      <p>8 реальных досье и 4 учебных. Для реальных компаний зафиксированы расчётные эталоны.
      Оба расхождения в этом наборе относятся к учебной копии d09.
      R — полнота, P — точность.</p>
      <div class="kpi-row">{"".join(cards)}</div>
    </div>
    """


def _risk_line(title: str, detail: str, severity: str, code: str, refs: str = "") -> str:
    tone = "high" if severity == "high" else "info" if severity == "info" else "medium"
    return (
        f'<details class="risk-item risk-{tone}"><summary><span '
        f'class="marker">{icon("risk")}</span>'
        f"<span><strong>{html.escape(title)}</strong><small>{html.escape(detail)}</small></span>"
        f'{icon("down")}</summary><div class="refs"><code>{html.escape(code)}</code> {refs}</div>'
        "</details>"
    )


def _render_risks(result: dict) -> tuple[int, str]:
    risk_blocks = []
    for rk in result.get("risks") or []:
        sev = rk.get("severity", "info")
        refs = " · ".join(
            f'<a href="{html.escape(u)}" target="_blank" rel="noopener">Источник {idx}</a>'
            if u.startswith("https://")
            else f"<code>{html.escape(u)}</code>"
            for idx, u in enumerate(rk.get("evidence_refs") or [], 1)
        )
        title = rk["title"]
        for key, role in ROLES.items():
            title = title.replace(key, role.lower())
        detail = re.sub(r"(?<=\d)\.(?=\d+ млн)", ",", rk["description"])
        risk_blocks.append(_risk_line(title, detail, sev, rk["code"], refs))
    for issue in result.get("escalations", []):
        risk_blocks.append(
            _risk_line("Проверить вручную", issue["detail"], "medium", issue["code"])
        )
    n_risks = len(risk_blocks)
    if not risk_blocks:
        risk_blocks.append(
            '<div class="risk-item risk-info">По доступным данным правила риска не сработали. '
            "Учитывайте ограничения проверки.</div>"
        )

    return n_risks, "".join(risk_blocks)


def _source_rows(result: dict) -> str:
    st_rows = []
    for st in result.get("source_statuses") or []:
        det = st.get("last_error") or st.get("artifact_path") or "—"
        if st.get("details", {}).get("mode") == "uploaded_acts":
            det = "Только приложенные акты"
        st_rows.append(
            f"<tr><td>{html.escape(st['source'])}</td><td>{_badge(st['state'])}</td>"
            f"<td>{html.escape(det)}</td></tr>"
        )

    return "".join(st_rows)


def _reconciliation_rows(result: dict, pages: list[dict] | None) -> str:
    page_ids = {f"page={p['page']}" for p in pages or []}
    rec_rows = []
    for r in result.get("reconciliation") or []:
        d_str = (
            f"{r['delta_rub'] / 1_000_000:+,.3f} млн ₽".replace(",", " ").replace(".", ",")
            if r.get("delta_rub") is not None
            else (r.get("reason") or "—")
        )
        d_str = {
            "missing_in_document": "Нет в документе",
            "missing_in_registry": "Нет в реестре",
            "foreign_inn_document": "Чужой ИНН",
            "unit_unverified": "Масштаб не указан",
            "unverified_inn": "ИНН не подтверждён",
            "ungrounded_value": "Нет подтверждения",
            "financial_value_conflict": "Разные суммы",
            "financial_column_ambiguous": "Неясна колонка",
        }.get(d_str, d_str)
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
            f"<tr class='{'different' if r['status'] == 'mismatch' else ''}'>"
            f"<td>{html.escape(r['metric'])} (<code>{html.escape(r['line_code'])}</code>)</td>"
            f"<td class='num'>{r['period']}</td>"
            f"<td class='num'>{_fmt_mln(r.get('document_value_rub'))}</td>"
            f"<td class='num'>{_fmt_mln(r.get('registry_value_rub'))}</td>"
            f"<td class='num'>{html.escape(d_str)}</td>"
            f"<td>{_badge(r['status'])}</td>"
            f"<td>{' · '.join(links) or '—'}</td></tr>"
        )

    return "".join(rec_rows) or '<tr><td colspan="7">Нет финансовых данных</td></tr>'


def _diagnostics(result: dict, *, example: bool) -> str:
    trace_rows = []
    for tr in result.get("verification_trace") or []:
        st_lbl = "OK" if tr.get("passed") else "Не пройдена"
        iss = ", ".join(tr.get("issues") or []) or "замечаний нет"
        trace_rows.append(
            f"<tr><td>#{tr['attempt']}</td><td><code>{html.escape(tr['extractor'])}</code></td>"
            f"<td>{_badge(st_lbl)}</td><td>{html.escape(iss)}</td></tr>"
        )

    tel = result.get("telemetry") or {}
    src = ", ".join(tel.get("tokens_sources") or []) or "—"
    llm_s = tel.get("llm_seconds")
    stage_rows = "".join(
        f"<tr><td>{html.escape(name)}</td><td class='num'>{sec:.3f}</td></tr>"
        for name, sec in (tel.get("stage_seconds") or {}).items()
    )
    call_rows = "".join(
        f"<tr><td>{html.escape(c['step'])}</td><td>{html.escape(c['trigger'])}</td>"
        f"<td class='num'>{c.get('prompt_tokens') or '—'}</td>"
        f"<td class='num'>{c.get('completion_tokens') or '—'}</td>"
        f"<td class='num'>{c['llm_seconds'] if c.get('llm_seconds') is not None else 'н/д'}</td>"
        f"<td>{c['wall_seconds']:.3f}</td>"
        f"<td>{html.escape(c.get('error') or c['tokens_source'])}"
        f"{' · кэш' if c.get('from_cache') else ''}</td></tr>"
        for c in tel.get("calls") or []
    )
    review_rows = []
    for rnd in result.get("review_trace") or []:
        codes = ", ".join(i["code"] for i in rnd.get("issues") or []) or "замечаний нет"
        actions = (
            "; ".join(
                a["step"]
                + (" (парсер)" if a.get("extractor") == "deterministic_fallback" else "")
                + (f" (пропущен: {a['skipped']})" if a.get("skipped") else "")
                for a in rnd.get("actions") or []
            )
            or "—"
        )
        review_rows.append(
            f"<tr><td>#{rnd['round']}</td><td>{html.escape(codes)}</td>"
            f"<td>{html.escape(actions)}</td></tr>"
        )
    source = "Демонстрация · офлайн" if example else "Собственное досье"
    tokens = tel.get("total_tokens")
    return f"""
        <details class="card" id="diagnostics">
          <summary>Диагностика · {tel["wall_seconds"]:.2f} с · вызовов LLM
          {tel["llm_calls"]}</summary>
          <p>{source} · {html.escape(result["mode"])} · Контролёр ·
            {html.escape(result["review_status"])}</p>
          <p>{html.escape(result["provider"])} ·
            {html.escape(result["llm_model"] or "без модели")} ·
          успешных {tel["llm_calls_successful"]}, ошибок {tel["llm_calls_failed"]}, из кэша
            {tel["llm_calls_cached"]},
          повторов {tel["retries"]}, резервных запусков {len(tel["fallbacks"])}</p>
          <p>Известно токенов: {tokens if tokens is not None else "н/д"} ({html.escape(src)}).
          Без данных о расходе: {tel["unknown_usage"]}. Время модели:
            {llm_s if llm_s is not None else "н/д"} с.</p>
          <table><tr><th>Шаг</th><th>Причина</th><th>Вход</th><th>Выход</th><th>LLM, с</th>
            <th>Всего, с</th><th>Источник / ошибка</th></tr>{call_rows}</table>
          <table><tr><th>Попытка</th><th>Экстрактор</th><th>Проверка</th><th>Замечания</th>
            </tr>{"".join(trace_rows)}</table>
          <table><tr><th>Раунд</th><th>Замечания контролёра</th><th>Перезапуски</th>
            </tr>{"".join(review_rows)}</table>
          <table><tr><th>Этап</th><th>Секунды</th></tr>{stage_rows}</table>
        </details>
        """


def _profile_table(prof: dict | None) -> str:
    if not prof:
        return "<p>Профиль ЕГРЮЛ не загружен.</p>"

    def field(name: str, fallback: str = "н/д") -> str:
        return html.escape(str(prof.get(name) or fallback))

    return f"""
    <table>
      <tr><th>Наименование</th><td>{field("full_name")} ({field("short_name", "—")})</td></tr>
      <tr><th>ИНН / ОГРН</th><td><code>{field("inn")}</code> / <code>{field("ogrn")}</code>
        {_badge(prof["identity_status"])}</td></tr>
      <tr><th>Статус и дата рег.</th><td>{field("status")} · {field("registration_date")}</td></tr>
      <tr><th>Руководитель</th><td>{field("director_name")} ({field("director_title", "—")})</td>
        </tr>
      <tr><th>ОКВЭД</th><td>{field("okved_code", "—")} {field("okved_name", "")}</td></tr>
      <tr><th>Первоисточник</th><td><code>{field("source_locator")}</code>
        (SHA-256: <code>{html.escape(prof["sha256"][:14])}…</code>)</td></tr>
    </table>"""


def _render_dossier(
    result: dict,
    selected_dossier: str | None,
    pages: list[dict] | None,
    acts: dict | None,
) -> str:
    prof = result.get("profile")
    n_risks, risks_html = _render_risks(result)
    notes = "".join(f"<p>{html.escape(note)}</p>" for note in result["notes"])
    scope = next((note for note in result["notes"] if not note.startswith("Синтетическое")), "")
    counts = result["counts"]
    memo = result["credit_memo_markdown"]
    download = urllib.parse.quote(memo, safe="")
    company = re.sub(r'"([^"]+)"', r"«\1»", result["company_name"])
    synthetic = "Синтетическое демонстрационное досье." in result["notes"]
    case_count = len(result["court_facts"])
    label = "Синтетическое досье" if synthetic else (prof or {}).get("status", "")
    editor = ""
    if selected_dossier == EXAMPLE.name:
        edited = result.get("edited_text")
        if edited is not None:
            label = "Изменённая копия · без сети"
        text = (
            edited
            if edited is not None
            else (EXAMPLE / "borrower_report.txt").read_text(encoding="utf-8")
        )
        editor = f"""<details class="example-editor">
          <summary>Изменить отчёт и сверить без сети</summary>
          <p>Меняется только копия d09. Локальный парсер сравнит её с той же учебной выгрузкой.
          Попробуйте заменить выручку 50 000 на 48 000 или убрать единицу измерения.</p>
          <form method="post" action="/recheck#reconciliation">
            <label for="example-text">Отчётность в текстовом виде</label>
            <textarea id="example-text" name="text" rows="17" maxlength="20000"
              required>{html.escape(text)}</textarea>
            <button type="submit">Сверить копию</button>
            <a href="/?dossier={EXAMPLE.name}&amp;mode=deterministic#reconciliation">
              Открыть исходный пример</a>
          </form></details>"""
    registry_document = result.get("registry_document", False)
    match_title = "Совпадение PDF с данными ФНС" if registry_document else "Сверка отчётности"
    scope_label = ""
    if not counts["compared"]:
        scope_label = "<small>Нет сопоставимых данных</small>"
    elif not registry_document:
        scope_label = "<small>Документ и данные ГИР БО</small>"
    download_link = (
        f'<a class="btn outline" download="creditlens-{html.escape(result["target_inn"])}.md" '
        f'href="data:text/markdown;charset=utf-8,{download}">{icon("download")} Скачать '
        "Markdown</a>"
    )
    badge = ""
    if label:
        tone = "b-ok" if label == "Действующее" else "b-warn"
        badge = f'<span class="badge {tone}">{html.escape(label)}</span>'
    return f"""
        <section id="overview">
          <div class="heading">
            <div class="company-icon">{icon("building")}</div>
            <div><h1>{html.escape(company)} {badge}</h1>
              <div class="subtitle">ИНН {html.escape(result["target_inn"])} <span>·</span>
                Отчётный год {html.escape(result["target_year"])}
              <button type="button" class="link" data-dialog="profile">Реквизиты
                {icon("external")}</button></div>
            </div>
            <a class="btn outline" href="#memo">{icon("memo")} Заключение</a>
          </div>
          <dialog id="profile"><div class="title"><h2>Реквизиты компании</h2>
            <button data-close aria-label="Закрыть">{icon("close")}</button>
            </div>{_profile_table(prof)}</dialog>
        </section>
        {review_focus(result)}
        <div class="panels">
          <section class="card finance"><div class="title"><h2>Финансовые показатели</h2>
          <a href="#reconciliation"
            aria-label="Перейти к строкам отчётности">{icon("external")}</a>
            </div>{plot(result)}</section>
          <section class="card match"><div class="title"><h2>{match_title}</h2>
          <a href="#reconciliation" aria-label="Подробнее о сверке">{icon("external")}</a></div>
          {scope_label}{gauge(counts, registry_document=registry_document)}</section>
          <section class="card" id="risk">
            <h2>Риски и вопросы <span class="counter">{n_risks}</span></h2>{risks_html}</section>
          <section class="card" id="court">
            <h2>Судебные дела <span class="counter">{case_count}</span></h2>
            {court_cards(result["court_facts"], acts or {})}
            <a class="new-act" href="/court" target="_blank" rel="noopener">{icon("plus")}
              Разобрать свой акт</a>
          </section>
        </div>
        {render_trace(result)}
        <section class="card" id="reconciliation">
          <h2>Сверка документа с ГИР БО</h2>
          <p>{html.escape(scope)}</p>
          {editor}
          <p>Извлечено {counts["extracted"]} · сопоставлено {counts["compared"]} ·
            совпало {counts["matched"]}</p>
          <div class="scroll"><table><tr><th>Показатель</th><th>Год</th><th>Документ</th>
            <th>ГИР БО</th><th>Разница</th><th>Статус</th><th>Источник</th></tr>
          {_reconciliation_rows(result, pages)}</table></div>
          <details><summary>Примечания к проверке</summary>{notes}</details>
        </section>
        {render_pages(pages or [])}
        {render_history(result.get("girbo_history"))}
        <section class="card" id="sources">
          <h2>Источники</h2>
          <div class="scroll"><table><tr><th>Источник</th><th>Статус</th><th>Файл или причина</th>
            </tr>{_source_rows(result)}</table></div>
        </section>
        <section class="card" id="memo">
          <div class="title"><h2>Черновик заключения</h2><div class="memo-actions">{download_link}
          <button type="button" class="btn" id="print-memo">{icon("download")}
            Печать / PDF</button></div></div>
          <div class="memo-report">{render_memo(result)}</div>
          <details><summary>Просмотреть текст Markdown</summary>
            <pre class="memo">{html.escape(memo)}</pre></details>
        </section>
        {_diagnostics(result, example=bool(selected_dossier))}
    """


def render_page(
    selected_dossier: str | None,
    mode: str,
    result: dict | None,
    error_msg: str | None = None,
    *,
    pages: list[dict] | None = None,
    acts: dict[str, str] | None = None,
    cp3: bool = False,
) -> str:
    dossiers = _list_dossiers()
    opts = []
    for did, lbl in dossiers:
        sel = "selected" if did == selected_dossier else ""
        opts.append(f'<option value="{html.escape(did)}" {sel}>{html.escape(lbl)}</option>')

    mode_llm = "selected" if mode == "llm" else ""
    mode_hyb = "selected" if mode == "hybrid" else ""
    mode_det = "selected" if mode == "deterministic" else ""

    menu = [
        ("overview", "Обзор"),
        ("reconciliation", "Сверка отчётности"),
        ("history", "Отчёты ГИР БО"),
        ("risk", "Риски"),
        ("court", "Судебные дела"),
        ("sources", "Источники"),
        ("memo", "Заключение"),
    ]
    nav = (
        "".join(
            f'<a href="#{key}">{icon("finance" if key == "reconciliation" else key)}{title}</a>'
            for key, title in menu
        )
        if result
        else ""
    )
    right_html = ""
    if error_msg:
        right_html += (
            '<div class="card"><div class="risk-item risk-high"><strong>Ошибка:</strong> '
            f"{html.escape(error_msg)}</div></div>"
        )

    if result:
        right_html += _render_dossier(result, selected_dossier, pages, acts)

    options = f"""<option value="hybrid" {mode_hyb}>Модель и парсер</option>
                  <option value="llm" {mode_llm}>Только модель</option>
                  <option value="deterministic" {mode_det}>Только парсер</option>"""
    trials = "/courts"
    if selected_dossier:
        trials += "?" + urllib.parse.urlencode({"dossier": selected_dossier, "mode": mode})
    new_tab = (
        ""
        if selected_dossier and not (result or {}).get("edited_text")
        else 'target="_blank" rel="noopener"'
    )
    examples = (
        f'<button class="link tools" data-dialog="metrics">{icon("settings")} Примеры и '
        "валидация</button>"
    )
    if result:
        mode_label = {
            "deterministic": "Только парсер",
            "hybrid": "Модель и парсер",
            "llm": "Только модель",
        }[result["mode"]]
        if selected_dossier:
            origin = "Пример · сохранённые данные"
        elif result.get("registry_document"):
            origin = "ФНС · PDF и JSON ГИР БО"
        elif "pages" in result or result.get("is_scan_without_text"):
            origin = "Документ пользователя · запрос в ФНС"
        else:
            origin = "Запрос в ФНС"
        if not selected_dossier and result.get("uploaded_acts"):
            origin += " · судебный акт"
        page = f"""
  <aside>
    {BRAND}
    <div class="side-content">
      <nav>{nav}</nav>
      {examples}
    </div>
  </aside>
  <div class="workspace">
    <header>
      <button id="menu" aria-label="Меню" aria-expanded="false">{icon("menu")}</button>
      <b>Досье компании</b>
      <a class="btn new-check" href="/?new=1">{icon("plus")} Новое досье</a>
    </header>
    <main>
      <div class="context">{origin} · {mode_label}</div>
      {right_html}
    </main>
  </div>"""
    else:
        page = f"""
    <header class="start-bar">{BRAND}{examples}</header>
    <main class="start">
      {right_html}
      <div class="heading"><h1>Проверка компании</h1></div>
      <div class="start-grid">
        <section class="card" id="custom">
          <form method="POST" action="/custom" enctype="multipart/form-data">
            <div class="pair"><div><label for="inn">ИНН юридического лица</label>
            <input id="inn" name="inn" type="text" inputmode="numeric" pattern="[0-9]{{10}}"
              placeholder="10 цифр" required>
            </div><div><label for="year">Отчётный год</label>
            <input id="year" name="year" type="text" inputmode="numeric" pattern="20[0-9]{{2}}"
              placeholder="Последний доступный">
            </div></div><p class="hint">Если не указать год, загрузим последнюю доступную
              отчётность.</p>
            <label for="file">Отчётность · PDF или TXT до 12 МБ</label>
            <label class="upload" for="file">{icon("sources")}
              <span id="filename">Выберите файл</span>
            <input type="file" id="file" name="file" accept=".pdf,.txt"></label>
            <label for="text">Фрагмент отчётности</label>
            <textarea id="text" name="text" rows="2"
              placeholder="ИНН, единицы измерения, годы и строки таблицы"></textarea>
            <label><input type="checkbox" name="check_pdf" value="1"> Сверить PDF и JSON из ГИР БО
              вместо своего документа</label>
            <details class="act-fields"><summary>Приложить судебное решение</summary>
            {court_fields()}<p class="hint">Общий размер загрузки до 12 МБ. Для разбора без ФНС
            <a href="/court" target="_blank" rel="noopener">откройте отдельную форму</a>.</p>
              </details>
            <label for="custom-mode">Извлечение из документа</label>
            <select id="custom-mode" name="mode">{options}</select>
            <p class="hint">
              <span id="model-note">Сервер модели ({html.escape(DEFAULT_PROVIDER)} ·
              {html.escape(DEFAULT_LLM_MODEL)}) получит ИНН, название и тексты документов.</span>
              </p>
            <button type="submit">Проверить компанию</button>
          </form>
        </section>
        <section class="guide">
          <h2>Что войдёт в досье</h2>
          <article>{icon("overview")}<div><h3>Сведения ФНС</h3>
            <p>По ИНН запросим реквизиты из ЕГРЮЛ и финансовые показатели из ГИР БО.</p></div>
            </article>
          <article>{icon("finance")}<div><h3>Сверка отчётности</h3>
            <p>Для сверки с реестром приложите отчёт или вставьте текст. Без своего документа
            можно сравнить PDF и JSON одной публикации ФНС.</p></div></article>
          <article>{icon("memo")}<div><h3>Черновик заключения</h3>
            <p>Соберём риски и вопросы к заёмщику со ссылками на источники.</p></div></article>
          <a class="btn" href="/court">{icon("court")} Разобрать судебное решение</a>
        </section>
      </div>
    </main>"""
    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>CreditLens AI · Досье компании</title>
  <style>{CSS}{MEMO_CSS}</style>
</head>
<body>
  {page}
  <dialog id="metrics" aria-labelledby="examples-title">
    <div class="title"><h2 id="examples-title">Примеры и валидация</h2>
      <button data-close aria-label="Закрыть">{icon("close")}</button></div>
    <p>Примеры используют сохранённые данные и ответы модели. Запросы в ФНС и к модели не
      отправляются.</p>
    <form method="GET" action="/">
      <div class="pair">
        <div><label for="dossier">Пример досье</label>
        <select id="dossier" name="dossier">{"".join(opts)}</select></div>
        <div><label for="mode">Режим извлечения</label>
        <select id="mode" name="mode">{options}</select></div>
      </div>
      <button type="submit">Открыть пример</button>
    </form>
    <a class="btn" href="{html.escape(trials)}" {new_tab}>{icon("court")} Все 30 решений</a>
    <details><summary>Метрики набора</summary>{_render_metrics_banner(cp3)}</details>
  </dialog>
  <script>{SCRIPT}</script>
</body>
</html>"""


class CreditLensHandler(BaseHTTPRequestHandler):
    cache_dir = CACHE_DIR
    demo = False

    def log_message(self, fmt: str, *args) -> None:
        return

    def _send_html(self, body: str, status: int = 200) -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'none'; script-src 'sha256-{SCRIPT_HASH}'; style-src 'unsafe-inline'; "
            "form-action 'self'; frame-ancestors 'none'",
        )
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

        if self.demo and self.path == "/":
            self.send_response(302)
            self.send_header("Location", "/?dossier=d06_stroyproekt&mode=hybrid")
            self.end_headers()
            return
        qs = urllib.parse.parse_qs(parsed.query)
        if parsed.path == "/court":
            self._send_html(render_act(BRAND, CSS + COURT_STYLE, sample=qs.get("example") == ["1"]))
            return
        if parsed.path == "/courts":
            index = qs.get("case", ["1"])[0]
            if not re.fullmatch(r"[1-9]|[12][0-9]|30", index):
                self._send_html("Дело не найдено", 404)
                return
            try:
                dossier = qs.get("dossier", [""])[0]
                mode = qs.get("mode", ["hybrid"])[0]
                back = (
                    (dossier, mode) if dossier in dict(_list_dossiers()) and mode in MODES else None
                )
                self._send_html(render_courts(int(index), BRAND, CSS, back=back))
            except (ValueError, KeyError, OSError) as exc:
                logging.getLogger(__name__).error(
                    "courts_dataset_failed type=%s", type(exc).__name__
                )
                self._send_html("Проверьте комплектность и версию судебного набора.", 500)
            return
        selected = qs.get("dossier", [None])[0]
        default_mode = "hybrid" if selected else "deterministic"
        mode = qs.get("mode", [default_mode])[0]
        if mode not in MODES:
            mode = default_mode

        result = None
        err = None
        pages = []
        acts = {}
        if parsed.path != "/" or (selected is not None and selected not in dict(_list_dossiers())):
            self._send_html("Досье не найдено", 404)
            return
        if selected:
            try:
                result = run_dossier_pipeline(
                    DOSSIERS_DIR / selected,
                    mode=mode,
                    cache_dir=self.cache_dir,
                    llm_model=DEMO_MODEL if self.cache_dir != CACHE_DIR else "qwen3:30b-a3b",
                    provider="ollama",
                    allow_cache_only=True,
                )
                directory = DOSSIERS_DIR / selected
                meta = strict_json((directory / "dossier_meta.json").read_text(encoding="utf-8"))
                court_path = directory / "court_cases.json"
                if court_path.is_file():
                    acts = {
                        a["case_number"]: a["text"] for a in strict_json(court_path.read_bytes())
                    }
                if meta.get("borrower_document"):
                    pages = build_document_digest(directory / meta["borrower_document"])[
                        "relevant_pages"
                    ]
            except Exception as exc:
                logging.getLogger(__name__).error("demo_failed type=%s", type(exc).__name__)
                err = "Не удалось открыть пример. Проверьте выгрузки и наличие pdftotext."
        self._send_html(
            render_page(
                selected, mode, result, err, pages=pages, acts=acts, cp3=self.cache_dir != CACHE_DIR
            )
        )

    def do_POST(self) -> None:
        if self.path not in ("/custom", "/court", "/recheck"):
            self._send_html("Not found", 404)
            return
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + self.headers.get("Host", ""):
            self._send_html("Запрос с другого сайта отклонён", 403)
            return
        court_only = self.path == "/court"
        mode = "deterministic" if court_only else "hybrid"
        cp3 = self.cache_dir != CACHE_DIR
        fields = {}

        def form_error(message, status):
            page = (
                render_act(BRAND, CSS + COURT_STYLE, error=message, values=fields)
                if court_only
                else render_page(None, mode, None, message, cp3=cp3)
            )
            self._send_html(page, status)

        try:
            length = self.headers.get("Content-Length", "")
            if not length.isdecimal() or len(length) > 10 or not 0 < int(length) <= MAX_BODY:
                form_error("Размер запроса вне допустимого диапазона.", 413)
                return
            raw = self.rfile.read(int(length))
            if len(raw) != int(length):
                raise InputError("Загрузка прервалась.")
            fields, suffix, data = parse_form(self.headers.get("Content-Type", ""), raw)
            if self.path == "/recheck":
                if suffix or set(fields) != {"text"}:
                    raise InputError("Для копии d09 нужен только текст отчётности.")
                result = recheck_example(fields["text"])
                self._send_html(
                    render_page(
                        EXAMPLE.name, "deterministic", result, pages=result["pages"], cp3=cp3
                    )
                )
                return
            mode = fields.get("mode", mode)
            result = run_custom(fields, suffix, data, court_only=court_only)
            body = (
                render_act(BRAND, CSS + COURT_STYLE, result=result)
                if court_only
                else render_page(
                    None,
                    mode,
                    result,
                    pages=result.get("pages"),
                    acts=result.get("uploaded_acts"),
                    cp3=cp3,
                )
            )
        except InputError as exc:
            form_error(str(exc), 400)
            return
        except Exception as exc:
            logging.getLogger(__name__).error("custom_failed type=%s", type(exc).__name__)
            form_error("Не удалось обработать досье. Проверьте входные данные.", 500)
            return
        self._send_html(body)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--cp3", action="store_true", help="Воспроизвести ответы ЧП3 без подключения к модели"
    )
    parser.add_argument("--demo", action="store_true", help="Открыть готовое досье из кэша ЧП3")
    args = parser.parse_args()

    class Handler(CreditLensHandler):
        cache_dir = (
            VALIDATION_DIR / "checkpoint3" / "llm_cache" if args.cp3 or args.demo else CACHE_DIR
        )
        demo = args.demo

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
