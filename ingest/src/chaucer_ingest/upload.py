"""Upload chunks + embeddings to Cloudflare Vectorize and KV.

Uses the Cloudflare REST API directly (httpx). Requires:
  - CLOUDFLARE_API_TOKEN: token with Vectorize:Edit + KV:Edit permissions
  - CLOUDFLARE_ACCOUNT_ID: from config.yaml or env
  - cloudflare.vectorize_index in config.yaml
  - cloudflare.kv_namespace_id in config.yaml (after `wrangler kv namespace create`)

Vectorize takes vectors as NDJSON. KV takes a JSON array of {key,value}
in a single bulk write.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Iterable

import httpx

from .models import Chunk


CF_BASE = "https://api.cloudflare.com/client/v4"


@dataclass
class CFConfig:
    api_token: str
    account_id: str
    vectorize_index: str
    kv_namespace_id: str
    request_timeout_s: float = 60.0


class CloudflareUploader:
    def __init__(self, cfg: CFConfig):
        self.cfg = cfg
        self._client = httpx.Client(
            headers={
                "Authorization": f"Bearer {cfg.api_token}",
                "Content-Type": "application/json",
            },
            timeout=cfg.request_timeout_s,
        )

    def close(self) -> None:
        self._client.close()

    # --- Vectorize ----------------------------------------------------------

    def upsert_vectors(
        self,
        records: list[tuple[str, list[float], dict]],
        batch_size: int = 1000,
    ) -> int:
        """Upsert (id, embedding, metadata) tuples to Vectorize.

        Vectorize accepts NDJSON via the upsert endpoint with the
        Content-Type: application/x-ndjson header. Returns total upserted.
        """
        url = (f"{CF_BASE}/accounts/{self.cfg.account_id}"
               f"/vectorize/v2/indexes/{self.cfg.vectorize_index}/upsert")
        total = 0
        for i in range(0, len(records), batch_size):
            batch = records[i:i + batch_size]
            ndjson = "\n".join(json.dumps({
                "id": rid,
                "values": vec,
                "metadata": _coerce_metadata_for_vectorize(md),
            }) for rid, vec, md in batch)
            for attempt in range(5):
                resp = self._client.post(
                    url, content=ndjson,
                    headers={
                        "Authorization": f"Bearer {self.cfg.api_token}",
                        "Content-Type": "application/x-ndjson",
                    },
                )
                if resp.status_code == 200:
                    total += len(batch)
                    break
                if resp.status_code in (429, 500, 502, 503, 504):
                    wait = min(15 * (2 ** attempt), 120)
                    print(f"[vectorize] {resp.status_code}; backing off {wait}s", flush=True)
                    time.sleep(wait)
                    continue
                raise RuntimeError(
                    f"Vectorize upsert failed {resp.status_code}: {resp.text[:300]}"
                )
            else:
                raise RuntimeError("Vectorize upsert failed after retries")
            print(f"[vectorize] upserted batch {i//batch_size + 1} "
                  f"({i + len(batch)}/{len(records)})", flush=True)
        return total

    # --- KV bulk write ------------------------------------------------------

    def kv_bulk_put(
        self,
        items: list[tuple[str, str]],
        batch_size: int = 1000,
    ) -> int:
        """Bulk write (key, value) pairs into the configured KV namespace.

        Cloudflare's KV bulk endpoint rejects requests containing the same
        key twice, so we deduplicate on input (last value wins).
        """
        seen: dict[str, str] = {}
        for k, v in items:
            seen[k] = v
        items = list(seen.items())
        url = (f"{CF_BASE}/accounts/{self.cfg.account_id}"
               f"/storage/kv/namespaces/{self.cfg.kv_namespace_id}/bulk")
        total = 0
        for i in range(0, len(items), batch_size):
            batch = items[i:i + batch_size]
            payload = [{"key": k, "value": v} for k, v in batch]
            for attempt in range(5):
                resp = self._client.put(url, json=payload)
                if resp.status_code == 200:
                    total += len(batch)
                    break
                if resp.status_code in (429, 500, 502, 503, 504):
                    wait = min(15 * (2 ** attempt), 120)
                    print(f"[kv] {resp.status_code}; backing off {wait}s", flush=True)
                    time.sleep(wait)
                    continue
                raise RuntimeError(
                    f"KV bulk put failed {resp.status_code}: {resp.text[:300]}"
                )
            else:
                raise RuntimeError("KV bulk put failed after retries")
            print(f"[kv] put batch {i//batch_size + 1} "
                  f"({i + len(batch)}/{len(items)})", flush=True)
        return total


def _coerce_metadata_for_vectorize(md: dict) -> dict:
    """Vectorize metadata fields must be primitive scalars (str/int/float/bool).
    Empty strings are dropped to keep the index small."""
    out: dict = {}
    for k, v in md.items():
        if v == "" or v is None:
            continue
        if isinstance(v, (str, int, float, bool)):
            out[k] = v
    return out


def chunks_to_vector_records(
    chunks: list[Chunk], embeddings: list[list[float]]
) -> list[tuple[str, list[float], dict]]:
    if len(chunks) != len(embeddings):
        raise ValueError("chunks and embeddings length mismatch")
    return [
        (c.id, emb, c.metadata.model_dump())
        for c, emb in zip(chunks, embeddings)
    ]


def chunks_to_kv_items(chunks: list[Chunk]) -> list[tuple[str, str]]:
    """KV stores chunk text under the chunk id, encoded as JSON for
    compatibility with the Workers server's expectations (text + metadata)."""
    return [
        (c.id, json.dumps({
            "text": c.text,
            "metadata": c.metadata.model_dump(),
        }))
        for c in chunks
    ]


def uploader_from_env(cfg: dict) -> CloudflareUploader:
    api_token = os.environ.get("CLOUDFLARE_API_TOKEN", "")
    if not api_token:
        raise RuntimeError("CLOUDFLARE_API_TOKEN environment variable not set")
    cf = cfg.get("cloudflare", {})
    account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "") or cf.get("account_id", "")
    if not account_id:
        raise RuntimeError("CLOUDFLARE_ACCOUNT_ID not set (env or config.yaml)")
    index = cf.get("vectorize_index", "chaucer")
    kv_id = cf.get("kv_namespace_id", "")
    if not kv_id:
        raise RuntimeError(
            "cloudflare.kv_namespace_id is empty in config.yaml — "
            "create the KV namespace with `wrangler kv namespace create chaucer-chunk-text` "
            "and paste the id into config.yaml"
        )
    return CloudflareUploader(CFConfig(
        api_token=api_token,
        account_id=account_id,
        vectorize_index=index,
        kv_namespace_id=kv_id,
    ))
