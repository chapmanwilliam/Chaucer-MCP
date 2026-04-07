# Chaucer MCP — Session Handoff

## Status: DEPLOYED AND LIVE ✅

The full pipeline is built, ingested, and serving from Cloudflare. The MCP
endpoint is `https://chaucer-mcp.wchapman10.workers.dev/mcp` and is in use.

## Live Cloudflare resources

- **Vectorize index `chaucer`** — 1,220 vectors (1024-dim, cosine,
  voyage-3-large embeddings). Metadata indexes on `work`, `tale`,
  `fragment`, `book`, `section_type`, `pdf_page_start`.
- **KV `chaucer-chunk-text`** (id `0a345033bf124f3dadc3e1cc50fa8a8d`) —
  1,220 deduped chunk records keyed by chunk id (JSON: `{text, metadata}`).
- **KV `OAUTH_KV`** — reused from white-book.
- **R2 bucket `chaucer-pdf`** — public r2.dev URL serving the bookmarked
  Riverside PDF (90 MB) at `/riverside.pdf`. Public base is in the
  Worker secret `CHAUCER_PDF_URL`.
- **Worker `chaucer-mcp`** — deployed at
  `https://chaucer-mcp.wchapman10.workers.dev`. Secrets set:
  `VOYAGE_API_KEY`, `AUTH_TOKEN` (bearer), `AUTH_PIN` (PIN login),
  `COOKIE_ENCRYPTION_KEY`, `CHAUCER_PDF_URL`.

## Coverage summary

| Work / section            | Chunks  |
|---------------------------|---------|
| Canterbury Tales (verse)  |    216  |
| Canterbury Tales (prose)  |     26  | (Mel + ParsT)
| CT marginal glosses       |    154  |
| Troilus and Criseyde      |     78  |
| Boece                     |     77  |
| Romaunt of the Rose       |     58  | (Fragments A, B, C)
| The Legend of Good Women  |     30  |
| Astrolabe                 |     23  |
| The House of Fame         |     16  |
| The Book of the Duchess   |     11  |
| The Parliament of Fowls   |      7  |
| Anelida and Arcite        |      4  |
| Explanatory Notes         |    520  |
| **Total**                 | **1,220** |

CT coverage: 49/49 verse tales (anchored or interpolated) + 2 prose
tales. Troilus: all 5 books anchored. Romaunt of the Rose anchored at
p737 and chunked into Fragment A (lines 1–1705, p738–756), Fragment B
(1706–5810, p757–798), Fragment C (5811–7696, p799–820). All 11 of
Chaucer's major works are now indexed and searchable.

## Repo layout

```
Chaucer-mcp/
  CLAUDE.md                       # original project spec
  HANDOFF.md                      # this file
  README.md
  The Riverside Chaucer.pdf       # 89 MB source (gitignored)
  data/
    works-metadata.json           # static metadata
    headings.jsonl                # cached heading scan (HEADING_MAJOR rows)
    anchors.json                  # work / tale / Troilus-book PDF pages
    chunks.jsonl                  # 1,162 chunks ready for upload (gitignored)
    embeddings.jsonl              # Voyage embedding cache, keyed by id+text fingerprint (gitignored)
    dry-run-sample.txt            # human-readable chunk preview
    The Riverside Chaucer - bookmarked.pdf   # 90 MB bookmarked PDF (gitignored)
  ingest/
    pyproject.toml                # uv project (pymupdf, pypdf, httpx, pydantic, pyyaml, ...)
    config.yaml                   # paths, embedding provider, chunking params, CF resource ids
    .venv/                        # uv-managed
    src/chaucer_ingest/
      __init__.py
      models.py                   # WorkDef, TaleDef, CT_TALES, Chunk, ChunkMetadata, SectionType
      extract.py                  # column-aware PDF row extraction + classifier
      anchors.py                  # heading patterns + scan_headings_cached + find_anchors
      body.py                     # body-text collector (verse/prose), wrap-joining, non-verse filter
      chunker.py                  # CT/Troilus/short-works/Romaunt/prose/gloss/explanatory-note chunkers
      embed.py                    # Voyage AI REST client (httpx)
      upload.py                   # Cloudflare Vectorize + KV REST upload + dedup
    scripts/
      probe.py / probe_full.py / probe_raw.py   # PDF inspection helpers
      scan_headings.py            # full heading walk (cached output in data/)
      find_anchors.py             # match headings → anchors.json
      dump_body.py                # body-text validation dump
      dry_run.py                  # full chunker → data/chunks.jsonl + sample
      bookmark_pdf.py             # build bookmarked PDF with named destinations
      ingest.py                   # full pipeline: chunk → embed → CF upload
```

## Workers MCP server

Lives in:
```
/Users/William/Dropbox (Personal)/My documents/Claude code/Remote server for mcp - chaucer/
  src/index.ts        # MCP server with 5 tools + OAuth/PIN flow
  wrangler.toml       # bindings for VECTORIZE, CHUNK_TEXT_KV, OAUTH_KV
  package.json        # @modelcontextprotocol/sdk, @cloudflare/workers-oauth-provider, zod
```

### Tools

| Tool                  | Purpose                                                          |
|-----------------------|------------------------------------------------------------------|
| `chaucer_search`      | Semantic search; optional filters: work, tale, book, section_type |
| `chaucer_lookup`      | Structural lookup by work/tale/book + line range                  |
| `chaucer_cite`        | Resolve a citation string ("KnT 1500", "Tr II.456", "CT I.1-18", "GP", "Boece II", "BD 123" …) |
| `chaucer_list_works`  | Inventory of indexed works (page bands of 50, topK=50)            |
| `chaucer_get_pdf_link`| Resolve a citation → R2 PDF URL with `#nameddest=…`               |

### Citation parser supports

- CT by fragment+line: `CT I.43`, `CT VII.1234`, `CT III.1-50`
  (resolved to a specific tale via `taleForFragmentLine` so the
  Vectorize filter is selective enough)
- CT by tale code + line: `KnT 1500`, `WBP 1-50`, `PardT 463`
- Bare CT tale: `KnT`, `WBP` (returns full tale)
- Troilus: `Tr II.456`, `Troilus III.1-50`
- Short verse: `BD 123`, `HF 1500`, `PF 200`, `Anel 50`, `LGW 1-100`
- Bare work: `BD`, `Anelida and Arcite`, `House of Fame`, `Parliament of Fowls`, `Legend of Good Women`
- Prose: `Boece II`, `Astr I`, bare `Boece`/`Astrolabe`/`Boethius`
- Romaunt of the Rose: bare `Romaunt`, `Romaunt of the Rose`

### PDF named-destinations

`chaucer_get_pdf_link` mirrors the keys produced by `bookmark_pdf.py`:
- `gp`, `knt`, `wbp`, `pardt` (one per CT tale, lowercase code)
- `knt_0860`, `knt_0870` … (one per 10 lines within verse tales, floor-rounded)
- `tr_i`, `tr_ii` (one per Troilus book)
- `tr_i_0010`, `tr_i_0020` … (every 10 lines within each Troilus book)
- `bd`, `hf`, `pf`, `anel`, `lgw`, `boece`, `astrolabe`, `romaunt`,
  `shortpoems`, `explanatory_notes` (one per work)

## How to re-run anything

### Re-chunk and re-upload (after editing the chunker or extractor)

```bash
cd "/Users/William/Dropbox (Personal)/My documents/Claude code/Chaucer-mcp/ingest"
export PATH="$HOME/.local/bin:$PATH"
export VOYAGE_API_KEY=pa-wADFXeukMr-xk8RY0GqxENZQcoztIuKpO3zNK-XP5sJ
export CLOUDFLARE_API_TOKEN="$(cat ~/.chaucer-cf-token)"
uv run python scripts/dry_run.py            # rewrites data/chunks.jsonl + sample
uv run python scripts/ingest.py --skip-chunk  # embed (cache hit) + upload
```

The embedding cache (`data/embeddings.jsonl`) is keyed by chunk id +
sha256(text)[:16], so unchanged chunks skip the Voyage call.

### Re-deploy the Workers server

```bash
cd "/Users/William/Dropbox (Personal)/My documents/Claude code/Remote server for mcp - chaucer"
unset CLOUDFLARE_API_TOKEN          # so wrangler uses its OAuth login, not the narrow ingest token
npx wrangler deploy
```

(Wrangler needs `Workers Scripts:Edit` and friends; the ingest token only
has `Vectorize:Edit` + `Workers KV Storage:Edit`. Two different auth
contexts — keep them separate.)

### Recreate the bookmarked PDF and re-upload to R2

```bash
cd "/Users/William/Dropbox (Personal)/My documents/Claude code/Chaucer-mcp/ingest"
uv run python scripts/bookmark_pdf.py
cd ..
npx wrangler r2 object put chaucer-pdf/riverside.pdf \
  --file="data/The Riverside Chaucer - bookmarked.pdf" \
  --content-type="application/pdf" --remote
```

## Architecture decisions worth remembering

### PDF extraction (`extract.py`)

- **Two-column layout is universal** in the Riverside (verse, prose, short
  poems). Spans must be assigned to columns *before* row grouping or
  left-and-right verse lines get fused at the same y-position.
- **Headline rows are detected before column splitting** by clustering
  spans by y, requiring large font, and then routing the entire cluster
  to column 0 with full-page geometry — otherwise titles like "THE
  CANTERBURY TALES" get split into "The Canterbury" / "Tales".
- **PyMuPDF emits whitespace-only "phantom" spans with inflated font
  sizes** that pollute font detection and bridge the column gutter. We
  filter them out before classification.
- **Per-page body font detection** — Riverside uses different sizes per
  work (KnT verse ≈ 11pt, GP verse ≈ 12pt, Astrolabe prose ≈ 10pt). A
  corpus-wide constant fails; we estimate body size from each page's
  own left-column word spans (≥4 chars, ≥10pt, upper 65% of page).

### Chunker (`chunker.py`)

- **Heading-anchored, line-interpolated.** Each anchored tale gets its
  PDF page range from `anchors.json`; canonical line ranges come from
  `models.CT_TALES`. Visual lines are sliced into ~400-line chunks and
  the canonical line range is computed by linear interpolation.
- **Unanchored CT sub-prologues** (16 of them) are interpolated by
  cumulative-line position between anchored neighbours, with floor
  rounding clamped strictly below the next anchor's first page (so
  e.g. MLP doesn't collide with WBP).
- **Per-tale id deduplication** — when interpolation collapses
  several visual slices to the same canonical line range (Ret has 12
  lines), a `.2`, `.3` suffix disambiguates the chunk id.
- **Glosses and explanatory notes** are emitted as their own chunks
  with `section_type="gloss"` / `"explanatory_note"`, tagged with the
  tale they refer to (for glosses) or the most recent heading (for
  notes).

### Workers MCP server (`src/index.ts`)

- **Vectorize V2 binding requires metadata indexes** to be created
  (`wrangler vectorize create-metadata-index ...`) AND vectors must be
  upserted *after* the index exists. We re-upserted after creation.
  Without metadata indexes, filters silently match nothing.
- **`returnMetadata: "all"` caps `topK` at 50.** With dummy zero-vector
  queries, the 50 returned aren't always the ones the caller wants —
  this is why fragment-only filters were missing GP. The fix in
  `chaucer_cite` is to resolve fragment+line to a specific tale before
  filtering, so the filter is selective enough that 50 is plenty.
- **`chaucer_list_works`** sweeps `pdf_page_start` in 50-page bands so
  sparse works (BD 11 chunks, Anel 4, PF 7) aren't crowded out by
  denser neighbours like Boece (77). Without the narrow bands, the
  100-page bands previously used would silently drop BD/Anel.
- **`chaucer_cite "CT [Frag].[Line]"`** resolves fragment+line to a
  specific tale via `taleForFragmentLine()` (a `CT_TALES_TABLE`
  baked into the Workers code) BEFORE filtering. Without this,
  filtering on `fragment="I"` alone returns 50 of fragment I's 88
  chunks via the dummy zero-vector ranking — and the GP first chunk
  isn't always among them, so line-range overlap filtering returned
  empty. Resolving to `tale="GP"` makes the filter selective enough
  that the topK=50 cap doesn't matter.
- **Vectorize topK is capped at 50** when `returnMetadata: "all"` —
  attempting topK=100 returns `VECTOR_QUERY_ERROR 40025`. With
  `returnMetadata: "indexed"` and `returnValues: false` you can go
  to 100, but we currently always need full metadata.
- **PIN-based OAuth** is the same plumbing as the white-book server.
  Tokens last 90 days. The PIN is in the `AUTH_PIN` worker secret.

## Daughter access (use case: undergraduate English literature student)

She uses Claude.ai with a custom Connector pointing at
`https://chaucer-mcp.wchapman10.workers.dev/mcp`. PIN = `847291` (also
in the `AUTH_PIN` secret). Recommended Project Instructions are in the
email I drafted in the chat history — they tell Claude to always quote
from the MCP, preserve Middle English orthography, cite by tale/line,
and pull `section_type=explanatory_note` chunks for criticism.

## Known issues / future work

### Quality

- **Romaunt fragment boundaries are page-offset based** — Fragment B/C
  page boundaries (`_ROMAUNT_FRAGMENTS` in `chunker.py`) come from a
  one-off probe of the PDF (B starts ~p757, C ~p799), not from
  detected headings. They're approximate and could drift if the
  source PDF is replaced. Verified against the Riverside layout and
  good enough for ±5-line accuracy. Anchored chunked content for all
  three fragments is correct (probed via `chaucer_search`).
- **Short Poems** are anchored as a single block at p683; individual
  poems aren't anchored. The handoff plan suggests a second heading
  pass over `headings.jsonl` filtered to pages 683–712 looking for
  poem titles ("AN ABC", "TRUTH", "GENTILESSE", etc.). One chunk per
  poem.
- **Some interpolated CT sub-prologues collapse to wrong pages**
  (FrT, ThopP/Thop adjacent collisions). Visible in `chaucer_search`
  results as occasional content from the next or previous tale.
- **KnT Latin epigraph "Scithice post aspera gentis"** still appears
  as a body line because my non-verse pattern only catches the
  trailing `&c.` row. Could extend with a neighbour-row rule.
- **`looref*` / `wyde-where*senten` style corruptions** are real PDF
  noise (italicised footnote markers OCR'd into the word itself).
  Won't go away without a better source text.
- **Per-page body font detection sometimes drifts on prose pages**
  with unusual layouts; rare.

### Coverage

- **6 short prose markers** (NPE, MLP, MelP, etc.) interpolate
  approximately rather than from anchored headings.
- **Textual notes** are not ingested (per the user's call). Only
  explanatory notes.
- **Heading detection in the explanatory-notes section** is noisy —
  some chunks have `heading: "950 EXPLANATORY NOTES"` (a running
  header bleed) instead of the actual section title. Doesn't affect
  searchability but the `heading` field isn't always informative.

### Server / ops

- **Voyage rate limit** is hard-coded to 3 RPM in `embed.py`. The user
  has a paid key — we could safely raise this to 60 RPM for faster
  re-ingests.
- **Embedding cache** lives in `data/embeddings.jsonl` (append-only).
  After many edits the file gets stale entries; a cleanup pass that
  drops entries whose chunk id no longer exists would help.
- **No CI / no tests.** The pipeline is one-off enough that hand
  validation has been the loop.

## Open questions for next session

1. **mcp-portal registration** — chaucer-mcp needs to be added to the
   portal aggregator. The portal's server registry isn't in any local
   file I could find (`~/.claude.json`, Book MCP folder, generic
   `Remote server for mcp/`). The portal appears to be hosted with its
   own runtime config — find where it lives and add the chaucer entry
   there (URL `https://chaucer-mcp.wchapman10.workers.dev/mcp`,
   bearer auth + PIN).
2. Should the Short Poems be anchored individually? Worthwhile if she
   cites them — easy heading-scan pass.
3. Polish the `heading` metadata on explanatory-note chunks so search
   results display useful context.
4. Improve interpolated CT sub-prologue boundaries (FrT, ThopP/Thop
   adjacent collisions still produce some content bleed).

## Things NOT to do (preserved from original handoff)

- Don't try to make per-line PDF page numbers exact via OCR — ±5-line
  accuracy is the agreed standard.
- Don't commit `The Riverside Chaucer.pdf`, `data/headings.jsonl`,
  `data/chunks.jsonl`, `data/embeddings.jsonl`, `data/*.pdf`, or
  `~/.chaucer-cf-token`.
- Don't commit the Voyage API key to source. It lives in the Worker
  secret `VOYAGE_API_KEY` and as an env var on the ingest machine.
- The deployed Worker handles its own auth; don't disable PIN/bearer.

## Reference: tale code abbreviations

GP, KnT, MilP, MilT, RvP, RvT, CkP, CkT  (Fragment I)
MLI, MLP, MLT, MLE                       (II)
WBP, WBT, FrP, FrT, SumP, SumT           (III)
ClP, ClT, MerP, MerT                     (IV)
SqI, SqT, FranP, FranT                   (V)
PhyT, PardI, PardP, PardT                (VI)
ShT, PrP, PrT, ThopP, Thop, MelP, Mel,
MkP, MkT, NPP, NPT, NPE                  (VII)
SNP, SNT, CYP, CYT                       (VIII)
ManP, ManT                               (IX)
ParsP, ParsT, Ret                        (X)

## Files outside this repo worth knowing

- `Remote server for mcp - chaucer/` — the deployed Workers server
- `Remote server for mcp - whitebook/` — reference implementation we
  ported from
- `Book MCP/white-book-mcp/src/white_book_mcp/` — the Python source for
  the white-book ingest pipeline (different storage backend, but
  similar shape)
- `~/.chaucer-cf-token` — local file containing the narrow CF API
  token used by the ingest pipeline (Vectorize:Edit + KV:Edit only).
  Not used by wrangler (which has its own OAuth login).
