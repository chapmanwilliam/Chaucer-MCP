#!/usr/bin/env python3
"""Smoke-test the extractor on a few known pages (GP start, KnT, Troilus)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import fitz
from chaucer_ingest.extract import (
    ClassifiedRow, Row, RowKind, classify_row, detect_body_font_size, extract_rows,
)

PDF = ROOT.parent / "The Riverside Chaucer.pdf"


def dump_page(doc: fitz.Document, page_num: int, body_size: float, limit: int = 30) -> None:
    page = doc[page_num - 1]
    w, h = page.rect.width, page.rect.height
    rows: list[Row] = []
    for r in extract_rows(doc):
        if r.page_num == page_num:
            rows.append(r)
        elif r.page_num > page_num:
            break
    print(f"\n=== PDF page {page_num}  ({len(rows)} rows, {w:.0f}x{h:.0f}) ===")
    shown = 0
    for r in rows:
        cr = classify_row(r, body_font_size=body_size, page_height=h, page_width=w)
        marker = f"  [L{cr.line_number}]" if cr.line_number else ""
        print(f"  {cr.kind:14s} y={r.y:6.1f}  sz={r.max_size:4.1f}{marker}  {cr.text[:90]}")
        shown += 1
        if shown >= limit:
            print("  ...")
            break


def main() -> None:
    doc = fitz.open(PDF)
    body = detect_body_font_size(doc)
    print(f"PDF pages: {doc.page_count}, estimated body font size: {body}")
    # Pages to probe:
    #   75  = GP opening (confirmed earlier)
    #   76  = more GP
    #   90  = somewhere in GP / KnT
    for pn in [75, 76, 90, 130]:
        if pn <= doc.page_count:
            dump_page(doc, pn, body)


if __name__ == "__main__":
    main()
