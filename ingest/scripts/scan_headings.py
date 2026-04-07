#!/usr/bin/env python3
"""Walk the full PDF and list every HEADING_MAJOR / HEADING_MINOR we detect,
with its PDF page number. Writes to data/headings.txt."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import fitz
from chaucer_ingest.extract import (
    RowKind, classify_row, detect_body_font_size, extract_rows,
)

PDF = ROOT.parent / "The Riverside Chaucer.pdf"
OUT = ROOT.parent / "data" / "headings.txt"


def main() -> None:
    doc = fitz.open(PDF)
    body = detect_body_font_size(doc)
    print(f"pages={doc.page_count}  body_size={body}")
    lines: list[str] = []
    current_page = -1
    page_width = 642.0
    page_height = 824.0
    for row in extract_rows(doc):
        if row.page_num != current_page:
            current_page = row.page_num
            page = doc[current_page - 1]
            page_width = page.rect.width
            page_height = page.rect.height
        cr = classify_row(row, body_font_size=body, page_height=page_height, page_width=page_width)
        if cr.kind in (RowKind.HEADING_MAJOR, RowKind.HEADING_MINOR):
            lines.append(f"p{row.page_num:>4}  {cr.kind:14s}  sz={row.max_size:4.1f}  {cr.text}")
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {len(lines)} headings to {OUT}")


if __name__ == "__main__":
    main()
