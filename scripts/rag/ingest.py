"""RAG ingest — PDF 2개를 파싱해 청크 분할 후 OpenAI 임베딩으로 rag_store.json 생성.

사용법:
  python scripts/rag/ingest.py              # 기본 (REPO 루트 PDF 2개)
  python scripts/rag/ingest.py --force      # 기존 스토어 무시하고 재생성

환경 변수:
  OPENAI_API_KEY  — 필수
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
STORE_PATH = Path(__file__).parent / "rag_store.json"

PDF_SOURCES = [
    REPO / "InfraEye v2 데이터코드 정의서.pdf",
    REPO / "InfraEye v2.0 이벤트코드 정의서.pdf",
]

CHUNK_SIZE = 400      # chars per chunk
CHUNK_OVERLAP = 80    # overlap between chunks
EMBED_MODEL = "text-embedding-3-small"
EMBED_BATCH = 20      # OpenAI batch size


def _extract_text(pdf_path: Path) -> str:
    """Extract all text from PDF using pypdf."""
    from pypdf import PdfReader
    reader = PdfReader(str(pdf_path))
    pages = []
    for page in reader.pages:
        text = page.extract_text() or ""
        pages.append(text)
    return "\n".join(pages)


def _split_chunks(text: str, source: str) -> list[dict]:
    """Split text into overlapping chunks."""
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    chunks = []
    start = 0
    while start < len(text):
        end = start + CHUNK_SIZE
        chunk = text[start:end].strip()
        if len(chunk) > 30:
            chunks.append({"text": chunk, "source": source, "start": start})
        start += CHUNK_SIZE - CHUNK_OVERLAP
    return chunks


def _embed_chunks(chunks: list[dict], api_key: str) -> list[dict]:
    """Add 'embedding' field to each chunk via OpenAI API."""
    from openai import OpenAI
    client = OpenAI(api_key=api_key)
    texts = [c["text"] for c in chunks]

    all_embeddings: list[list[float]] = []
    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i : i + EMBED_BATCH]
        resp = client.embeddings.create(model=EMBED_MODEL, input=batch)
        all_embeddings.extend([item.embedding for item in resp.data])
        print(f"  임베딩 {i + len(batch)}/{len(texts)} 완료", end="\r")
        if i + EMBED_BATCH < len(texts):
            time.sleep(0.3)

    print()
    for chunk, emb in zip(chunks, all_embeddings):
        chunk["embedding"] = emb
    return chunks


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="Rebuild store even if it exists")
    args = parser.parse_args()

    if STORE_PATH.exists() and not args.force:
        print(f"스토어가 이미 존재합니다: {STORE_PATH}")
        print("재생성하려면 --force 옵션을 사용하세요.")
        sys.exit(0)

    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        print("오류: OPENAI_API_KEY 환경 변수가 필요합니다.")
        sys.exit(1)

    all_chunks: list[dict] = []
    for pdf_path in PDF_SOURCES:
        if not pdf_path.exists():
            print(f"경고: PDF 없음 — {pdf_path}, 건너뜀")
            continue
        print(f"PDF 파싱: {pdf_path.name}")
        text = _extract_text(pdf_path)
        chunks = _split_chunks(text, pdf_path.name)
        print(f"  청크 수: {len(chunks)}")
        all_chunks.extend(chunks)

    if not all_chunks:
        print("오류: 처리할 PDF 없음.")
        sys.exit(1)

    print(f"\n총 {len(all_chunks)}개 청크 임베딩 중 (모델: {EMBED_MODEL})...")
    all_chunks = _embed_chunks(all_chunks, api_key)

    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    store = {
        "model": EMBED_MODEL,
        "chunk_size": CHUNK_SIZE,
        "chunk_overlap": CHUNK_OVERLAP,
        "chunks": all_chunks,
    }
    STORE_PATH.write_text(json.dumps(store, ensure_ascii=False), encoding="utf-8")
    print(f"\nRAG 스토어 저장 완료: {STORE_PATH}")
    print(f"총 {len(all_chunks)}개 청크, 모델: {EMBED_MODEL}")


if __name__ == "__main__":
    main()
