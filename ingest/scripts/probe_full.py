#!/usr/bin/env python3
"""Dump every row on a given PDF page with full geometry/font detail.

Usage:
    uv run python scripts/probe_full.py 75 89 130 525
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import fitz
from chaucer_ingest.extract import (
    Row,
    RowKind,
    classify_row,
    detect_body_font_size,
    detect_page_body_size,
    extract_page_rows,
)

PDF = ROOT.parent / "The Riverside Chaucer.pdf"


def dump_page(doc: fitz.Document, page_num: int, body_size: float) -> None:
    page = doc[page_num - 1]
    w, h = page.rect.width, page.rect.height
    rows = extract_page_rows(page, page_num)
    spans = [s for r in rows for s in r.spans]
    cols_seen = sorted({(r.col_x0, r.col_x1) for r in rows if r.col_x1 > r.col_x0})
    if not cols_seen:
        cols_seen = [(0.0, w)]
    pp = detect_page_body_size(spans, h, cols_seen)
    if pp:
        body_size = pp

    print(f"\n=== PDF page {page_num}  rows={len(rows)}  size={w:.0f}x{h:.0f}  body~{body_size} (per-page) ===")
    print(f"  {'kind':14s} c {'y':>6} {'x0':>6} {'x1':>6} {'sz':>4}  text")
    for r in rows:
        cr = classify_row(r, body_font_size=body_size, page_height=h, page_width=w)
        txt = r.text()[:90]
        ln = f"[{cr.line_number}]" if cr.line_number else ""
        print(
            f"  {cr.kind:14s} {r.column} {r.y:6.1f} {r.x_min:6.1f} {r.x_max:6.1f} "
            f"{r.max_size:4.1f}  {ln}{txt}"
        )


def main() -> None:
    pages = [int(p) for p in sys.argv[1:]] or [75]
    doc = fitz.open(PDF)
    body = detect_body_font_size(doc)
    print(f"PDF pages: {doc.page_count}, estimated body font size: {body}")
    for pn in pages:
        if 1 <= pn <= doc.page_count:
            dump_page(doc, pn, body)


if __name__ == "__main__":
    main()
