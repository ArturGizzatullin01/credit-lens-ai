"""Рисует схему C4 Containers в формате SVG с помощью стандартной библиотеки.

python3 scripts/draw_c4_containers.py
# PNG на macOS
qlmanage -t -s 2000 -o docs/architecture docs/architecture/creditlens-c4-containers.svg
"""

from __future__ import annotations

from html import escape
from pathlib import Path

OUT = (
    Path(__file__).resolve().parent.parent
    / "docs"
    / "architecture"
    / "creditlens-c4-containers.svg"
)

W, H = 1480, 940
INK, MUTED, LINE, FILL_SYS, FILL_INNER = "#111111", "#555555", "#5f5f5f", "#e6e6e6", "#f4f4f4"
FONT = "Arial, Helvetica, sans-serif"
parts: list[str] = []


def text(
    x: float,
    y: float,
    s: str,
    size: int = 16,
    color: str = INK,
    weight: str = "normal",
    anchor: str = "start",
) -> None:
    parts.append(
        f'<text x="{x}" y="{y}" font-family="{FONT}" font-size="{size}" fill="{color}" '
        f'font-weight="{weight}" text-anchor="{anchor}">{escape(s)}</text>'
    )


def box(
    x: float,
    y: float,
    w: float,
    h: float,
    kind: str,
    title: str,
    lines: list[str],
    fill: str = "#ffffff",
    dashed: bool = False,
    title_size: int = 19,
) -> None:
    dash = ' stroke-dasharray="7 5"' if dashed else ""
    parts.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{LINE}" '
        f'stroke-width="1.6"{dash}/>'
    )
    text(x + 16, y + 28, kind, 14, MUTED)
    text(x + 16, y + 56, title, title_size, INK, "bold")
    for i, ln in enumerate(lines):
        text(x + 16, y + 82 + i * 21, ln, 15, INK)


def small(
    x: float, y: float, w: float, h: float, title: str, sub: str, fill: str = "#ffffff"
) -> None:
    parts.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{LINE}" '
        'stroke-width="1.3"/>'
    )
    text(x + w / 2, y + 24, title, 15, INK, "bold", "middle")
    text(x + w / 2, y + 44, sub, 13, MUTED, "normal", "middle")


def arrow(
    points: list[tuple[float, float]],
    label: str = "",
    lx: float | None = None,
    ly: float | None = None,
    dashed: bool = False,
    anchor: str = "middle",
    both: bool = False,
) -> None:
    d = "M " + " L ".join(f"{x} {y}" for x, y in points)
    dash = ' stroke-dasharray="7 5"' if dashed else ""
    start = ' marker-start="url(#head-rev)"' if both else ""
    parts.append(
        f'<path d="{d}" fill="none" stroke="{LINE}" stroke-width="1.8"{dash} '
        f'marker-end="url(#head)"{start}/>'
    )
    if label:
        for i, ln in enumerate(label.split("\n")):
            text(
                lx if lx is not None else 0,
                (ly if ly is not None else 0) + i * 18,
                ln,
                14,
                INK,
                "normal",
                anchor,
            )


parts.append(
    "<defs>"
    '<marker id="head" markerWidth="12" markerHeight="10" refX="11" refY="5" orient="auto"><path '
    f'd="M0,0 L12,5 L0,10 z" fill="{LINE}"/></marker>'
    '<marker id="head-rev" markerWidth="12" markerHeight="10" refX="1" refY="5" orient="auto">'
    f'<path d="M12,0 L0,5 L12,10 z" fill="{LINE}"/></marker>'
    "</defs>"
)
parts.append(f'<rect width="{W}" height="{H}" fill="#ffffff"/>')

# Пользователь
box(
    15,
    90,
    245,
    150,
    "Пользователь",
    "Кредитный аналитик",
    ["Готовит досье,", "проверяет черновик", "и вопросы контролёра"],
)

# Граница системы
parts.append(
    f'<rect x="330" y="20" width="775" height="860" fill="none" stroke="{MUTED}" '
    'stroke-width="1.4" stroke-dasharray="4 4"/>'
)
text(346, 46, "Система CreditLens AI", 16, MUTED, "bold")

# Контейнеры входа
box(
    350,
    70,
    360,
    150,
    "Контейнер · Python http.server",
    "Web UI аналитика",
    ["Досье и режим, сверка с ГИР БО,", "риски, черновик со ссылками,", "токены и время прогона"],
)
box(
    740,
    70,
    350,
    150,
    "Контейнер · Python CLI",
    "CLI и прогон валидации",
    ["pipeline.py по одному досье;", "run_validation.py: 12 досье,", "метрики качества и затрат"],
)

# Пайплайн
px, py, pw, ph = 350, 270, 740, 420
box(px, py, pw, ph, "Контейнер · Python-пакет creditlens", "Пайплайн CreditLens", [], fill=FILL_SYS)
bw, bh = 210, 56
r1y, r2y = py + 95, py + 255
c1, c2, c3 = px + 25, px + 265, px + 505
small(c1, r1y, bw, bh, "Приём досье", "статусы источников", FILL_INNER)
small(c2, r1y, bw, bh, "Предобработка", "PDF, ЕГРЮЛ, ГИР БО", FILL_INNER)
small(c3, r1y, bw, bh, "Извлечение фактов", "LLM или парсер", "#ffffff")
small(c3, r2y, bw, bh, "Сверка и риски", "рубли, ГИР БО, правила", FILL_INNER)
small(c2, r2y, bw, bh, "Черновик", "ссылки #page=N, SHA-256", FILL_INNER)
small(c1, r2y, bw, bh, "Контролёр результата", "внешний цикл", "#ffffff")
arrow([(c1 + bw, r1y + bh / 2), (c2, r1y + bh / 2)])
arrow([(c2 + bw, r1y + bh / 2), (c3, r1y + bh / 2)])
arrow([(c3 + bw / 2, r1y + bh), (c3 + bw / 2, r2y)])
arrow([(c3, r2y + bh / 2), (c2 + bw, r2y + bh / 2)])
arrow([(c2, r2y + bh / 2), (c1 + bw, r2y + bh / 2)])
# Внутренний цикл вокруг извлечения
ix = c3 + bw
parts.append(
    f'<path d="M {ix} {r1y + 14} C {ix + 26} {r1y - 22}, {ix + 26} {r1y + bh + 22}, {ix} '
    f'{r1y + bh - 14}" '
    f'fill="none" stroke="{LINE}" stroke-width="1.6" marker-end="url(#head)"/>'
)
text(
    c3 + bw / 2 - 20,
    r1y - 14,
    "внутренний цикл: проверка ответа, ≤ 2 попыток",
    13,
    INK,
    "normal",
    "middle",
)
# Внешний цикл: контролёр → извлечение
arrow(
    [
        (c1 + bw / 2, r2y),
        (c1 + bw / 2, r1y + bh + 52),
        (c3 + 40, r1y + bh + 52),
        (c3 + 40, r1y + bh),
    ]
)
text(
    c1 + bw / 2 + 12,
    r1y + bh + 44,
    "перезапуск шага с замечанием, ≤ 2 раундов (без значений ГИР БО)",
    13,
    INK,
)
# Телеметрия
parts.append(
    f'<rect x="{c1}" y="{py + ph - 62}" width="{pw - 50}" height="42" fill="#ffffff" '
    f'stroke="{LINE}" stroke-width="1.2" stroke-dasharray="5 4"/>'
)
text(
    px + pw / 2,
    py + ph - 36,
    "Телеметрия: токены, время генерации и этапов, повторы циклов — в каждом прогоне",
    15,
    INK,
    "normal",
    "middle",
)

# Хранилище
box(
    350,
    750,
    740,
    110,
    "Хранилище · файлы в репозитории",
    "Досье и артефакты прогонов",
    [
        "data/dossiers: PDF и JSON с SHA-256 · ground_truth · кэш ответов LLM с токенами · "
        "отчёты метрик"
    ],
)

# Внешние системы
box(
    1200,
    270,
    265,
    150,
    "Внешний контейнер",
    "LLM-сервер",
    ["Ollama или OpenAI-совм. API;", "Qwen3-30B-A3B (команда),", "qwen3:4b (локально)"],
)
box(1200, 470, 265, 120, "Внешняя система", "Реестры ФНС", ["ЕГРЮЛ и ГИР БО"])
box(
    1200,
    640,
    265,
    140,
    "Внешние системы",
    "КАД, ФССП и др.",
    ["Федресурс, ФНП;", "без ключей — unavailable"],
    dashed=True,
)

# Связи
arrow([(260, 140), (350, 140)], "ИНН,\nдосье", 295, 112)
arrow([(530, 220), (530, 270)], "запуск", 540, 250, anchor="start")
arrow([(915, 220), (915, 270)], "запуск", 925, 250, anchor="start")
arrow([(350, 200), (260, 200)], "черновик,\nвопросы", 295, 222)
arrow([(1090, 330), (1200, 330)], "промпт +\nJSON-схема", 1153, 300)
arrow([(1200, 380), (1090, 380)], "ответ,\nтокены", 1153, 405)
arrow([(1090, 530), (1200, 530)], "по ИНН", 1153, 518, dashed=True)
arrow([(1090, 700), (1200, 700)], "статус", 1153, 688, dashed=True)
arrow(
    [(720, 690), (720, 750)],
    "чтение досье, запись кэша и отчётов",
    732,
    726,
    anchor="start",
    both=True,
)

# Легенда
text(
    20,
    912,
    "- - ->  Целевой сценарий: онлайн-сбор по ИНН. Для воспроизводимого прогона используются "
    "сохранённые выгрузки и кэш ответов LLM.",
    15,
    MUTED,
)

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(
    f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">'
    + "".join(parts)
    + "</svg>\n",
    encoding="utf-8",
)
print(OUT)
