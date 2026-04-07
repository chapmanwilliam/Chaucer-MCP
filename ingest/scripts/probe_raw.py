#!/usr/bin/env python3
"""Dump raw PyMuPDF spans for a page (no grouping) to inspect column geometry."""
from __future__ import annotations
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import fitz

PDF = ROOT.parent / "The Riverside Chaucer.pdf"


def dump(doc, page_num: int, limit: int = 80) -> None:
    page = doc[page_num - 1]
    print(f"\n=== raw spans page {page_num}  size={page.rect.width:.0f}x{page.rect.height:.0f} ===")
    spans = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                spans.append(span)
    spans.sort(key=lambda s: ((s["bbox"][1] + s["bbox"][3]) / 2, s["bbox"][0]))
    print(f"  total spans: {len(spans)}")
    for s in spans[:limit]:
        bb = s["bbox"]
        print(f"  y={(bb[1]+bb[3])/2:6.1f}  x0={bb[0]:6.1f} x1={bb[2]:6.1f} w={bb[2]-bb[0]:5.1f}  sz={s['size']:4.1f}  {s['text'][:70]!r}")


if __name__ == "__main__":
    pages = [int(p) for p in sys.argv[1:]] or [75]
    doc = fitz.open(PDF)
    for p in pages:
        dump(doc, p)
