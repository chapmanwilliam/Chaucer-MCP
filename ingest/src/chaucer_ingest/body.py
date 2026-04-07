"""Body-text collector for the Riverside Chaucer.

Given a (start_page, end_page) PDF page range — typically a tale or a
Troilus book — produce a clean list of verse lines in reading order with
glosses, running heads, page numbers, and editorial intros stripped out.

We rely on extract.extract_rows + classify_row, then apply a few extra
heuristics on the BODY rows:

1. Wrap-joining: a body row that begins with a lowercase letter or
   conjunctive word, and follows a previous row that doesn't end in
   sentence punctuation, is treated as a continuation of that line.
2. Editorial intros: on the first PDF page of a tale, body rows that
   appear *above* the first row containing one of the tale's known
   opening tokens are dropped (these are the small-print "This text was
   revised by..." paragraphs).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Iterator, Optional

import fitz

from .extract import (
    ClassifiedRow,
    RowKind,
    Span,
    classify_row,
    detect_body_font_size,
    detect_columns,
    detect_page_body_size,
    extract_page_rows,
)


# Words that, when they appear at the start of a row, are very likely a
# wrap-continuation of the prior verse line rather than a new line.
_CONT_WORDS = {
    "and", "or", "of", "to", "in", "with", "that", "the", "but",
    "for", "as", "by", "on", "at", "from", "nor",
}

_SENTENCE_END_RE = re.compile(r"[.!?\"';:,)\]]$")

# Soft hyphens / regular hyphens at end of a row indicate a word broken
# across the visual wrap.
_HYPHEN_END_RE = re.compile(r"[\-\u00ac\u00ad]$")  # -, ¬, soft-hyphen

# Patterns for editorial / structural rows that the heading classifier
# misses because their font is only marginally larger than body text:
# Latin epigraphs, "Here bygynneth..." / "Heere endeth...", explicit
# tags, Italian/French quotations etc. These bleed into the body stream
# from the right column of the first page of a tale.
_NON_VERSE_PATTERNS = [
    re.compile(r"^Here bygynneth", re.I),
    re.compile(r"^Heere bigynneth", re.I),
    re.compile(r"^Heere bygynneth", re.I),
    re.compile(r"^Here endeth", re.I),
    re.compile(r"^Heere endeth", re.I),
    re.compile(r"^Explicit\b", re.I),
    re.compile(r"^Incipit\b", re.I),
    # "the Knyghtes Tale." / "the Wyves Tale of Bathe." / etc.
    re.compile(r"^the\s+\w+s?\s+(tale|prologue)(\s+of\s+\w+)?\.?$", re.I),
    re.compile(r"^the\s+tales?\s+of\s+caunterbury\.?$", re.I),
    # Latin epigraphs/quotes — short rows of all-Latin words ending in
    # "&c." or with Latin-only content. We approximate with: row contains
    # no English-style "the/and/of/that/with" and ends with "&c." OR is
    # short and contains a known Latin keyword.
    re.compile(r"&c\.\s*$"),
    re.compile(r"^[A-Z][a-zA-Z]*(que|um|orum|arum|ibus|atis)\b"),  # Latin endings
]


@dataclass
class BodyLine:
    """One logical verse line of body text."""
    text: str
    pdf_page: int
    line_number: Optional[int] = None  # printed marker, if any


def _is_continuation(prev_text: str, next_text: str) -> bool:
    """Heuristic: does next_text look like a wrap of prev_text?"""
    if not prev_text or not next_text:
        return False
    # Hyphen at end of prev row → almost always a wrap.
    if _HYPHEN_END_RE.search(prev_text):
        return True
    first = next_text.split(" ", 1)[0]
    # Lowercase first char and prev didn't end with strong terminal punct.
    if first[:1].islower() and not _SENTENCE_END_RE.search(prev_text):
        return True
    return False


def _looks_like_non_verse(text: str) -> bool:
    return any(p.search(text) for p in _NON_VERSE_PATTERNS)


# Footnote/superscript marker glyphs that PyMuPDF emits as their own tiny
# spans. When they happen to fall inside a body row they get glued onto
# adjacent words ("looref*", "wyde-where*senten").
_MARKER_GLYPH_RE = re.compile(r"[\*\^#†‡§¶]+")

# Floating line-number markers that escape the column-edge filter and
# appear mid-row as a 3-5-digit standalone token.
_FLOATING_LINENO_RE = re.compile(r"(?<=\s)\d{3,5}(?=\s|$)|^\d{3,5}\s")


def _clean_row_text(text: str) -> str:
    """Strip stray marker glyphs and floating line-number digits from a
    classified body row's text. Conservative — only operates on
    standalone tokens or letter-attached marker glyphs."""
    # Drop marker glyphs ("*", "^", "#", etc.) wherever they appear.
    # Replacing with empty rather than space because they're typically
    # glued to a letter (e.g. "looref*").
    cleaned = _MARKER_GLYPH_RE.sub("", text)
    # Drop floating 3-5 digit tokens (line markers).
    cleaned = _FLOATING_LINENO_RE.sub(" ", cleaned)
    # Collapse repeated whitespace.
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _drop_editorial_intro(
    rows: list[ClassifiedRow], opening_tokens: list[str] | None
) -> list[ClassifiedRow]:
    """Drop body rows on the first page that precede the verse opening.

    `opening_tokens` is a list of words/phrases known to appear in the
    first verse line of the tale. The first row containing any of them
    marks the true start; everything earlier is treated as editorial
    front-matter.
    """
    if not opening_tokens or not rows:
        return rows
    # Scan up to ~10 pages of rows looking for the opening (Boece and
    # Astrolabe both have multi-page editorial intros).
    first_page = rows[0].row.page_num
    cut = 0
    found = False
    needles = [t.lower() for t in opening_tokens]
    for i, cr in enumerate(rows):
        if cr.row.page_num - first_page > 10:
            break
        text_l = cr.text.lower()
        if any(n in text_l for n in needles):
            cut = i
            found = True
            break
    return rows[cut:] if found else rows


def collect_body(
    doc: fitz.Document,
    *,
    start_page: int,
    end_page: int,
    body_font_size: Optional[float] = None,
    opening_tokens: Optional[list[str]] = None,
    join_wraps: bool = True,
) -> list[BodyLine]:
    """Collect verse body lines from `start_page..end_page` (1-indexed inclusive).

    Optionally join visually wrapped rows and strip editorial intros on
    page 1 of the range.
    """
    if body_font_size is None:
        body_font_size = detect_body_font_size(doc)

    classified: list[ClassifiedRow] = []
    for page_idx in range(start_page, end_page + 1):
        if page_idx < 1 or page_idx > doc.page_count:
            continue
        page = doc[page_idx - 1]
        page_height = page.rect.height
        page_width = page.rect.width
        rows = extract_page_rows(page, page_idx)
        # Use per-page body font size when detectable; fall back to corpus default.
        page_spans: list[Span] = []
        for r in rows:
            page_spans.extend(r.spans)
        cols = [(r.col_x0, r.col_x1) for r in rows if r.column == 0 and r.col_x1 > r.col_x0]
        if cols:
            page_cols = [cols[0]] + sorted({(r.col_x0, r.col_x1) for r in rows if r.column == 1})
        else:
            page_cols = [(0.0, page_width)]
        per_page = detect_page_body_size(page_spans, page_height, page_cols)
        body_size = per_page or body_font_size
        for r in rows:
            cr = classify_row(
                r,
                body_font_size=body_size,
                page_height=page_height,
                page_width=page_width,
            )
            if cr.kind == RowKind.BODY and cr.text:
                classified.append(cr)

    classified = _drop_editorial_intro(classified, opening_tokens)

    out: list[BodyLine] = []
    for cr in classified:
        text = _clean_row_text(cr.text)
        if not text:
            continue
        if _looks_like_non_verse(text):
            continue
        if (
            join_wraps
            and out
            and _is_continuation(out[-1].text, text)
        ):
            prev = out[-1].text
            if _HYPHEN_END_RE.search(prev):
                # Drop the trailing hyphen and join without a space.
                joined = prev[:-1].rstrip() + text
            else:
                joined = prev + " " + text
            out[-1].text = joined.strip()
            if cr.line_number is not None and out[-1].line_number is None:
                out[-1].line_number = cr.line_number
            continue
        out.append(BodyLine(text=text, pdf_page=cr.row.page_num, line_number=cr.line_number))
    return out
