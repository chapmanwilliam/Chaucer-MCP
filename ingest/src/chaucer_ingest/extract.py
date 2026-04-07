"""Position-aware PDF extraction for the Riverside Chaucer.

Uses PyMuPDF (fitz) to read each page as blocks -> lines -> spans, with font,
size, and x/y coordinates preserved. We then classify each line row as:

    - HEADING        (large font, centred, upper case)
    - BODY_VERSE     (normal body text, left-aligned, with optional line number)
    - BODY_PROSE     (normal body, justified; used by Boece/Astrolabe/...)
    - LINE_NUMBER    (a standalone numeric in the right margin, attached to a
                      body row) — we also normalise OCR glitches like "is" -> 15
    - GLOSS          (small font, in the lower footnote zone, labelled with
                      an opening line number)
    - NOTE_REF       (marginal explanatory-note cue — usually a small digit)
    - RUNNING_HEAD   (the work/fragment title at the very top of the page)
    - PAGE_NUMBER    (printed page number)
    - BLANK / NOISE

The classifier is deliberately conservative: anything it can't place is
returned as OTHER and ignored by the chunker.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Iterator, Optional

import fitz  # PyMuPDF


# --- Row primitive ----------------------------------------------------------


@dataclass
class Span:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    font: str
    size: float

    @property
    def mid_y(self) -> float:
        return (self.y0 + self.y1) / 2.0


@dataclass
class Row:
    """A horizontal row of spans, grouped by y-position within a tolerance."""
    spans: list[Span] = field(default_factory=list)
    page_num: int = 0  # 1-indexed PDF page
    column: int = 0    # 0 = left (or only) column, 1 = right column
    col_x0: float = 0.0  # x range of the column this row belongs to
    col_x1: float = 0.0

    @property
    def y(self) -> float:
        return sum(s.mid_y for s in self.spans) / len(self.spans) if self.spans else 0.0

    @property
    def x_min(self) -> float:
        return min(s.x0 for s in self.spans) if self.spans else 0.0

    @property
    def x_max(self) -> float:
        return max(s.x1 for s in self.spans) if self.spans else 0.0

    @property
    def max_size(self) -> float:
        return max(s.size for s in self.spans) if self.spans else 0.0

    @property
    def dominant_font(self) -> str:
        if not self.spans:
            return ""
        # pick the span with largest text length
        return max(self.spans, key=lambda s: len(s.text)).font

    def text(self) -> str:
        # Spans are sorted left-to-right; join with single spaces but collapse
        # duplicate whitespace the PDF often inserts.
        sorted_spans = sorted(self.spans, key=lambda s: s.x0)
        out = " ".join(s.text for s in sorted_spans if s.text.strip())
        return re.sub(r"\s+", " ", out).strip()

    def body_text(self) -> str:
        """Text excluding any right-margin line-number span (x > 260)."""
        sorted_spans = sorted(
            (s for s in self.spans if s.x0 < 260), key=lambda s: s.x0
        )
        out = " ".join(s.text for s in sorted_spans if s.text.strip())
        return re.sub(r"\s+", " ", out).strip()


# --- Row classification -----------------------------------------------------


class RowKind:
    HEADING_MAJOR = "heading_major"
    HEADING_MINOR = "heading_minor"
    BODY = "body"
    GLOSS = "gloss"
    NOTE = "note"
    RUNNING_HEAD = "running_head"
    PAGE_NUMBER = "page_number"
    OTHER = "other"


@dataclass
class ClassifiedRow:
    row: Row
    kind: str
    line_number: Optional[int] = None   # detected printed line-number marker
    text: str = ""                      # body text (sans line number)


_NUM_RE = re.compile(r"^\d{1,4}$")
# Common OCR glitches for line-number markers seen in the Riverside PDF:
#   "is"  -> 15
#   "io"  -> 10  (rare)
#   "Z0"  -> 20
#   "loo" -> 100
_OCR_NUM_FIX = {
    "is": 15, "IS": 15,
    "io": 10, "IO": 10,
    "Zo": 20, "ZO": 20,
    "loo": 100, "IOO": 100,
    "ioo": 100,
    "iso": 150,
    "zoo": 200,
}


def _parse_line_number(token: str) -> Optional[int]:
    """Return a line-number value if `token` looks like one, else None."""
    t = token.strip()
    if not t:
        return None
    if _NUM_RE.match(t):
        v = int(t)
        if 1 <= v <= 9999:
            return v
    if t in _OCR_NUM_FIX:
        return _OCR_NUM_FIX[t]
    return None


def detect_columns(spans: list["Span"], page_width: float) -> list[tuple[float, float]]:
    """Detect column x-ranges for a single page from its spans.

    Returns a list of (x0, x1) ranges, one per column, in left-to-right order.
    Falls back to a single full-width column when no clean gutter is found.

    Strategy: bin span midpoints by 4-pt buckets, look for the widest empty
    band whose centre lies in the middle 30% of the page width, requiring at
    least ~10pt of empty space and content on both sides.
    """
    if not spans:
        return [(0.0, page_width)]

    mids = [(s.x0 + s.x1) / 2 for s in spans]
    page_w = page_width
    lo = page_w * 0.35
    hi = page_w * 0.65

    # Sort and walk for the largest gap whose centre is in [lo, hi].
    mids_sorted = sorted(mids)
    best_gap = 0.0
    best_centre = 0.0
    prev = mids_sorted[0]
    for m in mids_sorted[1:]:
        gap = m - prev
        centre = (prev + m) / 2
        if gap > best_gap and lo <= centre <= hi:
            best_gap = gap
            best_centre = centre
        prev = m

    if best_gap < 10.0:
        return [(0.0, page_w)]

    # Sanity: there should be content on both sides of the gutter.
    left_count = sum(1 for m in mids if m < best_centre)
    right_count = sum(1 for m in mids if m > best_centre)
    if left_count < 5 or right_count < 5:
        return [(0.0, page_w)]

    return [(0.0, best_centre), (best_centre, page_w)]


def _column_for_x(x_mid: float, columns: list[tuple[float, float]]) -> int:
    for i, (x0, x1) in enumerate(columns):
        if x0 <= x_mid < x1:
            return i
    return len(columns) - 1


def classify_row(
    row: Row,
    *,
    body_font_size: float,
    page_height: float,
    page_width: float,
) -> ClassifiedRow:
    """Classify a row based on position, font size, and content."""
    txt = row.text().strip()
    if not txt:
        return ClassifiedRow(row=row, kind=RowKind.OTHER, text="")

    y = row.y
    max_size = row.max_size

    # fitz is top-origin: y=0 at top of page, y=page_height at bottom.
    top_zone = y < 60
    bottom_zone = y > page_height - 60
    lower_half = y > page_height * 0.55

    # Column geometry: when assigned, use column-relative x for "centred-ness"
    # so right-column body rows aren't mistaken for centred headings.
    if row.col_x1 > row.col_x0:
        col_w = row.col_x1 - row.col_x0
        col_indent = (row.x_min - row.col_x0) / col_w if col_w > 0 else 0
    else:
        col_indent = row.x_min / page_width if page_width > 0 else 0

    # Running header at the very top.
    if top_zone and len(txt) < 80 and max_size < body_font_size + 2:
        return ClassifiedRow(row=row, kind=RowKind.RUNNING_HEAD, text=txt)

    # Page number: a short numeric at top or bottom of page.
    if _NUM_RE.match(txt) and (top_zone or bottom_zone):
        return ClassifiedRow(row=row, kind=RowKind.PAGE_NUMBER, text=txt)

    # Major heading: substantially larger than body, indented within its column.
    if max_size >= body_font_size + 2 and len(txt) < 120:
        if col_indent > 0.10 and not lower_half:
            if txt.isupper() or re.match(r"^[A-Z][A-Za-z' ]+$", txt):
                return ClassifiedRow(row=row, kind=RowKind.HEADING_MAJOR, text=txt)

    # Minor heading (clearly larger than body, indented within its column).
    # Threshold is wider than +0.5 because per-page body size varies and we
    # don't want to misclassify slightly-larger verse spans as headings.
    if (
        max_size > body_font_size + 1.5
        and col_indent > 0.15
        and not lower_half
        and len(txt) < 80
    ):
        return ClassifiedRow(row=row, kind=RowKind.HEADING_MINOR, text=txt)

    # Gloss / footnote zone: small font in the lower half of the page.
    # Riverside glosses are ~10pt on verse pages where body is ~13-14pt.
    if max_size < body_font_size - 1.5 and lower_half:
        return ClassifiedRow(row=row, kind=RowKind.GLOSS, text=txt)

    # Body row — look for a line-number span in the rightmost ~12% of this
    # row's column. col_x1 is set when extract_rows assigns columns; fall
    # back to the legacy x>260 threshold when running on raw rows.
    if row.col_x1 > row.col_x0:
        marker_x = row.col_x1 - (row.col_x1 - row.col_x0) * 0.12
    else:
        marker_x = 260.0
    line_number: Optional[int] = None
    body_spans = [s for s in row.spans if s.x0 < marker_x]
    marker_spans = [s for s in row.spans if s.x0 >= marker_x]
    for m in marker_spans:
        n = _parse_line_number(m.text.strip())
        if n is not None:
            line_number = n
            break

    body_text = " ".join(s.text for s in sorted(body_spans, key=lambda s: s.x0))
    body_text = re.sub(r"\s+", " ", body_text).strip()

    if not body_text:
        return ClassifiedRow(row=row, kind=RowKind.OTHER, text="")

    return ClassifiedRow(row=row, kind=RowKind.BODY, text=body_text, line_number=line_number)


# --- Page iteration ---------------------------------------------------------


def detect_page_body_size(spans: list["Span"], page_height: float, columns: list[tuple[float, float]]) -> float:
    """Estimate body font size for a single page from its own spans.

    Uses the same heuristic as the corpus-wide detector but with the page's
    own column geometry: alphabetic words ≥4 chars, ≥10pt, in left column,
    upper 65% of page.
    """
    histogram: dict[float, int] = {}
    left_x0, left_x1 = columns[0]
    for s in spans:
        t = s.text.strip()
        if len(t) < 4 or not any(c.isalpha() for c in t):
            continue
        if s.size < 10.0:
            continue
        mid = (s.x0 + s.x1) / 2
        if not (left_x0 <= mid < left_x1):
            continue
        if s.mid_y > page_height * 0.65:
            continue
        sz = round(s.size * 2) / 2
        histogram[sz] = histogram.get(sz, 0) + len(t)
    if not histogram:
        return 0.0  # signal "unknown — caller should fall back"
    return max(histogram.items(), key=lambda kv: kv[1])[0]


def extract_page_rows(page: "fitz.Page", page_num: int, *, y_tolerance: float = 2.5) -> list[Row]:
    """Extract rows from a single page, with column detection.

    Spans are first assigned to columns based on the page's detected gutter
    (if any), then grouped into rows within each column by y-position.
    Returned rows are in reading order: column 0 top-to-bottom, then
    column 1 top-to-bottom.
    """
    page_width = page.rect.width
    raw_spans: list[Span] = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                text = span.get("text", "")
                # Drop whitespace-only spans — PyMuPDF emits these with
                # inflated font sizes that pollute every downstream signal.
                if not text or not text.strip():
                    continue
                bbox = span.get("bbox", [0, 0, 0, 0])
                raw_spans.append(Span(
                    text=text,
                    x0=bbox[0], y0=bbox[1], x1=bbox[2], y1=bbox[3],
                    font=span.get("font", ""),
                    size=float(span.get("size", 0.0)),
                ))

    # Detect columns from spans whose midpoints lie in plausible body text
    # zones (skip full-width headings, and skip whitespace-only "phantom"
    # spans that PyMuPDF emits with inflated font sizes — these otherwise
    # bridge the gutter and defeat column detection).
    body_like = [
        s for s in raw_spans
        if s.text.strip() and (s.x1 - s.x0) < page_width * 0.6
    ]
    columns = detect_columns(body_like or raw_spans, page_width)

    # Identify "headline" y-clusters BEFORE column assignment. PyMuPDF
    # emits one span per word, so a centred section title like
    # "THE CANTERBURY TALES" arrives as several narrow word-spans whose
    # individual midpoints split across columns. We group spans by y, and
    # any group whose collective x-span exceeds ~50% of the page width AND
    # whose font is clearly larger than body text is force-routed to col 0
    # as a single banner row.
    headline_span_ids: set[int] = set()
    if len(columns) > 1:
        # Estimate body size cheaply from the most common medium-large size.
        size_hist: dict[float, int] = {}
        for s in raw_spans:
            t = s.text.strip()
            if len(t) >= 4 and any(c.isalpha() for c in t) and s.size >= 10.0:
                sz = round(s.size * 2) / 2
                size_hist[sz] = size_hist.get(sz, 0) + len(t)
        body_est = max(size_hist.items(), key=lambda kv: kv[1])[0] if size_hist else 11.0

        # Group spans by y (loose tolerance) and look for big-font, wide groups.
        ysorted = sorted(raw_spans, key=lambda s: s.mid_y)
        cluster: list[Span] = []
        cluster_y = -1e9
        def _flush(c: list[Span]) -> None:
            if not c:
                return
            big = [s for s in c if s.size >= body_est + 2.5 and s.text.strip()]
            if not big:
                return
            xmin = min(s.x0 for s in big)
            xmax = max(s.x1 for s in big)
            big_max_size = max(s.size for s in big)
            # Accept the cluster as a headline if it's reasonably wide, OR
            # if its font is dramatically larger than body (e.g. "BOOK I",
            # "I", or other terse but unmistakable section markers).
            if (xmax - xmin) >= page_width * 0.22 or big_max_size >= body_est + 5.0:
                # Include every span in the y-cluster (not just the big ones).
                # PyMuPDF sometimes reports thin glyphs like "I" with a much
                # smaller size than their visual neighbours; we want them in
                # the same headline row.
                for s in c:
                    if s.text.strip():
                        headline_span_ids.add(id(s))
        for sp in ysorted:
            if abs(sp.mid_y - cluster_y) > 4.0:
                _flush(cluster)
                cluster = [sp]
                cluster_y = sp.mid_y
            else:
                cluster.append(sp)
                cluster_y = (cluster_y + sp.mid_y) / 2
        _flush(cluster)

    # Bucket spans by column.
    by_col: list[list[Span]] = [[] for _ in columns]
    for sp in raw_spans:
        if id(sp) in headline_span_ids:
            by_col[0].append(sp)
            continue
        # Wide individual spans (rare with PyMuPDF, but possible) → col 0.
        if (sp.x1 - sp.x0) > page_width * 0.6 and len(columns) > 1:
            by_col[0].append(sp)
            continue
        col = _column_for_x((sp.x0 + sp.x1) / 2, columns)
        by_col[col].append(sp)

    # Group spans within each column into rows by y-position.
    out: list[Row] = []
    for col_idx, col_spans in enumerate(by_col):
        col_x0, col_x1 = columns[col_idx]
        col_spans.sort(key=lambda s: (s.mid_y, s.x0))
        rows: list[Row] = []
        for sp in col_spans:
            placed = False
            for r in rows:
                if abs(r.y - sp.mid_y) <= y_tolerance:
                    r.spans.append(sp)
                    placed = True
                    break
            if not placed:
                # If this span is part of a headline cluster, give the row
                # full-page geometry so heading classification doesn't reject
                # it for being "off-centre" within column 0's narrow x range.
                if id(sp) in headline_span_ids:
                    rcx0, rcx1 = 0.0, page_width
                else:
                    rcx0, rcx1 = col_x0, col_x1
                rows.append(Row(
                    spans=[sp], page_num=page_num,
                    column=col_idx, col_x0=rcx0, col_x1=rcx1,
                ))
        for r in rows:
            r.spans.sort(key=lambda s: s.x0)
        rows.sort(key=lambda r: r.y)
        out.extend(rows)
    return out


def extract_rows(doc: fitz.Document, *, y_tolerance: float = 2.5) -> Iterator[Row]:
    """Walk the whole PDF yielding column-aware Rows in reading order."""
    for page_idx, page in enumerate(doc, start=1):
        yield from extract_page_rows(page, page_idx, y_tolerance=y_tolerance)


def detect_body_font_size(doc: fitz.Document, *, sample_pages: int = 60) -> float:
    """Estimate the dominant body-text font size.

    Samples spans inside the left column of two-column verse pages
    (mid-Knight's-Tale, where the layout is stable). Only counts spans
    of ≥20 chars in the upper 80% of the page so glosses don't dominate.
    """
    histogram: dict[float, int] = {}
    start = 100
    end = min(start + sample_pages, doc.page_count)
    for i in range(start, end):
        page = doc[i]
        page_height = page.rect.height
        page_width = page.rect.width
        spans_raw: list[Span] = []
        for block in page.get_text("dict").get("blocks", []):
            if block.get("type", 0) != 0:
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    t = span.get("text", "")
                    if not t:
                        continue
                    bb = span.get("bbox", [0, 0, 0, 0])
                    spans_raw.append(Span(text=t, x0=bb[0], y0=bb[1], x1=bb[2], y1=bb[3],
                                          font=span.get("font", ""),
                                          size=float(span.get("size", 0.0))))
        body_like = [s for s in spans_raw if s.text.strip() and (s.x1 - s.x0) < page_width * 0.6]
        columns = detect_columns(body_like or spans_raw, page_width)
        left_x0, left_x1 = columns[0]
        # Per-word spans: only count substantive word spans (≥3 chars,
        # alphabetic, no whitespace-only phantoms).
        for s in spans_raw:
            t = s.text.strip()
            if len(t) < 4 or not any(c.isalpha() for c in t):
                continue
            if s.size < 10.0:  # below this is glosses / notes / page numbers
                continue
            mid = (s.x0 + s.x1) / 2
            if not (left_x0 <= mid < left_x1):
                continue
            if s.mid_y > page_height * 0.65:
                continue
            sz = round(s.size * 2) / 2
            histogram[sz] = histogram.get(sz, 0) + len(t)
    if not histogram:
        return 14.0
    return max(histogram.items(), key=lambda kv: kv[1])[0]
