"""Voyage AI embeddings via the REST API.

Uses httpx (already a project dep) rather than the official voyageai
client so the dependency surface stays small. Implements rate-limited
batched calls suitable for the free-tier ~3 RPM limit and handles 429s
with exponential backoff.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Iterable

import httpx


VOYAGE_URL = "https://api.voyageai.com/v1/embeddings"


@dataclass
class VoyageConfig:
    api_key: str
    model: str = "voyage-3-large"
    dimensions: int = 1024
    batch_size: int = 128
    rpm_limit: int = 3
    max_retries: int = 6
    request_timeout_s: float = 60.0


class VoyageEmbedder:
    def __init__(self, cfg: VoyageConfig):
        self.cfg = cfg
        self._min_interval = 60.0 / max(1, cfg.rpm_limit)
        self._last_call = 0.0
        self._client = httpx.Client(
            headers={
                "Authorization": f"Bearer {cfg.api_key}",
                "Content-Type": "application/json",
            },
            timeout=cfg.request_timeout_s,
        )

    def close(self) -> None:
        self._client.close()

    def _post(self, texts: list[str], input_type: str) -> list[list[float]]:
        body = {
            "input": texts,
            "model": self.cfg.model,
            "input_type": input_type,
            "output_dimension": self.cfg.dimensions,
        }
        for attempt in range(self.cfg.max_retries):
            elapsed = time.time() - self._last_call
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_call = time.time()
            try:
                resp = self._client.post(VOYAGE_URL, json=body)
            except httpx.HTTPError as e:
                wait = min(30 * (2 ** attempt), 120)
                print(f"[voyage] network error {e}; backing off {wait}s", flush=True)
                time.sleep(wait)
                continue
            if resp.status_code == 200:
                data = resp.json()
                return [d["embedding"] for d in data["data"]]
            if resp.status_code in (429, 500, 502, 503, 504):
                wait = min(30 * (2 ** attempt), 120)
                print(f"[voyage] {resp.status_code}; backing off {wait}s", flush=True)
                time.sleep(wait)
                continue
            raise RuntimeError(
                f"Voyage error {resp.status_code}: {resp.text[:300]}"
            )
        raise RuntimeError(f"Voyage failed after {self.cfg.max_retries} retries")

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        bs = self.cfg.batch_size
        for i in range(0, len(texts), bs):
            batch = texts[i:i + bs]
            out.extend(self._post(batch, "document"))
        return out

    def embed_query(self, text: str) -> list[float]:
        return self._post([text], "query")[0]


def embedder_from_env(cfg: dict) -> VoyageEmbedder:
    api_key = os.environ.get("VOYAGE_API_KEY", "")
    if not api_key:
        raise RuntimeError("VOYAGE_API_KEY environment variable not set")
    emb_cfg = cfg.get("embeddings", {})
    return VoyageEmbedder(VoyageConfig(
        api_key=api_key,
        model=emb_cfg.get("model", "voyage-3-large"),
        dimensions=int(emb_cfg.get("dimensions", 1024)),
        batch_size=int(emb_cfg.get("batch_size", 128)),
    ))
