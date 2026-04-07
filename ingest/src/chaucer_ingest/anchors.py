"""Find per-work / per-tale anchor pages in the Riverside Chaucer PDF.

Given a list of ClassifiedRows with HEADING_MAJOR classification, this
module matches them against the known list of works and Canterbury tales
and returns the first PDF page where each anchor appears, restricted to
sensible page windows so we don't pick up TOC entries or running headers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .extract import ClassifiedRow, RowKind, classify_row, extract_rows, detect_body_font_size
from .models import CT_TALES, TaleDef, WORKS, WorkDef


# Minimum font size we'll trust as a real section-start heading.
# Calibrated against the column-aware extractor: post-refactor, the
# Riverside's section titles report ~14-17pt (the prior 20+ figures
# were inflated by phantom whitespace spans that we now filter out).
# Running headers and contents pages remain below ~12pt.
MIN_WORK_HEADING_SIZE = 14.0
MIN_TALE_HEADING_SIZE = 14.0

# First PDF page that contains real body text (after front matter).
# General Prologue opens at PDF page 75 in this edition.
MIN_BODY_PAGE = 70


def _normalize(s: str) -> str:
    """Normalize quotes and whitespace for matching."""
    s = s.replace("\u2019", "'").replace("\u2018", "'")
    s = s.replace("\u201C", '"').replace("\u201D", '"')
    s = re.sub(r"\s+", " ", s).strip().upper()
    return s


# --- Canonical heading patterns --------------------------------------------

# For each CT tale, a list of regex patterns (normalized) that match its
# main heading in the Riverside. The first match after MIN_BODY_PAGE wins.
# Patterns must be specific enough to exclude running headers and TOC lines.

_TALE_PATTERNS: dict[str, list[str]] = {
    "GP":   [r"^GENERAL PROLOGUE$"],
    "KnT":  [r"^THE KNIGHT'S TALE$", r"^KNIGHT'S TALE$"],
    "MilP": [r"^THE MILLER'S PROLOGUE$", r"^THE PROLOGUE OF THE MILLER'S TALE$"],
    "MilT": [r"^THE MILLER'S TALE$"],
    "RvP":  [r"^THE REEVE'S PROLOGUE$"],
    "RvT":  [r"^THE REEVE'S TALE$"],
    "CkP":  [r"^THE COOK'S PROLOGUE$"],
    "CkT":  [r"^THE COOK'S TALE$"],
    "MLI":  [r"^INTRODUCTION TO THE MAN OF LAW'S TALE$"],
    "MLP":  [r"^THE MAN OF LAW'S PROLOGUE$"],
    "MLT":  [r"^THE MAN OF LAW'S TALE$"],
    "MLE":  [r"^THE MAN OF LAW'S EPILOGUE$", r"^EPILOGUE OF THE MAN OF LAW'S TALE$"],
    "WBP":  [r"^THE WIFE OF BATH'S PROLOGUE$"],
    "WBT":  [r"^THE WIFE OF BATH'S TALE$"],
    "FrP":  [r"^THE FRIAR'S PROLOGUE$"],
    "FrT":  [r"^THE FRIAR'S TALE$"],
    "SumP": [r"^THE SUMMONER'S PROLOGUE$"],
    "SumT": [r"^THE SUMMONER'S TALE$"],
    "ClP":  [r"^THE CLERK'S PROLOGUE$"],
    "ClT":  [r"^THE CLERK'S TALE$"],
    "MerP": [r"^THE MERCHANT'S PROLOGUE$"],
    "MerT": [r"^THE MERCHANT'S TALE$"],
    "SqI":  [r"^INTRODUCTION TO THE SQUIRE'S TALE$"],
    "SqT":  [r"^THE SQUIRE'S TALE$"],
    "FranP":[r"^THE FRANKLIN'S PROLOGUE$"],
    "FranT":[r"^THE FRANKLIN'S TALE$"],
    "PhyT": [r"^THE PHYSICIAN'S TALE$"],
    "PardI":[r"^INTRODUCTION TO THE PARDONER'S TALE$"],
    "PardP":[r"^THE PARDONER'S PROLOGUE$"],
    "PardT":[r"^THE PARDONER'S TALE$"],
    "ShT":  [r"^THE SHIPMAN'S TALE$"],
    "PrP":  [r"^THE PRIORESS'S PROLOGUE$"],
    "PrT":  [r"^THE PRIORESS'S TALE$"],
    "ThopP":[r"^PROLOGUE TO SIR THOPAS$"],
    "Thop": [r"^THE TALE OF SIR THOPAS$", r"^SIR THOPAS$"],
    "MelP": [r"^THE PROLOGUE OF MELIBEE$", r"^PROLOGUE TO MELIBEE$"],
    "Mel":  [r"^THE TALE OF MELIBEE$", r"^MELIBEE$"],
    "MkP":  [r"^THE PROLOGUE OF THE MONK'S TALE$", r"^THE MONK'S PROLOGUE$"],
    "MkT":  [r"^THE MONK'S TALE$"],
    "NPP":  [r"^THE NUN'S PRIEST'S PROLOGUE$", r"^THE PROLOGUE OF THE NUN'S PRIEST'S TALE$"],
    "NPT":  [r"^THE NUN'S PRIEST'S TALE$"],
    "NPE":  [r"^THE NUN'S PRIEST'S EPILOGUE$"],
    "SNP":  [r"^THE SECOND NUN'S PROLOGUE$"],
    "SNT":  [r"^THE SECOND NUN'S TALE$"],
    "CYP":  [r"^THE CANON'S YEOMAN'S PROLOGUE$"],
    "CYT":  [r"^THE CANON'S YEOMAN'S TALE$"],
    "ManP": [r"^THE MANCIPLE'S PROLOGUE$"],
    "ManT": [r"^THE MANCIPLE'S TALE$"],
    "ParsP":[r"^THE PARSON'S PROLOGUE$"],
    "ParsT":[r"^THE PARSON'S TALE$"],
    "Ret":  [r"^CHAUCER'S RETRACTION$", r"^RETRACTION$"],
}

# For each major work, a list of regex patterns and a preferred page window.
# (min_page, max_page) lets us scope "BOOK I" matches to the right work.
_WORK_PATTERNS: dict[str, tuple[list[str], int, int]] = {
    "ct":        ([r"^THE CANTERBURY TALES$"],             70, 400),
    "bd":        ([r"^THE BOOK OF THE DUCHESS$", r"^BOOK OF THE DUCHESS$",
                   r"^DUCHESS$"],                           340, 430),
    "hf":        ([r"^THE HOUSE OF FAME$", r"^HOUSE OF FAME$"],
                                                            380, 460),
    "anel":      ([r"^ANELIDA AND ARCITE$",
                   r"^ANELIDA AND$"],                       420, 460),
    "pf":        ([r"^THE PARLIAMENT OF FOWLS$",
                   r"^PARLIAMENT OF FOWLS?$",
                   r"^FOWLS?$"],                            430, 460),
    "boece":     ([r"^BOECE$"],                             440, 520),
    "troilus":   ([r"^TROILUS AND CRISEYDE$",
                   r"^TROILUS AND$"],                       510, 560),
    "lgw":       ([r"^THE LEGEND OF GOOD WOMEN$",
                   r"^LEGEND OF GOOD WOMEN$",
                   r"^GOOD WOMEN$",
                   r"^LEGEND OF GOOD$"],                    630, 700),
    "shortpoems":([r"^THE SHORT POEMS$",
                   r"^SHORT POEMS$"],                       670, 720),
    "astrolabe": ([r"^A TREATISE ON THE ASTROLABE$",
                   r"^THE ASTROLABE$",
                   r"^ASTROLABE$"],                         700, 830),
    "romaunt":   ([r"^THE ROMAUNT OF THE ROSE$",
                   r"^ROMAUNT OF THE ROSE$",
                   r"^ROMAUNT OF THE$",
                   r"^ROMAUNT$"],                           730, 1200),
}


@dataclass
class Anchors:
    """Detected anchor pages for every major structural unit."""
    works: dict[str, int] = field(default_factory=dict)
    tales: dict[str, int] = field(default_factory=dict)
    troilus_books: dict[str, int] = field(default_factory=dict)


def _match_any(text_norm: str, patterns: list[str]) -> bool:
    return any(re.match(p, text_norm) for p in patterns)


def find_anchors(headings: list[tuple[int, str, float]]) -> Anchors:
    """Given a list of (pdf_page, heading_text, font_size) tuples (already
    filtered to HEADING_MAJOR), find the canonical anchor pages.
    """
    anchors = Anchors()

    # --- Work-level anchors
    for work_id, (patterns, min_p, max_p) in _WORK_PATTERNS.items():
        for page, text, size in headings:
            if page < min_p or page > max_p:
                continue
            if size < MIN_WORK_HEADING_SIZE:
                continue
            if _match_any(_normalize(text), patterns):
                anchors.works[work_id] = page
                break

    # --- CT tale-level anchors (only within the CT page range)
    ct_min = anchors.works.get("ct", 70)
    ct_max = anchors.works.get("bd", 400)  # Book of Duchess comes after CT
    for tale_code, patterns in _TALE_PATTERNS.items():
        for page, text, size in headings:
            if page < ct_min or page > ct_max:
                continue
            if size < MIN_TALE_HEADING_SIZE:
                continue
            if _match_any(_normalize(text), patterns):
                anchors.tales[tale_code] = page
                break

    # --- Troilus book-level anchors (only within Troilus page range)
    tr_min = anchors.works.get("troilus", 510)
    tr_max = anchors.works.get("lgw", 630)
    for book in ("I", "II", "III", "IV", "V"):
        pat = re.compile(rf"^BOOK {book}$")
        for page, text, size in headings:
            if page < tr_min or page > tr_max:
                continue
            if size < MIN_TALE_HEADING_SIZE - 2:  # Book headings are slightly smaller
                continue
            if pat.match(_normalize(text)):
                anchors.troilus_books[book] = page
                break

    return anchors


def scan_headings_cached(pdf_path: str, cache_path: str) -> list[tuple[int, str, float]]:
    """Scan the PDF once for HEADING_MAJOR rows; cache to a JSONL file on disk.
    Subsequent runs read the cache and skip the expensive walk."""
    import json
    import os
    if os.path.exists(cache_path):
        out: list[tuple[int, str, float]] = []
        with open(cache_path, "r", encoding="utf-8") as f:
            for line in f:
                obj = json.loads(line)
                out.append((int(obj["page"]), obj["text"], float(obj["size"])))
        return out

    import fitz
    doc = fitz.open(pdf_path)
    body = detect_body_font_size(doc)
    headings: list[tuple[int, str, float]] = []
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
        if cr.kind == RowKind.HEADING_MAJOR:
            headings.append((row.page_num, cr.text, row.max_size))
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    with open(cache_path, "w", encoding="utf-8") as f:
        for p, t, s in headings:
            f.write(json.dumps({"page": p, "text": t, "size": s}) + "\n")
    return headings


def scan_and_anchor(pdf_path: str, cache_path: str | None = None) -> tuple[Anchors, list[tuple[int, str, float]]]:
    """Open the PDF, classify all rows, collect heading candidates, and
    produce anchors + the raw heading list (for debugging)."""
    if cache_path:
        headings = scan_headings_cached(pdf_path, cache_path)
    else:
        import fitz
        doc = fitz.open(pdf_path)
        body = detect_body_font_size(doc)
        headings = []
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
            if cr.kind == RowKind.HEADING_MAJOR:
                headings.append((row.page_num, cr.text, row.max_size))
    return find_anchors(headings), headings
