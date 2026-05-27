#!/usr/bin/env bash
# install.sh — RAG 의존성 설치 + PDF 색인 실행
#
# 사용법:
#   bash scripts/rag/install.sh
#
# 환경 변수 (필수):
#   OPENAI_API_KEY — 임베딩용

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${PYTHON:-python3}"

echo "=== RAG 의존성 설치 ==="
"$PYTHON" -m pip install -q pypdf openai numpy scikit-learn

echo "=== PDF 색인 (rag_store.json 생성) ==="
if [[ -z "${OPENAI_API_KEY:-}" ]]; then
    echo "오류: OPENAI_API_KEY 환경 변수가 필요합니다."
    echo "  export OPENAI_API_KEY=sk-..."
    exit 1
fi

"$PYTHON" "$REPO/scripts/rag/ingest.py"

echo ""
echo "완료. 이제 NMS 채팅에서 이벤트코드 조회 시 PDF 문서가 참조됩니다."
echo "테스트: python scripts/rag/retrieve.py 'PORT_DOWN 이벤트 조치'"
