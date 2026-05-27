"""RAG retrieve — 알람 텍스트에서 관련 청크 top-k 반환.

사용법:
  from scripts.rag.retrieve import get_context
  ctx = get_context("PORT_DOWN 이벤트 조치 방법", top_k=3)

또는 직접 실행:
  python scripts/rag/retrieve.py "PORT_DOWN 이벤트"
"""

from __future__ import annotations

import json
import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Optional

import numpy as np

STORE_PATH = Path(__file__).parent / "rag_store.json"
EMBED_MODEL = "text-embedding-3-small"

_store_cache: Optional[dict] = None
_embeddings_cache: Optional[np.ndarray] = None


def _load_store() -> tuple[dict, np.ndarray]:
    global _store_cache, _embeddings_cache
    if _store_cache is None:
        data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
        _store_cache = data
        vecs = np.array([c["embedding"] for c in data["chunks"]], dtype=np.float32)
        # L2 normalize for cosine similarity via dot product
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms = np.where(norms == 0, 1, norms)
        _embeddings_cache = vecs / norms
    return _store_cache, _embeddings_cache


def _embed_query(text: str, api_key: str) -> np.ndarray:
    from openai import OpenAI
    client = OpenAI(api_key=api_key)
    resp = client.embeddings.create(model=EMBED_MODEL, input=[text])
    vec = np.array(resp.data[0].embedding, dtype=np.float32)
    norm = np.linalg.norm(vec)
    return vec / norm if norm > 0 else vec


def get_context(query: str, top_k: int = 3) -> str:
    """Return top-k relevant chunks as formatted context string.

    Returns empty string if store not found or OPENAI_API_KEY missing.
    Never raises — always safe to call.
    """
    if not STORE_PATH.exists():
        return ""
    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        return ""
    try:
        store, embeddings = _load_store()
        q_vec = _embed_query(query, api_key)
        scores = embeddings @ q_vec
        top_idx = np.argsort(scores)[::-1][:top_k]
        chunks = store["chunks"]
        parts = []
        for idx in top_idx:
            score = float(scores[idx])
            if score < 0.3:
                continue
            c = chunks[idx]
            parts.append(f"[{c['source']}]\n{c['text']}")
        if not parts:
            return ""
        return "[참조 문서]\n" + "\n\n".join(parts) + "\n"
    except Exception:
        return ""


def main() -> None:
    if len(sys.argv) < 2:
        print("사용법: python retrieve.py <검색어>")
        sys.exit(1)
    query = " ".join(sys.argv[1:])
    if not STORE_PATH.exists():
        print(f"스토어 없음: {STORE_PATH}\n먼저 ingest.py를 실행하세요.")
        sys.exit(1)
    ctx = get_context(query)
    print(ctx or "(관련 문서 없음)")


if __name__ == "__main__":
    main()
