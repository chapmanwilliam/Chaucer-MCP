"""Build a bookmarked copy of The Riverside Chaucer.

Reads:
  - The Riverside Chaucer.pdf            (source)
  - data/anchors.json                    (work / tale / Troilus-book PDF pages)
  - data/chunks.jsonl                    (used to seed the line→page interpolation
                                          tables for finer-grained named destinations)

Writes:
  - data/The Riverside Chaucer - bookmarked.pdf

Outline structure:
  Canterbury Tales
    Fragment I
      General Prologue
      The Knight's Tale
      ... (sub-prologues nested under their tales when applicable)
    Fragment II
      ...
  Troilus and Criseyde
    Book I
    Book II
    ...
  Dream Visions
    Book of the Duchess
    The House of Fame
    ...
  Boece
  A Treatise on the Astrolabe
  The Romaunt of the Rose
  Explanatory Notes

Named destinations (used by the MCP server's chaucer_get_pdf_link tool):
  - One per work          : `gp`, `knt`, `tr_i`, `bd`, `boece`, ...
  - One per CT tale       : `knt`, `wbp`, `pardt`, ...
  - One per Troilus book  : `tr_i`, `tr_ii`, ...
  - Every 10 lines within each verse tale, e.g. `knt_0860`, `knt_0870`, ...
  - Every 10 lines within each Troilus book, e.g. `tr_i_0001`, `tr_i_0011`, ...

Each named-dest "key" is lower-case and uses underscores. The MCP server
joins these with `#nameddest=` to make a deep link into the R2-hosted PDF.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pypdf import PdfReader, PdfWriter
from pypdf.generic import Fit

from chaucer_ingest.models import CT_TALES, WORKS


PDF_IN = ROOT.parent / "The Riverside Chaucer.pdf"
PDF_OUT = ROOT.parent / "data" / "The Riverside Chaucer - bookmarked.pdf"
ANCHORS = ROOT.parent / "data" / "anchors.json"
CHUNKS = ROOT.parent / "data" / "chunks.jsonl"


# Canonical Troilus book line counts (used for line→page interpolation
# inside each book).
TROILUS_BOOK_LINES = {"I": 1092, "II": 1757, "III": 1820, "IV": 1701, "V": 1869}


def _interp_page(line: int, line_start: int, line_end: int,
                 page_start: int, page_end: int) -> int:
    if line_end <= line_start or page_end <= page_start:
        return page_start
    frac = (line - line_start) / (line_end - line_start)
    frac = max(0.0, min(1.0, frac))
    return int(round(page_start + frac * (page_end - page_start)))


def _slug(*parts: str) -> str:
    return "_".join(p for p in parts if p).lower().replace(" ", "_")


def _ct_tale_pages(anchors: dict) -> list[tuple[str, int, str, int, int]]:
    """Return [(code, anchor_page_or_interp, fragment, line_start, line_end), ...]
    for every CT tale, with the same interpolation logic as the chunker so the
    bookmarked-PDF anchors line up with the indexed chunks."""
    cum: list[int] = [0]
    for t in CT_TALES:
        cum.append(cum[-1] + (t.line_end - t.line_start + 1))
    cum_at_start = cum[:-1]

    pinned: list[Optional[int]] = [None] * len(CT_TALES)
    for i, t in enumerate(CT_TALES):
        if t.code in anchors.get("tales", {}):
            pinned[i] = int(anchors["tales"][t.code])

    out: list[tuple[str, int, str, int, int]] = []
    n = len(CT_TALES)
    for i, t in enumerate(CT_TALES):
        if pinned[i] is not None:
            page = pinned[i]
        else:
            j_prev = i - 1
            while j_prev >= 0 and pinned[j_prev] is None:
                j_prev -= 1
            j_next = i + 1
            while j_next < n and pinned[j_next] is None:
                j_next += 1
            if j_prev >= 0 and j_next < n:
                p_prev, p_next = pinned[j_prev], pinned[j_next]
                l_prev, l_next = cum_at_start[j_prev], cum_at_start[j_next]
                if l_next > l_prev and p_next > p_prev:
                    frac = (cum_at_start[i] - l_prev) / (l_next - l_prev)
                    page = int(p_prev + frac * (p_next - p_prev))
                    if page >= p_next:
                        page = p_next - 1
                    if page < p_prev:
                        page = p_prev
                else:
                    page = p_prev
            elif j_prev >= 0:
                page = pinned[j_prev]
            elif j_next < n:
                page = pinned[j_next]
            else:
                continue
        out.append((t.code, page, t.fragment, t.line_start, t.line_end))
    return out


def main() -> None:
    if not PDF_IN.exists():
        sys.exit(f"Source PDF not found: {PDF_IN}")
    anchors = json.loads(ANCHORS.read_text())
    works_anchored = anchors.get("works", {})
    troilus_books = anchors.get("troilus_books", {})

    print(f"Reading {PDF_IN.name}...")
    reader = PdfReader(str(PDF_IN))
    writer = PdfWriter(clone_from=reader)
    n_pages = len(writer.pages)
    print(f"  {n_pages} pages")

    def add_dest(name: str, pdf_page_1based: int) -> None:
        page_idx = max(0, min(n_pages - 1, pdf_page_1based - 1))
        writer.add_named_destination(name, page_idx)

    def add_outline(title: str, pdf_page_1based: int, parent=None):
        page_idx = max(0, min(n_pages - 1, pdf_page_1based - 1))
        return writer.add_outline_item(title, page_idx, parent=parent, fit=Fit.fit())

    work_def = {w.id: w for w in WORKS}
    ct_tale_table = _ct_tale_pages(anchors)

    # End-page lookup: end of CT tale i = start of tale i+1 (or BD - 1).
    bd_page = works_anchored.get("bd")
    end_pages: dict[str, int] = {}
    for idx, (code, page, _frag, _ls, _le) in enumerate(ct_tale_table):
        nxt = ct_tale_table[idx + 1][1] if idx + 1 < len(ct_tale_table) else (bd_page - 1 if bd_page else page + 20)
        end_pages[code] = max(page, nxt - 1)

    # ---- Top-level outline tree
    print("Building outline...")

    # Canterbury Tales
    if "ct" in works_anchored:
        ct_root = add_outline("The Canterbury Tales", works_anchored["ct"])
        add_dest("ct", works_anchored["ct"])
        # Group tales by fragment
        frag_nodes: dict[str, object] = {}
        for code, page, frag, ls, le in ct_tale_table:
            if frag and frag not in frag_nodes:
                first_page_in_frag = next(p for c, p, f, *_ in ct_tale_table if f == frag)
                frag_nodes[frag] = add_outline(f"Fragment {frag}", first_page_in_frag, parent=ct_root)
            tale_def = next(t for t in CT_TALES if t.code == code)
            add_outline(tale_def.title, page, parent=frag_nodes.get(frag))
            add_dest(_slug(code), page)
            # Per-10-line named destinations within verse tales (skip the
            # two prose tales — those are cited by section, not line).
            if code not in ("Mel", "ParsT"):
                end_page = end_pages[code]
                line_step = 10
                line = (ls // line_step + 1) * line_step
                while line <= le:
                    p = _interp_page(line, ls, le, page, end_page)
                    add_dest(_slug(code) + f"_{line:04d}", p)
                    line += line_step

    # Troilus
    if "troilus" in works_anchored:
        tr_root = add_outline("Troilus and Criseyde", works_anchored["troilus"])
        add_dest("tr", works_anchored["troilus"])
        books_sorted = sorted(troilus_books.items(), key=lambda kv: kv[1])
        lgw_page = works_anchored.get("lgw")
        for idx, (book, page) in enumerate(books_sorted):
            end_page = books_sorted[idx + 1][1] - 1 if idx + 1 < len(books_sorted) else (lgw_page - 1 if lgw_page else page + 30)
            add_outline(f"Book {book}", page, parent=tr_root)
            add_dest(f"tr_{book.lower()}", page)
            n_canonical = TROILUS_BOOK_LINES.get(book, end_page - page + 1)
            line = 1
            while line <= n_canonical:
                p = _interp_page(line, 1, n_canonical, page, end_page)
                add_dest(f"tr_{book.lower()}_{line:04d}", p)
                line += 10

    # Dream Visions group
    dv_works = [("bd", "Book of the Duchess"),
                ("hf", "The House of Fame"),
                ("anel", "Anelida and Arcite"),
                ("pf", "The Parliament of Fowls"),
                ("lgw", "The Legend of Good Women")]
    dv_anchored = [(w, t) for (w, t) in dv_works if w in works_anchored]
    if dv_anchored:
        dv_root = add_outline("Dream Visions", works_anchored[dv_anchored[0][0]])
        for w, t in dv_anchored:
            add_outline(t, works_anchored[w], parent=dv_root)
            add_dest(w, works_anchored[w])

    # Short Poems group (single anchor; no per-poem inner anchors yet)
    if "shortpoems" in works_anchored:
        add_outline("The Short Poems", works_anchored["shortpoems"])
        add_dest("shortpoems", works_anchored["shortpoems"])

    # Boece
    if "boece" in works_anchored:
        add_outline("Boece", works_anchored["boece"])
        add_dest("boece", works_anchored["boece"])

    # Astrolabe
    if "astrolabe" in works_anchored:
        add_outline("A Treatise on the Astrolabe", works_anchored["astrolabe"])
        add_dest("astrolabe", works_anchored["astrolabe"])

    # Romaunt
    if "romaunt" in works_anchored:
        add_outline("The Romaunt of the Rose", works_anchored["romaunt"])
        add_dest("romaunt", works_anchored["romaunt"])

    # Back-matter: Explanatory Notes (heuristic page from heading scan)
    add_outline("Explanatory Notes", 847)
    add_dest("explanatory_notes", 847)

    print(f"Writing {PDF_OUT}...")
    PDF_OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(PDF_OUT, "wb") as f:
        writer.write(f)
    size_mb = PDF_OUT.stat().st_size / (1024 * 1024)
    print(f"  done — {size_mb:.1f} MB")


if __name__ == "__main__":
    main()
