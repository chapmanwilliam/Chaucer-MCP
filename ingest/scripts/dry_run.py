"""Dry-run the chunker: build chunks for CT + Troilus + short works,
write them to data/chunks.jsonl, and print a representative sample.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import fitz
import yaml

from chaucer_ingest.chunker import chunk_all, load_anchors


PDF = ROOT.parent / "The Riverside Chaucer.pdf"
ANCHORS = ROOT.parent / "data" / "anchors.json"
CFG = ROOT / "config.yaml"
OUT = ROOT.parent / "data" / "chunks.jsonl"
SAMPLE = ROOT.parent / "data" / "dry-run-sample.txt"


def _preview(text: str, n: int = 220) -> str:
    t = text.replace("\n", " / ")
    return t[:n] + ("…" if len(t) > n else "")


def main() -> None:
    cfg = yaml.safe_load(CFG.read_text())
    chunking = cfg.get("chunking", {})
    target_lines = int(chunking.get("target_verse_lines", 400))
    max_chars = int(chunking.get("max_chunk_chars", 4500))
    min_chars = int(chunking.get("min_chunk_chars", 200))

    print(f"Loading PDF...")
    doc = fitz.open(PDF)
    print(f"Loading anchors from {ANCHORS}")
    anchors = load_anchors(str(ANCHORS))
    print(f"  works={len(anchors.works)} tales={len(anchors.tales)} "
          f"troilus={len(anchors.troilus_books)}")

    print(f"Chunking (target={target_lines} lines, max={max_chars} chars)...")
    chunks = chunk_all(
        doc, anchors,
        target_lines=target_lines, max_chars=max_chars, min_chars=min_chars,
    )
    print(f"  produced {len(chunks)} chunks")

    # Write JSONL
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps({
                "id": c.id,
                "text": c.text,
                "metadata": c.metadata.model_dump(),
            }) + "\n")
    print(f"  wrote {OUT}")

    # Aggregate stats per work
    by_work: dict[str, int] = {}
    for c in chunks:
        by_work[c.metadata.work] = by_work.get(c.metadata.work, 0) + 1
    print("\nChunks per work:")
    for w in sorted(by_work):
        print(f"  {w:12s} {by_work[w]:4d}")

    # Sample: first chunk of each tale, plus one mid-chunk
    sample_lines: list[str] = []
    seen_groups: set[str] = set()
    for c in chunks:
        key = (
            c.metadata.work + "|" + c.metadata.tale +
            "|" + c.metadata.book + "|first"
        )
        if key in seen_groups:
            continue
        seen_groups.add(key)
        md = c.metadata
        loc = []
        if md.fragment: loc.append(f"frag={md.fragment}")
        if md.tale: loc.append(f"tale={md.tale}")
        if md.book: loc.append(f"book={md.book}")
        loc_str = " ".join(loc) if loc else ""
        sample_lines.append(
            f"{c.id}\n  work={md.work} {loc_str} "
            f"lines={md.line_start}-{md.line_end} "
            f"pdf={md.pdf_page_start}-{md.pdf_page_end} "
            f"chars={md.char_count}\n  {_preview(c.text)}\n"
        )

    sample_text = "\n".join(sample_lines)
    SAMPLE.write_text(sample_text, encoding="utf-8")
    print(f"\nWrote sample to {SAMPLE}")
    print(f"\n=== Sample of {len(seen_groups)} chunk groups ===")
    print(sample_text[:6000])
    if len(sample_text) > 6000:
        print(f"... ({len(sample_text) - 6000} more chars in {SAMPLE})")


if __name__ == "__main__":
    main()
