"""Сборка Word-отчёта (.docx) из Markdown без внешних библиотек (чистый OOXML / zipfile).

Поддерживает:
- Заголовки `#`, `##`, `###`
- Таблицы Markdown `| ... |` с тёмно-синей шапкой и зеброй
- Маркированные списки `- ...`
- Цитаты / блоки `> ...`
- Кодовые блоки ```...```
- Жирный шрифт `**...**`, моноширинный `` `...` `` и ссылки `[текст](url)`.
"""
from __future__ import annotations

import argparse
import html
from pathlib import Path
import re
import zipfile

CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>
"""

ROOT_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"""

STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:docDefaults>
    <w:rPrDefault>
      <w:rPr>
        <w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>
        <w:sz w:val="21"/>
        <w:szCs w:val="21"/>
      </w:rPr>
    </w:rPrDefault>
    <w:pPrDefault>
      <w:pPr>
        <w:spacing w:after="120" w:line="260" w:lineRule="auto"/>
      </w:pPr>
    </w:pPrDefault>
  </w:docDefaults>
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Title">
    <w:name w:val="Title"/>
    <w:pPr><w:spacing w:before="0" w:after="180"/><w:keepNext/></w:pPr>
    <w:rPr><w:b/><w:color w:val="162436"/><w:sz w:val="38"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading1">
    <w:name w:val="heading 1"/>
    <w:pPr><w:spacing w:before="260" w:after="100"/><w:keepNext/></w:pPr>
    <w:rPr><w:b/><w:color w:val="162436"/><w:sz w:val="28"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading2">
    <w:name w:val="heading 2"/>
    <w:pPr><w:spacing w:before="180" w:after="80"/><w:keepNext/></w:pPr>
    <w:rPr><w:b/><w:color w:val="233B4D"/><w:sz w:val="24"/></w:rPr>
  </w:style>
</w:styles>
"""


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _inline_runs(text: str, rels: list[tuple[str, str]], *, base_rpr: str = "") -> str:
    pattern = r"(\[[^\]]+\]\(https?://[^)]+\)|\*\*.+?\*\*|`[^`]+`)"
    out: list[str] = []
    for tok in re.split(pattern, text):
        if not tok:
            continue
        m_link = re.fullmatch(r"\[([^\]]+)\]\((https?://[^)]+)\)", tok)
        if m_link:
            rid = f"rIdLink{len(rels) + 10}"
            rels.append((rid, m_link.group(2)))
            out.append(
                f'<w:hyperlink r:id="{rid}"><w:r><w:rPr>{base_rpr}<w:color w:val="0E7C7B"/><w:u w:val="single"/></w:rPr>'
                f'<w:t xml:space="preserve">{_esc(m_link.group(1))}</w:t></w:r></w:hyperlink>'
            )
        elif tok.startswith("**") and tok.endswith("**"):
            out.append(
                f'<w:r><w:rPr>{base_rpr}<w:b/></w:rPr><w:t xml:space="preserve">{_esc(tok[2:-2])}</w:t></w:r>'
            )
        elif tok.startswith("`") and tok.endswith("`"):
            out.append(
                f'<w:r><w:rPr>{base_rpr}<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas"/><w:sz w:val="18"/></w:rPr>'
                f'<w:t xml:space="preserve">{_esc(tok[1:-1])}</w:t></w:r>'
            )
        else:
            out.append(
                f'<w:r><w:rPr>{base_rpr}</w:rPr><w:t xml:space="preserve">{_esc(tok)}</w:t></w:r>'
            )
    return "".join(out)


def _render_table(lines: list[str], rels: list[tuple[str, str]]) -> str:
    rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in lines]
    rows = [r for r in rows if not all(re.fullmatch(r":?-+:?", c) for c in r)]
    if not rows:
        return ""
    ncols = len(rows[0])
    total_dxa = 9400
    col_w = total_dxa // max(ncols, 1)
    grid_cols = "".join(f'<w:gridCol w:w="{col_w}"/>' for _ in range(ncols))

    xml_rows: list[str] = []
    for r_idx, r_vals in enumerate(rows):
        is_hdr = r_idx == 0
        fill = "162436" if is_hdr else ("F4F6F9" if r_idx % 2 == 1 else "FFFFFF")
        rpr = '<w:b/><w:color w:val="FFFFFF"/><w:sz w:val="18"/>' if is_hdr else '<w:sz w:val="18"/>'
        tr_pr = "<w:trPr><w:cantSplit/>" + ("<w:tblHeader/>" if is_hdr else "") + "</w:trPr>"
        cells: list[str] = []
        for c_idx in range(ncols):
            val = r_vals[c_idx] if c_idx < len(r_vals) else ""
            cells.append(
                f"<w:tc><w:tcPr><w:tcW w:w=\"{col_w}\" w:type=\"dxa\"/>"
                f"<w:shd w:val=\"clear\" w:color=\"auto\" w:fill=\"{fill}\"/>"
                "<w:tcBorders>"
                "<w:top w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"DCE2E8\"/>"
                "<w:left w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"DCE2E8\"/>"
                "<w:bottom w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"DCE2E8\"/>"
                "<w:right w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"DCE2E8\"/>"
                "</w:tcBorders>"
                "<w:tcMar><w:top w:w=\"70\" w:type=\"dxa\"/><w:left w:w=\"90\" w:type=\"dxa\"/>"
                "<w:bottom w:w=\"70\" w:type=\"dxa\"/><w:right w:w=\"90\" w:type=\"dxa\"/></w:tcMar>"
                "</w:tcPr>"
                f"<w:p><w:pPr><w:spacing w:after=\"40\" w:line=\"230\" w:lineRule=\"auto\"/></w:pPr>"
                f"{_inline_runs(val, rels, base_rpr=rpr)}</w:p></w:tc>"
            )
        xml_rows.append(f"<w:tr>{tr_pr}{''.join(cells)}</w:tr>")

    return (
        "<w:tbl><w:tblPr><w:tblW w:w=\"9400\" w:type=\"dxa\"/><w:tblLayout w:type=\"fixed\"/></w:tblPr>"
        f"<w:tblGrid>{grid_cols}</w:tblGrid>{''.join(xml_rows)}</w:tbl><w:p/>"
    )


def markdown_to_docx(md_text: str, out_docx: Path) -> None:
    lines = md_text.splitlines()
    body_parts: list[str] = []
    rels: list[tuple[str, str]] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if not ln.strip() or ln.strip() == "---":
            i += 1
            continue
        if ln.startswith("```"):
            code_lines: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1
            for cl in code_lines:
                body_parts.append(
                    "<w:p><w:pPr><w:shd w:val=\"clear\" w:color=\"auto\" w:fill=\"F4F6F9\"/>"
                    "<w:spacing w:after=\"20\" w:line=\"220\" w:lineRule=\"auto\"/><w:ind w:left=\"200\"/></w:pPr>"
                    "<w:r><w:rPr><w:rFonts w:ascii=\"Consolas\" w:hAnsi=\"Consolas\"/><w:sz w:val=\"17\"/></w:rPr>"
                    f"<w:t xml:space=\"preserve\">{_esc(cl)}</w:t></w:r></w:p>"
                )
            body_parts.append("<w:p/>")
            continue
        if ln.startswith("|"):
            tbl_lines: list[str] = []
            while i < len(lines) and lines[i].startswith("|"):
                tbl_lines.append(lines[i])
                i += 1
            body_parts.append(_render_table(tbl_lines, rels))
            continue
        if ln.startswith("# "):
            body_parts.append(f"<w:p><w:pPr><w:pStyle w:val=\"Title\"/></w:pPr>{_inline_runs(ln[2:].strip(), rels)}</w:p>")
        elif ln.startswith("## "):
            body_parts.append(f"<w:p><w:pPr><w:pStyle w:val=\"Heading1\"/></w:pPr>{_inline_runs(ln[3:].strip(), rels)}</w:p>")
        elif ln.startswith("### "):
            body_parts.append(f"<w:p><w:pPr><w:pStyle w:val=\"Heading2\"/></w:pPr>{_inline_runs(ln[4:].strip(), rels)}</w:p>")
        elif ln.startswith("- "):
            body_parts.append(
                "<w:p><w:pPr><w:ind w:left=\"360\" w:hanging=\"180\"/><w:spacing w:after=\"60\"/></w:pPr>"
                "<w:r><w:t xml:space=\"preserve\">• </w:t></w:r>"
                f"{_inline_runs(ln[2:].strip(), rels)}</w:p>"
            )
        elif ln.startswith("> "):
            body_parts.append(
                "<w:p><w:pPr><w:ind w:left=\"280\"/><w:shd w:val=\"clear\" w:color=\"auto\" w:fill=\"F4F6F9\"/></w:pPr>"
                f"{_inline_runs(ln[2:].strip(), rels, base_rpr='<w:i/>')}</w:p>"
            )
        else:
            body_parts.append(f"<w:p>{_inline_runs(ln.strip(), rels)}</w:p>")
        i += 1

    sect_pr = (
        "<w:sectPr><w:pgSz w:w=\"11906\" w:h=\"16838\"/>"
        "<w:pgMar w:top=\"1020\" w:right=\"1134\" w:bottom=\"1020\" w:left=\"1247\"/></w:sectPr>"
    )
    doc_xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        "<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\" "
        "xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">"
        f"<w:body>{''.join(body_parts)}{sect_pr}</w:body></w:document>"
    )

    doc_rels = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
        '  <Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
    ]
    for rid, url in rels:
        doc_rels.append(
            f'  <Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="{_esc(url)}" TargetMode="External"/>'
        )
    doc_rels.append("</Relationships>")

    out_docx.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", ROOT_RELS_XML)
        zf.writestr("word/styles.xml", STYLES_XML)
        zf.writestr("word/_rels/document.xml.rels", "\n".join(doc_rels))
        zf.writestr("word/document.xml", doc_xml)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_md", type=Path)
    parser.add_argument("output_docx", type=Path)
    args = parser.parse_args()
    markdown_to_docx(args.input_md.read_text(encoding="utf-8"), args.output_docx)
    print(f"Сформирован DOCX: {args.output_docx} ({args.output_docx.stat().st_size} байт)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
