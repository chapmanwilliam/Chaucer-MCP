"""Full ingest pipeline: (re)chunk → embed → upload to CF Vectorize + KV.

Usage:
    export VOYAGE_API_KEY=...
    export CLOUDFLARE_API_TOKEN=...
    export CLOUDFLARE_ACCOUNT_ID=...  # optional, read from config.yaml otherwise
    uv run python scripts/ingest.py            # full run
    uv run python scripts/ingest.py --dry      # chunks only, no API calls
    uv run python scripts/ingest.py --embed    # chunk + embed, skip upload
    uv run python scripts/ingest.py --limit 10 # only first 10 chunks (smoke test)

Writes embeddings cache to data/embeddings.jsonl so a re-run can skip the
Voyage step if chunks haven't changed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import fitz
import yaml

from chaucer_ingest.chunker import chunk_all, load_anchors
from chaucer_ingest.embed import embedder_from_env
from chaucer_ingest.upload import (
    chunks_to_kv_items,
    chunks_to_vector_records,
    uploader_from_env,
)


PDF = ROOT.parent / "The Riverside Chaucer.pdf"
ANCHORS = ROOT.parent / "data" / "anchors.json"
CFG = ROOT / "config.yaml"
CHUNKS = ROOT.parent / "data" / "chunks.jsonl"
EMB_CACHE = ROOT.parent / "data" / "embeddings.jsonl"


def _chunk_fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="chunk only, no API calls")
    ap.add_argument("--embed", action="store_true", help="chunk + embed, skip upload")
    ap.add_argument("--limit", type=int, default=0, help="only process first N chunks")
    ap.add_argument("--skip-chunk", action="store_true",
                    help="reuse existing data/chunks.jsonl instead of re-chunking")
    args = ap.parse_args()

    cfg = yaml.safe_load(CFG.read_text())
    chunking = cfg.get("chunking", {})

    # --- Chunk
    if args.skip_chunk and CHUNKS.exists():
        print(f"Loading existing chunks from {CHUNKS}")
        from chaucer_ingest.models import Chunk, ChunkMetadata
        chunks = []
        with open(CHUNKS) as f:
            for line in f:
                o = json.loads(line)
                chunks.append(Chunk(
                    id=o["id"], text=o["text"],
                    metadata=ChunkMetadata(**o["metadata"]),
                ))
    else:
        print("Opening PDF and chunking...")
        doc = fitz.open(PDF)
        anchors = load_anchors(str(ANCHORS))
        chunks = chunk_all(
            doc, anchors,
            target_lines=int(chunking.get("target_verse_lines", 400)),
            max_chars=int(chunking.get("max_chunk_chars", 4500)),
            min_chars=int(chunking.get("min_chunk_chars", 200)),
        )
        CHUNKS.parent.mkdir(parents=True, exist_ok=True)
        with open(CHUNKS, "w") as f:
            for c in chunks:
                f.write(json.dumps({
                    "id": c.id, "text": c.text,
                    "metadata": c.metadata.model_dump(),
                }) + "\n")
    print(f"  {len(chunks)} chunks")

    if args.limit:
        chunks = chunks[: args.limit]
        print(f"  limited to {len(chunks)} for smoke test")

    if args.dry:
        print("--dry: stopping before embeddings.")
        return

    # --- Embed (with cache by text fingerprint)
    cache: dict[str, list[float]] = {}
    if EMB_CACHE.exists():
        with open(EMB_CACHE) as f:
            for line in f:
                o = json.loads(line)
                cache[o["id"] + ":" + o["fp"]] = o["emb"]
        print(f"  embedding cache: {len(cache)} entries")

    todo: list[int] = []
    for i, c in enumerate(chunks):
        key = c.id + ":" + _chunk_fingerprint(c.text)
        if key not in cache:
            todo.append(i)

    print(f"Embedding {len(todo)}/{len(chunks)} chunks via Voyage...")
    if todo:
        emb = embedder_from_env(cfg)
        try:
            # Batch-size 128 inside VoyageEmbedder; build text list in order.
            texts = [chunks[i].text for i in todo]
            vectors = emb.embed_documents(texts)
        finally:
            emb.close()
        # Write to cache
        EMB_CACHE.parent.mkdir(parents=True, exist_ok=True)
        with open(EMB_CACHE, "a") as f:
            for i, vec in zip(todo, vectors):
                c = chunks[i]
                key = c.id + ":" + _chunk_fingerprint(c.text)
                cache[key] = vec
                f.write(json.dumps({
                    "id": c.id,
                    "fp": _chunk_fingerprint(c.text),
                    "emb": vec,
                }) + "\n")

    embeddings = [cache[c.id + ":" + _chunk_fingerprint(c.text)] for c in chunks]
    print(f"  embeddings ready: {len(embeddings)}")

    if args.embed:
        print("--embed: stopping before Cloudflare upload.")
        return

    # --- Upload
    print("Uploading to Cloudflare Vectorize + KV...")
    up = uploader_from_env(cfg)
    try:
        records = chunks_to_vector_records(chunks, embeddings)
        n_vec = up.upsert_vectors(records)
        print(f"  Vectorize: {n_vec} vectors upserted")

        kv_items = chunks_to_kv_items(chunks)
        n_kv = up.kv_bulk_put(kv_items)
        print(f"  KV: {n_kv} items written")
    finally:
        up.close()

    print("Done.")


if __name__ == "__main__":
    main()
