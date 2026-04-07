"""Chunker for the Riverside Chaucer.

Heading-anchored, line-interpolated chunking. For each tale we know:
- the canonical line range (from CT_TALES / similar)
- the PDF page where the heading appears (from anchors.json)
- the PDF page where the *next* anchor begins

We collect verse body text from that page range, slice it into chunks of
~target_verse_lines visual lines, and stamp each chunk with both its
canonical line range (interpolated within the tale) and its PDF page
range (interpolated likewise). Per-line accuracy is ±~5 lines, which
matches the handoff agreement.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Iterable, Optional

import fitz

from .body import BodyLine, collect_body
from .extract import (
    RowKind,
    classify_row,
    detect_body_font_size,
    detect_page_body_size,
    extract_page_rows,
)
from .models import (
    CT_TALES,
    Chunk,
    ChunkMetadata,
    SectionType,
    TaleDef,
    WORKS,
    WorkDef,
)


# --- Anchor loading ---------------------------------------------------------


@dataclass
class LoadedAnchors:
    works: dict[str, int]
    tales: dict[str, int]
    troilus_books: dict[str, int]


def load_anchors(path: str) -> LoadedAnchors:
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return LoadedAnchors(
        works={k: int(v) for k, v in raw.get("works", {}).items()},
        tales={k: int(v) for k, v in raw.get("tales", {}).items()},
        troilus_books={k: int(v) for k, v in raw.get("troilus_books", {}).items()},
    )


# --- CT tale chunker --------------------------------------------------------


# Tales known to be prose, not verse.
_PROSE_TALES = {"Mel", "ParsT"}

# Opening tokens for tales that have anchors. Used by collect_body to drop
# editorial intros above the verse opening on page 1 of the tale.
_TALE_OPENINGS: dict[str, list[str]] = {
    "GP":    ["whan that aprill", "shoures soote"],
    "KnT":   ["whilom, as olde stories", "highte theseus"],
    "MilP":  ["whan that the knyght"],
    "MilT":  ["whilom ther was dwellynge", "an oxenford"],
    "RvP":   ["whan folk hadde laughen"],
    "RvT":   ["at trumpyngtoun", "ther gooth a brook"],
    "CkP":   ["the cook of londoun"],
    "CkT":   ["a prentys whilom"],
    "MLI":   ["oure hooste sawgh", "oost sawgh"],
    "MLT":   ["in surrye whilom"],
    "WBP":   ["experience, though noon auctoritee"],
    "WBT":   ["in tholde dayes of the kyng arthour", "olde dayes"],
    "FrP":   ["this worthy lymytour"],
    "FrT":   ["whilom ther was dwellynge in my contree"],
    "SumP":  ["this somonour"],
    "SumT":  ["lordynges, ther is in yorkshire"],
    "ClP":   ["sire clerk of oxenford"],
    "ClT":   ["ther is, at the west syde of ytaille"],
    "MerP":  ["weping and waylyng"],
    "MerT":  ["whilom ther was dwellynge in lumbardye"],
    "SqI":   ["sire squier"],
    "SqT":   ["at sarray, in the land of tartarye"],
    "FranP": ["thise olde gentil britouns"],
    "FranT": ["in armorik, that called is britayne"],
    "PhyT":  ["ther was, as telleth titus livius"],
    "PardP": ["lordynges", "i preche", "radix malorum"],
    "PardT": ["in flaundres whilom was a compaignye"],
    "ShT":   ["a marchant whilom", "marchant"],
    "PrP":   ["o lord, oure lord"],
    "PrT":   ["ther was in asye"],
    "MkP":   ["whan ended was my tale"],
    "MkT":   ["i wol biwaille", "lucifer"],
    "NPT":   ["a povre wydwe", "somdeel stape in age"],
    "SNP":   ["the ministre and the norice"],
    "SNT":   ["this mayden bright"],
    "CYP":   ["whan ended was the lyf"],
    "CYT":   ["with this chanoun"],
    "ManP":  ["woot ye nat where"],
    "ManT":  ["whan phebus dwelled"],
    "ParsP": ["by that the maunciple hadde"],
    "ParsT": ["oure sweete lord god"],
    # Mel, Thop, Boece etc. handled separately
}


def _tale_for_code(code: str) -> Optional[TaleDef]:
    for t in CT_TALES:
        if t.code == code:
            return t
    return None


def _ct_anchored_tales_sorted(anchors: LoadedAnchors) -> list[tuple[str, int]]:
    """Return [(tale_code, anchor_page), ...] sorted by page, for tales we
    have anchors for. Used to compute end_page for each tale (= next
    anchor's page - 1)."""
    items = [(c, p) for c, p in anchors.tales.items() if _tale_for_code(c)]
    items.sort(key=lambda kv: kv[1])
    return items


def _all_ct_tale_pages(anchors: LoadedAnchors) -> list[tuple[TaleDef, int, bool]]:
    """Return [(TaleDef, start_page, is_anchored)] for every tale in CT_TALES.

    For tales without an anchor, start_page is interpolated by linear
    interpolation over cumulative line position between the previous and
    next anchored tales in CT reading order. Cross-fragment anchors are
    treated as continuous in cumulative-line space (since the PDF page
    flow is continuous regardless of fragment numbering).
    """
    # Cumulative reading position: for each tale i, cum_line[i] is the
    # total line count of tales 0..i-1 (i.e. its "virtual line offset"
    # in reading order).
    cum_line: list[int] = [0]
    for t in CT_TALES:
        cum_line.append(cum_line[-1] + (t.line_end - t.line_start + 1))
    # Use the *start* of each tale's cumulative position as its anchor.
    cum_at_start = cum_line[:-1]  # length == len(CT_TALES)

    # Pin pages for anchored tales.
    pinned: list[Optional[int]] = [None] * len(CT_TALES)
    for i, t in enumerate(CT_TALES):
        if t.code in anchors.tales:
            pinned[i] = anchors.tales[t.code]

    # Linear interpolation for unanchored tales between two anchored
    # neighbours in CT order. Tales before the first anchor or after the
    # last anchor are clamped to the nearest anchor's page (rare in CT).
    out: list[tuple[TaleDef, int, bool]] = []
    n = len(CT_TALES)
    for i in range(n):
        if pinned[i] is not None:
            out.append((CT_TALES[i], pinned[i], True))
            continue
        # Find previous and next pinned indices.
        j_prev = i - 1
        while j_prev >= 0 and pinned[j_prev] is None:
            j_prev -= 1
        j_next = i + 1
        while j_next < n and pinned[j_next] is None:
            j_next += 1
        if j_prev >= 0 and j_next < n:
            l_prev = cum_at_start[j_prev]
            l_next = cum_at_start[j_next]
            l_self = cum_at_start[i]
            p_prev = pinned[j_prev]
            p_next = pinned[j_next]
            if l_next > l_prev and p_next > p_prev:
                frac = (l_self - l_prev) / (l_next - l_prev)
                # Floor so we err on the earlier page; never collide with
                # the next anchored tale's first page.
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
            continue  # no anchors at all
        out.append((CT_TALES[i], page, False))
    return out


def _interpolate_pdf_page(
    line: int, tale_first_line: int, tale_last_line: int,
    start_page: int, end_page: int,
) -> int:
    if tale_last_line <= tale_first_line or end_page <= start_page:
        return start_page
    frac = (line - tale_first_line) / (tale_last_line - tale_first_line)
    frac = max(0.0, min(1.0, frac))
    return int(round(start_page + frac * (end_page - start_page)))


def _slice_into_chunks(
    body_lines: list[BodyLine],
    tale: TaleDef,
    start_page: int,
    end_page: int,
    target_lines: int,
    max_chars: int,
) -> list[tuple[int, int, int, int, str]]:
    """Slice body_lines into ~target_lines chunks (capped by max_chars).

    Returns a list of tuples:
        (canonical_line_start, canonical_line_end, pdf_page_start,
         pdf_page_end, text)
    """
    if not body_lines:
        return []

    n_visual = len(body_lines)
    n_canonical = tale.line_end - tale.line_start + 1

    out: list[tuple[int, int, int, int, str]] = []
    i = 0
    while i < n_visual:
        # Greedy fill until we hit either the line target or the char cap.
        j = i
        chars = 0
        while j < n_visual and (j - i) < target_lines and chars < max_chars:
            chars += len(body_lines[j].text) + 1
            j += 1
        # j is now exclusive end
        slice_lines = body_lines[i:j]
        if not slice_lines:
            break

        # Canonical line range — interpolate from visual position.
        # Visual line i (0-indexed) corresponds to canonical
        # tale.line_start + round(i / n_visual * n_canonical).
        def vis_to_canon(vi: int) -> int:
            if n_visual <= 1:
                return tale.line_start
            return tale.line_start + int(round(vi * (n_canonical - 1) / (n_visual - 1)))

        canon_start = vis_to_canon(i)
        canon_end = vis_to_canon(j - 1)

        # PDF page range — prefer the actual pages of the slice's first/last
        # body line (more accurate than interpolation when we have it).
        pdf_first = slice_lines[0].pdf_page
        pdf_last = slice_lines[-1].pdf_page

        text = "\n".join(bl.text for bl in slice_lines).strip()
        out.append((canon_start, canon_end, pdf_first, pdf_last, text))
        i = j
    return out


def chunk_ct_tales(
    doc: fitz.Document,
    anchors: LoadedAnchors,
    *,
    target_lines: int = 400,
    max_chars: int = 4500,
    min_chars: int = 200,
) -> list[Chunk]:
    """Produce chunks for every CT tale we have an anchor for.

    Sub-prologues that share a parent tale's page range are handled by
    the chunker too: they get their own metadata but their body is
    extracted from the parent's range.
    """
    body_size = detect_body_font_size(doc)
    all_pages = _all_ct_tale_pages(anchors)
    if not all_pages:
        return []

    # end_page of tale i = start_page of tale i+1 (or BD page - 1 for the
    # very last CT entry). Note: adjacent tales may share a start page
    # (e.g. SqI/SqT both start at p221 because the intro is short),
    # which yields end_page < start_page — guard with max().
    bd_page = anchors.works.get("bd")
    codes = [t.code for (t, _, _) in all_pages]
    start_by_code = {t.code: p for (t, p, _) in all_pages}
    end_pages: dict[str, int] = {}
    for idx, (tale, page, _anch) in enumerate(all_pages):
        if idx + 1 < len(all_pages):
            nxt = all_pages[idx + 1][1]
            end_pages[tale.code] = max(page, nxt - 1)
        else:
            end_pages[tale.code] = (bd_page - 1) if bd_page else page + 20

    out: list[Chunk] = []
    seen_ids: set[str] = set()
    for tale, start_page, anchored_flag in all_pages:
        code = tale.code
        if code in _PROSE_TALES:
            continue  # prose chunker handles these
        end_page = end_pages[code]
        openings = _TALE_OPENINGS.get(code)
        body_lines = collect_body(
            doc,
            start_page=start_page,
            end_page=end_page,
            body_font_size=body_size,
            opening_tokens=openings,
        )
        if not body_lines:
            continue
        slices = _slice_into_chunks(
            body_lines, tale, start_page, end_page,
            target_lines=target_lines, max_chars=max_chars,
        )
        for canon_s, canon_e, pdf_s, pdf_e, text in slices:
            if len(text) < min_chars:
                continue
            md = ChunkMetadata(
                work="ct",
                work_title="The Canterbury Tales",
                abbreviation="CT",
                fragment=tale.fragment,
                tale=code,
                tale_title=tale.title,
                line_start=canon_s,
                line_end=canon_e,
                pdf_page_start=pdf_s,
                pdf_page_end=pdf_e,
                section_type=SectionType.VERSE.value,
                heading=tale.title + ("" if anchored_flag else " (interpolated)"),
                char_count=len(text),
            )
            cid = f"ct.{code.lower()}.{canon_s:04d}-{canon_e:04d}"
            # Disambiguate when interpolation collapses several visual
            # slices to the same canonical line range (happens for very
            # short interpolated tales like Ret).
            if cid in seen_ids:
                suffix = 2
                while f"{cid}.{suffix}" in seen_ids:
                    suffix += 1
                cid = f"{cid}.{suffix}"
            seen_ids.add(cid)
            out.append(Chunk(id=cid, text=text, metadata=md))
    return out


# --- Troilus chunker --------------------------------------------------------


# Canonical line counts per Troilus book (Riverside numbering).
_TROILUS_BOOK_LINES = {
    "I":   1092,
    "II":  1757,
    "III": 1820,
    "IV":  1701,
    "V":   1869,
}

_TROILUS_OPENINGS = {
    "I":   ["the double sorwe of troilus"],
    "II":  ["owt of thise blake wawes", "blake wawes"],
    "III": ["o blisful light"],
    "IV":  ["but al to litel"],
    "V":   ["aprochen gan the fatal destyne"],
}


def chunk_troilus(
    doc: fitz.Document,
    anchors: LoadedAnchors,
    *,
    target_lines: int = 400,
    max_chars: int = 4500,
    min_chars: int = 200,
) -> list[Chunk]:
    body_size = detect_body_font_size(doc)
    book_pages = anchors.troilus_books
    if not book_pages:
        return []
    books_sorted = sorted(book_pages.items(), key=lambda kv: kv[1])
    lgw_page = anchors.works.get("lgw")

    out: list[Chunk] = []
    for idx, (book, start_page) in enumerate(books_sorted):
        if idx + 1 < len(books_sorted):
            end_page = books_sorted[idx + 1][1] - 1
        else:
            end_page = (lgw_page - 1) if lgw_page else start_page + 30
        openings = _TROILUS_OPENINGS.get(book)
        body_lines = collect_body(
            doc,
            start_page=start_page,
            end_page=end_page,
            body_font_size=body_size,
            opening_tokens=openings,
        )
        if not body_lines:
            continue

        # Use a synthetic TaleDef-like for the slicer.
        n_canonical = _TROILUS_BOOK_LINES.get(book, len(body_lines))
        synth = TaleDef(code=f"Tr{book}", title=f"Troilus and Criseyde, Book {book}",
                        fragment="", line_start=1, line_end=n_canonical)
        slices = _slice_into_chunks(
            body_lines, synth, start_page, end_page,
            target_lines=target_lines, max_chars=max_chars,
        )
        for canon_s, canon_e, pdf_s, pdf_e, text in slices:
            if len(text) < min_chars:
                continue
            md = ChunkMetadata(
                work="troilus",
                work_title="Troilus and Criseyde",
                abbreviation="Tr",
                book=book,
                line_start=canon_s,
                line_end=canon_e,
                pdf_page_start=pdf_s,
                pdf_page_end=pdf_e,
                section_type=SectionType.VERSE.value,
                heading=f"Book {book}",
                char_count=len(text),
            )
            cid = f"tr.{book.lower()}.{canon_s:04d}-{canon_e:04d}"
            out.append(Chunk(id=cid, text=text, metadata=md))
    return out


# --- Romaunt of the Rose chunker (Fragments A, B, C) ------------------------


# Canonical line ranges for Romaunt fragments (Riverside numbering).
_ROMAUNT_FRAGMENTS = [
    {"code": "A", "line_start": 1,    "line_end": 1705, "page_offset_start": 0,  "page_offset_end": 19},
    {"code": "B", "line_start": 1706, "line_end": 5810, "page_offset_start": 20, "page_offset_end": 61},
    {"code": "C", "line_start": 5811, "line_end": 7696, "page_offset_start": 62, "page_offset_end": 83},
]

_ROMAUNT_OPENINGS = {
    "A": ["many men sayn", "in dremes is no sothfastnesse"],
    "B": ["this dremer", "no, no", "thanne sone after"],
    "C": ["my maister", "false-semblant"],
}


def chunk_romaunt(
    doc: fitz.Document,
    anchors: LoadedAnchors,
    *,
    target_lines: int = 400,
    max_chars: int = 4500,
    min_chars: int = 200,
) -> list[Chunk]:
    """Chunk The Romaunt of the Rose by its three Fragments (A, B, C).

    Romaunt is anchored as a single work in anchors.json (page 737 in
    Riverside). The three fragments aren't separately heading-anchored,
    so we use page offsets relative to the work's start page derived
    from a one-off probe of the PDF (Fragment B starts ~p757,
    Fragment C ~p799). Within each fragment we slice by the same
    canonical-line interpolation as the verse chunker uses for tales.
    """
    if "romaunt" not in anchors.works:
        return []
    body_size = detect_body_font_size(doc)
    work_start = int(anchors.works["romaunt"])
    # End of Romaunt = pages just before APPENDIX/Explanatory Notes (p821).
    work_end = 820
    out: list[Chunk] = []

    for frag in _ROMAUNT_FRAGMENTS:
        code = frag["code"]
        start_page = work_start + int(frag["page_offset_start"])
        end_page = min(work_end, work_start + int(frag["page_offset_end"]))
        body_lines = collect_body(
            doc,
            start_page=start_page,
            end_page=end_page,
            body_font_size=body_size,
            opening_tokens=_ROMAUNT_OPENINGS.get(code),
        )
        if not body_lines:
            continue
        synth = TaleDef(
            code=f"Rom{code}",
            title=f"The Romaunt of the Rose, Fragment {code}",
            fragment="",
            line_start=int(frag["line_start"]),
            line_end=int(frag["line_end"]),
        )
        slices = _slice_into_chunks(
            body_lines, synth, start_page, end_page,
            target_lines=target_lines, max_chars=max_chars,
        )
        for canon_s, canon_e, pdf_s, pdf_e, text in slices:
            if len(text) < min_chars:
                continue
            md = ChunkMetadata(
                work="romaunt",
                work_title="The Romaunt of the Rose",
                abbreviation="Rom",
                section=f"Fragment {code}",
                line_start=canon_s,
                line_end=canon_e,
                pdf_page_start=pdf_s,
                pdf_page_end=pdf_e,
                section_type=SectionType.VERSE.value,
                heading=f"Romaunt — Fragment {code}",
                char_count=len(text),
            )
            cid = f"romaunt.{code.lower()}.{canon_s:04d}-{canon_e:04d}"
            out.append(Chunk(id=cid, text=text, metadata=md))
    return out


# --- Short verse-work chunker (BD, HF, PF, Anel, LGW) -----------------------


# Canonical total line counts (from Riverside).
_SHORT_WORK_LINES = {
    "bd":   1334,
    "hf":   2158,
    "anel":  357,
    "pf":    699,
    "lgw":  2723,  # F-prologue + legends; rough
}

_SHORT_WORK_OPENINGS = {
    "bd":   ["i have gret wonder"],
    "hf":   ["god turne us every dreem"],
    "anel": ["thou ferse god of armes"],
    "pf":   ["the lyf so short"],
    "lgw":  ["a thousand tymes have i herd"],
}


def chunk_short_works(
    doc: fitz.Document,
    anchors: LoadedAnchors,
    *,
    target_lines: int = 400,
    max_chars: int = 4500,
    min_chars: int = 200,
) -> list[Chunk]:
    body_size = detect_body_font_size(doc)
    # Order works by anchor page to compute end_pages.
    # Anchored short verse works in CT-then-Tr order — but each abuts the
    # next major work. We use the anchored work order from anchors.works.
    candidates = ["bd", "hf", "anel", "pf", "lgw"]
    work_pages = [(w, anchors.works[w]) for w in candidates if w in anchors.works]
    work_pages.sort(key=lambda kv: kv[1])

    # Find next-anchor page for each work — this is the next entry in
    # work_pages, OR the next major work after lgw (e.g. shortpoems).
    all_work_pages = sorted(anchors.works.items(), key=lambda kv: kv[1])
    next_after: dict[str, int] = {}
    for i, (w, p) in enumerate(all_work_pages):
        if i + 1 < len(all_work_pages):
            next_after[w] = all_work_pages[i + 1][1]
        else:
            next_after[w] = p + 30

    out: list[Chunk] = []
    work_def = {w.id: w for w in WORKS}
    for work_id, start_page in work_pages:
        end_page = next_after.get(work_id, start_page + 30) - 1
        openings = _SHORT_WORK_OPENINGS.get(work_id)
        body_lines = collect_body(
            doc,
            start_page=start_page,
            end_page=end_page,
            body_font_size=body_size,
            opening_tokens=openings,
        )
        if not body_lines:
            continue
        wd = work_def.get(work_id)
        if not wd:
            continue
        n_canonical = _SHORT_WORK_LINES.get(work_id, len(body_lines))
        synth = TaleDef(code=work_id, title=wd.title,
                        fragment="", line_start=1, line_end=n_canonical)
        slices = _slice_into_chunks(
            body_lines, synth, start_page, end_page,
            target_lines=target_lines, max_chars=max_chars,
        )
        for canon_s, canon_e, pdf_s, pdf_e, text in slices:
            if len(text) < min_chars:
                continue
            md = ChunkMetadata(
                work=work_id,
                work_title=wd.title,
                abbreviation=wd.abbreviation,
                line_start=canon_s,
                line_end=canon_e,
                pdf_page_start=pdf_s,
                pdf_page_end=pdf_e,
                section_type=SectionType.VERSE.value,
                heading=wd.title,
                char_count=len(text),
            )
            cid = f"{work_id}.{canon_s:04d}-{canon_e:04d}"
            out.append(Chunk(id=cid, text=text, metadata=md))
    return out


# --- Boece-specific chunker (detects Book/Prosa/Metrum from running heads) -


import re as _re

_BOECE_RH_RE = _re.compile(
    r"\[?\s*Book\s+([IVX]+)\s*,\s*(Prosa|Metrum)\s+(\d+)", _re.IGNORECASE
)

# Matches the Latin-incipit section boundaries inside Boece body text,
# e.g. "CARMINA QUI QUONDAM ... — Metrum 1" or "HEC DUM MECUM TACITUS. — Prosa 1".
# These boundaries are authoritative (the running header sometimes shows
# the next section on a page and drifts off by one).
#
# PyMuPDF occasionally breaks italic words like "Metrum" or "Prosa" into
# "M etrum" / "Pr osa" because of how glyph bounding boxes fall, so we
# allow optional whitespace inside the word.
_BOECE_SECTION_RE = _re.compile(
    r"—\s*(M\s*e\s*t\s*r\s*u\s*m|P\s*r\s*o\s*s\s*a)(?:\s+(\d+)\b)?",
    _re.IGNORECASE,
)


def _boece_page_book(page: "fitz.Page", page_num: int) -> str:
    """Return the Book Roman numeral from a Boece page's running header."""
    rows = extract_page_rows(page, page_num)
    for r in rows:
        if r.y >= 80:
            continue
        m = _BOECE_RH_RE.search(r.text())
        if m:
            return m.group(1).upper()
    return ""


def chunk_boece(
    doc: fitz.Document,
    anchors: LoadedAnchors,
    *,
    target_chars: int = 3500,
    max_chars: int = 4500,
    min_chars: int = 200,
) -> list[Chunk]:
    """Chunk Boece with Book/Prosa/Metrum hierarchy populated.

    Walks each page of Boece, reads its running header to identify the
    current Book and Prosa/Metrum, tags every body line with that
    context, then groups consecutive lines sharing the same
    (book, section) into chunks capped by target_chars.
    """
    if "boece" not in anchors.works:
        return []
    body_size = detect_body_font_size(doc)
    work_start = int(anchors.works["boece"])
    next_works = sorted(anchors.works.items(), key=lambda kv: kv[1])
    work_end = work_start + 60
    for w, p in next_works:
        if p > work_start:
            work_end = p - 1
            break

    # Collect body lines (editorial intro already skipped).
    openings = _PROSE_WORK_OPENINGS["boece"]
    raw_body = collect_body(
        doc,
        start_page=work_start,
        end_page=work_end,
        body_font_size=body_size,
        opening_tokens=openings,
    )
    if not raw_body:
        return []

    # Walk body lines and detect "— Prosa N" / "— Metrum N" boundaries
    # in the text itself. These markers are authoritative.
    #
    # Book boundaries are counted by marker sequence: a "— Prosa 1"
    # marker advances the current book (Book II starts with pr1, Book
    # III with pr1, etc.) — we don't use the running header because it
    # races ahead on mixed-book pages (e.g. p459 has Book I's m7/pr7 in
    # the left column and Book II's pr1 in the right, but the running
    # header only shows "Book II").
    books_roman = ["I", "II", "III", "IV", "V"]
    current_book_idx = 0
    current_kind = "m"   # "m" (Metrum/verse) or "pr" (Prosa/prose)
    current_num = 1

    out: list[Chunk] = []
    buf: list[BodyLine] = []
    chars = 0
    idx_by_section: dict[tuple[int, str, int], int] = {}

    def current_book() -> str:
        return books_roman[min(current_book_idx, len(books_roman) - 1)]

    def emit() -> None:
        nonlocal buf, chars
        if not buf:
            return
        text = " ".join(b.text for b in buf).strip()
        if len(text) < min_chars:
            buf = []; chars = 0
            return
        key = (current_book_idx, current_kind, current_num)
        idx = idx_by_section.get(key, 0) + 1
        idx_by_section[key] = idx
        label = f"{current_kind}{current_num}"
        sec_type = (SectionType.VERSE.value if current_kind == "m"
                    else SectionType.PROSE.value)
        book = current_book()
        md = ChunkMetadata(
            work="boece",
            work_title="Boece",
            abbreviation="Bo",
            book=book,
            section=label,
            line_start=0,
            line_end=0,
            pdf_page_start=buf[0].pdf_page,
            pdf_page_end=buf[-1].pdf_page,
            section_type=sec_type,
            heading=f"Boece, Book {book} {label}",
            char_count=len(text),
        )
        cid = f"boece.{book.lower()}.{label}.{idx:02d}"
        out.append(Chunk(id=cid, text=text, metadata=md))
        buf = []; chars = 0

    for bl in raw_body:
        # Did this body line mark a new Prosa/Metrum section?
        m = _BOECE_SECTION_RE.search(bl.text)
        if m:
            kind_word = m.group(1).lower().replace(" ", "")  # "m etrum" → "metrum"
            kind = "pr" if kind_word == "prosa" else "m"
            num_str = m.group(2)
            if num_str is None:
                # The number got stripped (usually PyMuPDF line-marker
                # column filter in extract.py). We can't trust the
                # section label, but we also don't want the presence of
                # this marker to reset anything — skip it.
                continue
            num = int(num_str)
            # "Prosa 1" marks the start of a new book (except the very
            # first time, which is still inside Book I alongside m1).
            is_book_start = (
                kind == "pr" and num == 1 and
                (current_kind, current_num) != ("m", 1) and
                not (current_kind == "pr" and current_num == 1 and
                     current_book_idx == 0 and not out and not buf)
            )
            if is_book_start:
                emit()
                current_book_idx += 1
                current_kind = kind
                current_num = num
            elif (kind, num) != (current_kind, current_num):
                emit()
                current_kind = kind
                current_num = num

        if buf and chars + len(bl.text) + 1 > max_chars:
            emit()
        buf.append(bl)
        chars += len(bl.text) + 1
        if chars >= target_chars:
            emit()
    emit()
    return out


# --- Prose chunker (Boece, Astrolabe, Melibee, Parson's Tale) ---------------


_PROSE_WORK_OPENINGS = {
    "Mel":     ["lystneth, lordes", "a yong man called melibee", "yong man"],
    "ParsT":   ["oure sweete lord god", "manye been the weyes"],
    # Boece: real Chaucer opening is "Allas! I wepyng, am constreyned..."
    # The Riverside has a multi-page editorial intro before this. We use
    # the Latin epigraph "Carmina qui quondam" or the Middle-English
    # opening "Allas, I wepyng" as the cut-line.
    "boece":   ["allas! i wepyng", "allas i wepyng", "carmina qui quondam"],
    # Astrolabe: opens with "Lyte Lowys my sone, I aperceyve wel..."
    "astrolabe": ["lyte lowys my sone", "litel lowys", "lowys my sone"],
}


def _slice_prose_into_chunks(
    body_lines: list[BodyLine],
    target_chars: int,
    max_chars: int,
) -> list[tuple[int, int, str]]:
    """Greedy character-based slicing for prose. Returns
    [(pdf_page_start, pdf_page_end, text), ...]."""
    out: list[tuple[int, int, str]] = []
    if not body_lines:
        return out
    buf: list[BodyLine] = []
    chars = 0
    for bl in body_lines:
        line_len = len(bl.text) + 1
        if buf and (chars + line_len) > max_chars:
            text = " ".join(b.text for b in buf).strip()
            out.append((buf[0].pdf_page, buf[-1].pdf_page, text))
            buf = []
            chars = 0
        buf.append(bl)
        chars += line_len
        if chars >= target_chars:
            text = " ".join(b.text for b in buf).strip()
            out.append((buf[0].pdf_page, buf[-1].pdf_page, text))
            buf = []
            chars = 0
    if buf:
        text = " ".join(b.text for b in buf).strip()
        out.append((buf[0].pdf_page, buf[-1].pdf_page, text))
    return out


def _emit_prose_chunks(
    body_lines: list[BodyLine],
    *,
    work_id: str,
    work_title: str,
    abbreviation: str,
    cid_prefix: str,
    heading: str,
    target_chars: int,
    max_chars: int,
    min_chars: int,
    fragment: str = "",
    tale_code: str = "",
    tale_title: str = "",
    book: str = "",
) -> list[Chunk]:
    out: list[Chunk] = []
    slices = _slice_prose_into_chunks(body_lines, target_chars, max_chars)
    for idx, (pdf_s, pdf_e, text) in enumerate(slices, start=1):
        if len(text) < min_chars:
            continue
        md = ChunkMetadata(
            work=work_id,
            work_title=work_title,
            abbreviation=abbreviation,
            fragment=fragment,
            tale=tale_code,
            tale_title=tale_title,
            book=book,
            section=f"part {idx}",
            line_start=0,
            line_end=0,
            pdf_page_start=pdf_s,
            pdf_page_end=pdf_e,
            section_type=SectionType.PROSE.value,
            heading=heading,
            char_count=len(text),
        )
        cid = f"{cid_prefix}.{idx:03d}"
        out.append(Chunk(id=cid, text=text, metadata=md))
    return out


def chunk_prose_works(
    doc: fitz.Document,
    anchors: LoadedAnchors,
    *,
    target_chars: int = 3500,
    max_chars: int = 4500,
    min_chars: int = 200,
) -> list[Chunk]:
    body_size = detect_body_font_size(doc)
    out: list[Chunk] = []

    # --- Mel and ParsT (CT prose tales) — use CT tale anchors and the
    # interpolated page-range table so we know the next tale's start.
    all_pages = _all_ct_tale_pages(anchors)
    next_start_after: dict[str, int] = {}
    for idx, (tale, page, _anch) in enumerate(all_pages):
        if idx + 1 < len(all_pages):
            next_start_after[tale.code] = all_pages[idx + 1][1]
    bd_page = anchors.works.get("bd")

    for prose_code in ("Mel", "ParsT"):
        tale = _tale_for_code(prose_code)
        if not tale:
            continue
        # Find this tale's start page (anchored or interpolated).
        match = next((p for (t, p, _) in all_pages if t.code == prose_code), None)
        if match is None:
            continue
        start_page = match
        end_page = next_start_after.get(prose_code, (bd_page - 1) if bd_page else start_page + 20) - 1
        end_page = max(end_page, start_page)
        body_lines = collect_body(
            doc,
            start_page=start_page, end_page=end_page,
            body_font_size=body_size,
            opening_tokens=_PROSE_WORK_OPENINGS.get(prose_code),
        )
        if not body_lines:
            continue
        out.extend(_emit_prose_chunks(
            body_lines,
            work_id="ct",
            work_title="The Canterbury Tales",
            abbreviation="CT",
            cid_prefix=f"ct.{prose_code.lower()}",
            heading=tale.title,
            target_chars=target_chars, max_chars=max_chars, min_chars=min_chars,
            fragment=tale.fragment, tale_code=prose_code, tale_title=tale.title,
        ))

    # --- Boece and Astrolabe (full prose works).
    work_def = {w.id: w for w in WORKS}
    all_work_pages = sorted(anchors.works.items(), key=lambda kv: kv[1])
    next_after: dict[str, int] = {}
    for i, (w, p) in enumerate(all_work_pages):
        if i + 1 < len(all_work_pages):
            next_after[w] = all_work_pages[i + 1][1]
        else:
            next_after[w] = p + 60

    for work_id in ("astrolabe",):  # Boece handled by chunk_boece
        if work_id not in anchors.works:
            continue
        wd = work_def.get(work_id)
        if not wd:
            continue
        start_page = anchors.works[work_id]
        end_page = next_after.get(work_id, start_page + 60) - 1
        body_lines = collect_body(
            doc,
            start_page=start_page, end_page=end_page,
            body_font_size=body_size,
            opening_tokens=_PROSE_WORK_OPENINGS.get(work_id),
        )
        if not body_lines:
            continue
        out.extend(_emit_prose_chunks(
            body_lines,
            work_id=work_id,
            work_title=wd.title,
            abbreviation=wd.abbreviation,
            cid_prefix=work_id,
            heading=wd.title,
            target_chars=target_chars, max_chars=max_chars, min_chars=min_chars,
        ))
    return out


# --- Gloss collector --------------------------------------------------------


def _collect_glosses_for_range(
    doc: fitz.Document,
    start_page: int,
    end_page: int,
    body_size: float,
) -> dict[int, list[str]]:
    """Walk pages collecting GLOSS rows. Returns {pdf_page: [text, ...]}."""
    out: dict[int, list[str]] = {}
    for page_idx in range(start_page, end_page + 1):
        if page_idx < 1 or page_idx > doc.page_count:
            continue
        page = doc[page_idx - 1]
        page_height = page.rect.height
        page_width = page.rect.width
        rows = extract_page_rows(page, page_idx)
        # Per-page body detection: helps the gloss threshold (which is
        # body - 1.5) match the right cut-off when the page's verse uses
        # a different size from the corpus default.
        page_spans = [s for r in rows for s in r.spans]
        cols = sorted({(r.col_x0, r.col_x1) for r in rows if r.col_x1 > r.col_x0})
        page_cols = cols if cols else [(0.0, page_width)]
        per_page = detect_page_body_size(page_spans, page_height, page_cols)
        bs = per_page or body_size
        for r in rows:
            cr = classify_row(
                r, body_font_size=bs,
                page_height=page_height, page_width=page_width,
            )
            if cr.kind == RowKind.GLOSS and cr.text:
                out.setdefault(page_idx, []).append(cr.text.strip())
    return out


def chunk_glosses(
    doc: fitz.Document,
    anchors: LoadedAnchors,
    *,
    target_chars: int = 1500,
    max_chars: int = 4500,
    min_chars: int = 100,
) -> list[Chunk]:
    """Emit one chunk per (tale, page-range) of grouped glosses.

    For each anchored or interpolated CT tale, we walk its PDF page
    range, collect GLOSS rows, and group consecutive pages' glosses
    into chunks of ~target_chars. Each chunk is tagged with the tale
    and the body-line range that the page span covers (interpolated
    from the tale's canonical line range).
    """
    body_size = detect_body_font_size(doc)
    out: list[Chunk] = []

    all_pages = _all_ct_tale_pages(anchors)
    bd_page = anchors.works.get("bd")
    end_pages_map: dict[str, int] = {}
    for idx, (tale, page, _anch) in enumerate(all_pages):
        if idx + 1 < len(all_pages):
            end_pages_map[tale.code] = max(page, all_pages[idx + 1][1] - 1)
        else:
            end_pages_map[tale.code] = (bd_page - 1) if bd_page else page + 20

    # CT tales (verse + prose).
    for tale, start_page, _anch in all_pages:
        end_page = end_pages_map[tale.code]
        glosses_by_page = _collect_glosses_for_range(doc, start_page, end_page, body_size)
        if not glosses_by_page:
            continue
        pages_sorted = sorted(glosses_by_page.keys())
        n_canonical = tale.line_end - tale.line_start + 1
        n_pages = end_page - start_page + 1

        buf_pages: list[int] = []
        buf_text: list[str] = []
        chars = 0
        chunk_idx = 1

        def emit() -> None:
            nonlocal chunk_idx, buf_pages, buf_text, chars
            if not buf_text:
                return
            text = " | ".join(buf_text).strip()
            if len(text) < min_chars:
                buf_pages = []; buf_text = []; chars = 0
                return
            # Interpolate canonical line range from page positions.
            p_first = buf_pages[0]
            p_last = buf_pages[-1]
            if n_pages > 0:
                f_start = (p_first - start_page) / max(1, n_pages - 1)
                f_end   = (p_last  - start_page) / max(1, n_pages - 1)
            else:
                f_start = 0.0; f_end = 1.0
            ls = tale.line_start + int(round(f_start * (n_canonical - 1)))
            le = tale.line_start + int(round(f_end   * (n_canonical - 1)))
            md = ChunkMetadata(
                work="ct",
                work_title="The Canterbury Tales",
                abbreviation="CT",
                fragment=tale.fragment,
                tale=tale.code,
                tale_title=tale.title,
                line_start=ls,
                line_end=le,
                pdf_page_start=p_first,
                pdf_page_end=p_last,
                section_type=SectionType.GLOSS.value,
                heading=f"{tale.title} — glosses",
                char_count=len(text),
            )
            cid = f"ct.{tale.code.lower()}.gloss.{chunk_idx:03d}"
            out.append(Chunk(id=cid, text=text, metadata=md))
            chunk_idx += 1
            buf_pages = []; buf_text = []; chars = 0

        for p in pages_sorted:
            page_glosses = glosses_by_page[p]
            joined = " ".join(page_glosses)
            if chars + len(joined) > max_chars and buf_text:
                emit()
            buf_pages.append(p)
            buf_text.append(joined)
            chars += len(joined) + 1
            if chars >= target_chars:
                emit()
        emit()
    return out


# --- Explanatory notes (back of book) --------------------------------------


def chunk_explanatory_notes(
    doc: fitz.Document,
    *,
    start_page: int = 847,
    end_page: int = 1140,
    target_chars: int = 3500,
    max_chars: int = 4500,
    min_chars: int = 200,
) -> list[Chunk]:
    """Walk the explanatory-notes section at the back of the book and
    emit prose-style chunks. Tagged with section_type=explanatory_note.

    We treat the notes as one long flow grouped by detected sub-headings
    (work / tale titles in larger font). Each chunk gets a `heading`
    metadata field carrying the most recent heading we saw.
    """
    if start_page > doc.page_count:
        return []
    end_page = min(end_page, doc.page_count)

    out: list[Chunk] = []
    cur_heading = "Explanatory Notes"
    buf: list[str] = []
    chars = 0
    pdf_first: Optional[int] = None
    pdf_last: Optional[int] = None
    chunk_idx = 1

    def emit() -> None:
        nonlocal buf, chars, pdf_first, pdf_last, chunk_idx
        if not buf:
            return
        text = " ".join(buf).strip()
        if len(text) >= min_chars:
            md = ChunkMetadata(
                section=cur_heading,
                pdf_page_start=pdf_first or start_page,
                pdf_page_end=pdf_last or pdf_first or start_page,
                section_type=SectionType.EXPLANATORY_NOTE.value,
                heading=cur_heading,
                char_count=len(text),
                source_file="The Riverside Chaucer.pdf",
            )
            cid = f"notes.{chunk_idx:04d}"
            out.append(Chunk(id=cid, text=text, metadata=md))
            chunk_idx += 1
        buf = []; chars = 0; pdf_first = None; pdf_last = None

    for page_idx in range(start_page, end_page + 1):
        page = doc[page_idx - 1]
        page_height = page.rect.height
        page_width = page.rect.width
        rows = extract_page_rows(page, page_idx)
        page_spans = [s for r in rows for s in r.spans]
        cols = sorted({(r.col_x0, r.col_x1) for r in rows if r.col_x1 > r.col_x0})
        page_cols = cols if cols else [(0.0, page_width)]
        per_page = detect_page_body_size(page_spans, page_height, page_cols)
        bs = per_page or 9.5  # notes use ~9.4pt body
        for r in rows:
            cr = classify_row(
                r, body_font_size=bs,
                page_height=page_height, page_width=page_width,
            )
            if cr.kind == RowKind.HEADING_MAJOR and len(cr.text) < 80:
                # Treat large heading as a section boundary; flush.
                emit()
                cur_heading = cr.text.strip()
                continue
            if cr.kind not in (RowKind.BODY, RowKind.GLOSS):
                continue
            t = cr.text.strip()
            if not t:
                continue
            if pdf_first is None:
                pdf_first = page_idx
            pdf_last = page_idx
            buf.append(t)
            chars += len(t) + 1
            if chars >= target_chars:
                emit()
    emit()
    return out


# --- Top-level helper -------------------------------------------------------


def chunk_all(
    doc: fitz.Document,
    anchors: LoadedAnchors,
    *,
    target_lines: int = 400,
    max_chars: int = 4500,
    min_chars: int = 200,
) -> list[Chunk]:
    out: list[Chunk] = []
    out.extend(chunk_ct_tales(doc, anchors,
        target_lines=target_lines, max_chars=max_chars, min_chars=min_chars))
    out.extend(chunk_troilus(doc, anchors,
        target_lines=target_lines, max_chars=max_chars, min_chars=min_chars))
    out.extend(chunk_short_works(doc, anchors,
        target_lines=target_lines, max_chars=max_chars, min_chars=min_chars))
    out.extend(chunk_romaunt(doc, anchors,
        target_lines=target_lines, max_chars=max_chars, min_chars=min_chars))
    out.extend(chunk_prose_works(doc, anchors,
        target_chars=3500, max_chars=max_chars, min_chars=min_chars))
    out.extend(chunk_boece(doc, anchors,
        target_chars=3500, max_chars=max_chars, min_chars=min_chars))
    out.extend(chunk_glosses(doc, anchors, max_chars=max_chars, min_chars=min_chars))
    out.extend(chunk_explanatory_notes(doc, max_chars=max_chars, min_chars=min_chars))
    return out
