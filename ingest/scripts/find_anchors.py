#!/usr/bin/env python3
"""Run anchor detection and print a report."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chaucer_ingest.anchors import scan_and_anchor
HEADING_CACHE = str(ROOT.parent / "data" / "headings.jsonl")
from chaucer_ingest.models import CT_TALES, WORKS

PDF = ROOT.parent / "The Riverside Chaucer.pdf"
OUT = ROOT.parent / "data" / "anchors.json"


def main() -> None:
    anchors, headings = scan_and_anchor(str(PDF), cache_path=HEADING_CACHE)

    print("\n=== WORKS ===")
    for w in WORKS:
        page = anchors.works.get(w.id)
        mark = "✓" if page else "✗"
        print(f"  {mark} {w.id:12s}  p{page or '---':>4}  {w.title}")

    print("\n=== CT TALES ===")
    missing = []
    for t in CT_TALES:
        page = anchors.tales.get(t.code)
        mark = "✓" if page else "✗"
        if not page:
            missing.append(t.code)
        print(f"  {mark} {t.code:7s} frag={t.fragment:4s}  p{page or '---':>4}  {t.title}")
    print(f"\n  Missing: {len(missing)} tales: {missing}")

    print("\n=== TROILUS BOOKS ===")
    for b in ("I", "II", "III", "IV", "V"):
        page = anchors.troilus_books.get(b)
        mark = "✓" if page else "✗"
        print(f"  {mark} Book {b}  p{page or '---':>4}")

    OUT.write_text(json.dumps({
        "works": anchors.works,
        "tales": anchors.tales,
        "troilus_books": anchors.troilus_books,
    }, indent=2))
    print(f"\nWrote {OUT}")


if __name__ == "__main__":
    main()
