"""Data models for Chaucer MCP ingestion.

A Chunk is a searchable unit — typically ~400 lines of verse or a prose
paragraph group — with canonical metadata that lets us cite and link back
to the PDF by line number and page.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class SectionType(str, Enum):
    VERSE = "verse"                     # running verse text
    PROSE = "prose"                     # Boece, Astrolabe, Melibee, ParsT
    HEADING = "heading"                 # work/fragment/tale title block
    GLOSS = "gloss"                     # marginal word-glosses
    EXPLANATORY_NOTE = "explanatory_note"   # back-of-book notes
    TEXTUAL_NOTE = "textual_note"       # variant readings
    INTRODUCTION = "introduction"       # editorial intros per work
    FRONT_MATTER = "front_matter"       # preface, contents, etc.


class ChunkMetadata(BaseModel):
    """Canonical metadata attached to each chunk in Vectorize.

    All fields are strings or ints so Vectorize can filter on them.
    Empty string means "not applicable".
    """

    # Canonical work identification
    work: str = ""                      # e.g. "ct", "troilus", "bd", "hf", "pf", "lgw", "boece"
    work_title: str = ""                # e.g. "The Canterbury Tales"
    abbreviation: str = ""              # e.g. "CT", "Tr", "BD"

    # Sub-structure (only one or two of these will be set per work)
    fragment: str = ""                  # Canterbury Tales: "I"–"X" (roman)
    tale: str = ""                      # Canterbury Tales: "GP", "KnT", ...
    tale_title: str = ""                # e.g. "The Knight's Tale"
    book: str = ""                      # Troilus/Astrolabe/Boece book: "I"–"V"
    section: str = ""                   # Short poems: poem name; prose: part/section label

    # Line-range within the work's canonical numbering
    line_start: int = 0
    line_end: int = 0

    # PDF location (for hyperlinks back to the bookmarked PDF)
    pdf_page_start: int = 0
    pdf_page_end: int = 0

    # Classification and source
    section_type: str = SectionType.VERSE.value
    heading: str = ""                   # the nearest heading above this chunk
    source_file: str = "The Riverside Chaucer.pdf"
    char_count: int = 0


class Chunk(BaseModel):
    """A chunk of text ready for embedding + storage."""

    id: str                             # deterministic: e.g. "ct.knt.0859-1050"
    text: str
    metadata: ChunkMetadata


class SearchResult(BaseModel):
    """Shape returned by the MCP server (mirrors ChunkMetadata + text + score)."""

    text: str
    score: float
    work: str
    work_title: str
    abbreviation: str
    fragment: str = ""
    tale: str = ""
    tale_title: str = ""
    book: str = ""
    section: str = ""
    line_start: int = 0
    line_end: int = 0
    pdf_page_start: int = 0
    pdf_page_end: int = 0
    section_type: str = ""
    heading: str = ""
    source_file: str = ""


# --- Work registry ----------------------------------------------------------
# Canonical list of works in the Riverside Chaucer, used by the chunker's
# state machine to recognize work boundaries and seed metadata.

class WorkDef(BaseModel):
    id: str
    title: str
    abbreviation: str
    # Primary heading pattern in the PDF (uppercase, usually centred)
    heading_pattern: str
    has_fragments: bool = False     # Canterbury Tales only
    has_books: bool = False         # Troilus, Astrolabe, Boece
    is_prose: bool = False


WORKS: list[WorkDef] = [
    WorkDef(id="ct", title="The Canterbury Tales", abbreviation="CT",
            heading_pattern="THE CANTERBURY TALES", has_fragments=True),
    WorkDef(id="bd", title="The Book of the Duchess", abbreviation="BD",
            heading_pattern="THE BOOK OF THE DUCHESS"),
    WorkDef(id="hf", title="The House of Fame", abbreviation="HF",
            heading_pattern="THE HOUSE OF FAME"),
    WorkDef(id="anel", title="Anelida and Arcite", abbreviation="Anel",
            heading_pattern="ANELIDA AND ARCITE"),
    WorkDef(id="pf", title="The Parliament of Fowls", abbreviation="PF",
            heading_pattern="THE PARLIAMENT OF FOWLS"),
    WorkDef(id="boece", title="Boece", abbreviation="Bo",
            heading_pattern="BOECE", has_books=True, is_prose=True),
    WorkDef(id="troilus", title="Troilus and Criseyde", abbreviation="Tr",
            heading_pattern="TROILUS AND CRISEYDE", has_books=True),
    WorkDef(id="lgw", title="The Legend of Good Women", abbreviation="LGW",
            heading_pattern="THE LEGEND OF GOOD WOMEN"),
    WorkDef(id="shortpoems", title="The Short Poems", abbreviation="ShortP",
            heading_pattern="THE SHORT POEMS"),
    WorkDef(id="astrolabe", title="A Treatise on the Astrolabe", abbreviation="Astr",
            heading_pattern="A TREATISE ON THE ASTROLABE", has_books=True, is_prose=True),
    WorkDef(id="romaunt", title="The Romaunt of the Rose", abbreviation="Rom",
            heading_pattern="THE ROMAUNT OF THE ROSE"),
]


# --- Canterbury Tales structure (canonical from Riverside Chaucer) ---------

class TaleDef(BaseModel):
    code: str           # "GP", "KnT", ...
    title: str
    fragment: str       # "I"–"X"
    line_start: int
    line_end: int


CT_TALES: list[TaleDef] = [
    TaleDef(code="GP",    title="General Prologue",         fragment="I",    line_start=1,    line_end=858),
    TaleDef(code="KnT",   title="The Knight's Tale",        fragment="I",    line_start=859,  line_end=3108),
    TaleDef(code="MilP",  title="The Miller's Prologue",    fragment="I",    line_start=3109, line_end=3186),
    TaleDef(code="MilT",  title="The Miller's Tale",        fragment="I",    line_start=3187, line_end=3854),
    TaleDef(code="RvP",   title="The Reeve's Prologue",     fragment="I",    line_start=3855, line_end=3920),
    TaleDef(code="RvT",   title="The Reeve's Tale",         fragment="I",    line_start=3921, line_end=4324),
    TaleDef(code="CkP",   title="The Cook's Prologue",      fragment="I",    line_start=4325, line_end=4364),
    TaleDef(code="CkT",   title="The Cook's Tale",          fragment="I",    line_start=4365, line_end=4422),
    TaleDef(code="MLI",   title="Intro to Man of Law",      fragment="II",   line_start=1,    line_end=133),
    TaleDef(code="MLP",   title="The Man of Law's Prologue",fragment="II",   line_start=99,   line_end=133),
    TaleDef(code="MLT",   title="The Man of Law's Tale",    fragment="II",   line_start=134,  line_end=1162),
    TaleDef(code="MLE",   title="Man of Law's Epilogue",    fragment="II",   line_start=1163, line_end=1190),
    TaleDef(code="WBP",   title="The Wife of Bath's Prologue", fragment="III", line_start=1,  line_end=856),
    TaleDef(code="WBT",   title="The Wife of Bath's Tale",  fragment="III",  line_start=857,  line_end=1264),
    TaleDef(code="FrP",   title="The Friar's Prologue",     fragment="III",  line_start=1265, line_end=1300),
    TaleDef(code="FrT",   title="The Friar's Tale",         fragment="III",  line_start=1301, line_end=1664),
    TaleDef(code="SumP",  title="The Summoner's Prologue",  fragment="III",  line_start=1665, line_end=1708),
    TaleDef(code="SumT",  title="The Summoner's Tale",      fragment="III",  line_start=1709, line_end=2294),
    TaleDef(code="ClP",   title="The Clerk's Prologue",     fragment="IV",   line_start=1,    line_end=55),
    TaleDef(code="ClT",   title="The Clerk's Tale",         fragment="IV",   line_start=56,   line_end=1176),
    TaleDef(code="MerP",  title="The Merchant's Prologue",  fragment="IV",   line_start=1213, line_end=1244),
    TaleDef(code="MerT",  title="The Merchant's Tale",      fragment="IV",   line_start=1245, line_end=2418),
    TaleDef(code="SqI",   title="Intro to Squire's Tale",   fragment="V",    line_start=1,    line_end=8),
    TaleDef(code="SqT",   title="The Squire's Tale",        fragment="V",    line_start=9,    line_end=672),
    TaleDef(code="FranP", title="The Franklin's Prologue",  fragment="V",    line_start=673,  line_end=728),
    TaleDef(code="FranT", title="The Franklin's Tale",      fragment="V",    line_start=729,  line_end=1624),
    TaleDef(code="PhyT",  title="The Physician's Tale",     fragment="VI",   line_start=1,    line_end=286),
    TaleDef(code="PardI", title="Intro to Pardoner's Tale", fragment="VI",   line_start=287,  line_end=328),
    TaleDef(code="PardP", title="The Pardoner's Prologue",  fragment="VI",   line_start=329,  line_end=462),
    TaleDef(code="PardT", title="The Pardoner's Tale",      fragment="VI",   line_start=463,  line_end=968),
    TaleDef(code="ShT",   title="The Shipman's Tale",       fragment="VII",  line_start=1,    line_end=434),
    TaleDef(code="PrP",   title="The Prioress's Prologue",  fragment="VII",  line_start=435,  line_end=487),
    TaleDef(code="PrT",   title="The Prioress's Tale",      fragment="VII",  line_start=488,  line_end=690),
    TaleDef(code="ThopP", title="Prologue to Sir Thopas",   fragment="VII",  line_start=691,  line_end=710),
    TaleDef(code="Thop",  title="The Tale of Sir Thopas",   fragment="VII",  line_start=711,  line_end=918),
    TaleDef(code="MelP",  title="Prologue to Melibee",      fragment="VII",  line_start=919,  line_end=966),
    TaleDef(code="Mel",   title="The Tale of Melibee",      fragment="VII",  line_start=967,  line_end=1888),
    TaleDef(code="MkP",   title="The Monk's Prologue",      fragment="VII",  line_start=1889, line_end=1990),
    TaleDef(code="MkT",   title="The Monk's Tale",          fragment="VII",  line_start=1991, line_end=2766),
    TaleDef(code="NPP",   title="The Nun's Priest's Prologue", fragment="VII", line_start=2767, line_end=2820),
    TaleDef(code="NPT",   title="The Nun's Priest's Tale",  fragment="VII",  line_start=2821, line_end=3446),
    TaleDef(code="NPE",   title="Nun's Priest's Epilogue",  fragment="VII",  line_start=3447, line_end=3462),
    TaleDef(code="SNP",   title="The Second Nun's Prologue",fragment="VIII", line_start=1,    line_end=119),
    TaleDef(code="SNT",   title="The Second Nun's Tale",    fragment="VIII", line_start=120,  line_end=553),
    TaleDef(code="CYP",   title="The Canon's Yeoman's Prologue", fragment="VIII", line_start=554, line_end=719),
    TaleDef(code="CYT",   title="The Canon's Yeoman's Tale",fragment="VIII", line_start=720,  line_end=1481),
    TaleDef(code="ManP",  title="The Manciple's Prologue",  fragment="IX",   line_start=1,    line_end=104),
    TaleDef(code="ManT",  title="The Manciple's Tale",      fragment="IX",   line_start=105,  line_end=362),
    TaleDef(code="ParsP", title="The Parson's Prologue",    fragment="X",    line_start=1,    line_end=74),
    TaleDef(code="ParsT", title="The Parson's Tale",        fragment="X",    line_start=75,   line_end=1080),
    TaleDef(code="Ret",   title="Chaucer's Retraction",     fragment="X",    line_start=1081, line_end=1092),
]


def tale_for_line(fragment: str, line: int) -> Optional[TaleDef]:
    """Return the TaleDef that contains (fragment, line), if any."""
    for t in CT_TALES:
        if t.fragment == fragment and t.line_start <= line <= t.line_end:
            return t
    return None
