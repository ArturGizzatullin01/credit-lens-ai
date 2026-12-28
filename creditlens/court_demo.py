"""Сборка всех карточек в один переносимый HTML без сервера и внешних зависимостей."""

import argparse
from pathlib import Path

from creditlens.court_run import DATA
from creditlens.web_courts import STYLE, case_view
from creditlens.web_ui import BRAND, CSS


def standalone():
    # Только активное дело попадает в DOM. Ссылки на номера абзацев уникальны.
    templates = "".join(f'<template id="case{i}">{case_view(i)}</template>' for i in range(2, 31))
    brand = BRAND.replace('href="/"', 'href="?case=1"')
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>CreditLens · 30 судебных решений</title><style>{CSS}{STYLE}</style></head>
    <body class="courts">
    <header>{brand}<a href="#scores">Результаты</a></header>
    {case_view(1)}{templates}
    <script>
      const index = new URLSearchParams(location.search).get("case");
      const page = document.getElementById("case" + index);
      if (page instanceof HTMLTemplateElement) {{
        document.querySelector("main").replaceWith(page.content.cloneNode(true));
      }}
    </script></body></html>"""


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=DATA / "replay" / "qwen27" / "CreditLens.html")
    args = cli.parse_args()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(standalone(), encoding="utf-8")
