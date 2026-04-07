"""Dump the first N body lines of selected sections for visual review.

Usage:
    uv run python scripts/dump_body.py
"""

from __future__ import annotations

import json
import os
import sys

import fitz

# Make src/ importable when run as a script
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from chaucer_ingest.body import collect_body
from chaucer_ingest.extract import detect_body_font_size


PDF_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "The Riverside Chaucer.pdf"
)
ANCHORS_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "data", "anchors.json"
)


# (label, anchor_key, anchor_kind, page_window, opening_tokens)
SECTIONS = [
    ("GP", "GP", "tales", 6, ["whan that aprill", "aprill with his", "shoures soote"]),
    ("KnT", "KnT", "tales", 8, ["whilom", "as olde stories", "duc that highte theseus"]),
    ("RvP", "RvP", "tales", 3, ["at trumpyngtoun", "ther gooth a brook", "whan folk hadde laughen", "whan that"]),
    ("Tr Book I", "I", "troilus_books", 6, ["the double sorwe", "double sorwe of troilus"]),
]


def main() -> None:
    with open(ANCHORS_PATH) as f:
        anchors = json.load(f)
    doc = fitz.open(PDF_PATH)
    body_size = detect_body_font_size(doc)
    print(f"# detected body font size: {body_size}\n")

    for label, key, kind, span_pages, openings in SECTIONS:
        page = anchors.get(kind, {}).get(key)
        if not page:
            print(f"## {label}: NO ANCHOR\n")
            continue
        start = int(page)
        end = start + span_pages - 1
        print(f"## {label}  (pdf pages {start}-{end})")
        lines = collect_body(
            doc,
            start_page=start,
            end_page=end,
            body_font_size=body_size,
            opening_tokens=openings,
        )
        for i, ln in enumerate(lines[:50], 1):
            mark = f"[{ln.line_number}]" if ln.line_number else "    "
            print(f"  {i:3d} p{ln.pdf_page} {mark}  {ln.text}")
        print()


if __name__ == "__main__":
    main()
