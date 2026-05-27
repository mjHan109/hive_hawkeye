# Step 38 — RAG (Retrieval-Augmented Generation)

## Scope

InfraEye 정의서 PDF 2개를 벡터 DB로 색인해, NMS 알람 분석 시 관련 이벤트코드·조치 방법을 자동으로 컨텍스트에 주입.

---

## 소스 문서

| 파일 | 내용 |
|------|------|
| `InfraEye v2 데이터코드 정의서.pdf` | 장비 데이터 코드 정의 |
| `InfraEye v2.0 이벤트코드 정의서.pdf` | 이벤트코드 / 조치 방법 정의 |

---

## 변경된 파일

| 파일 | 변경 내용 |
|------|-----------|
| `scripts/rag/ingest.py` | 신규 — PDF 파싱 → 청크 분할 → OpenAI 임베딩 → `rag_store.json` |
| `scripts/rag/retrieve.py` | 신규 — cosine 유사도 검색, `get_context()` 함수 |
| `scripts/rag/install.sh` | 신규 — 의존성 설치 + 색인 실행 |
| `workflows/web_nat_chat/src/web_nat_chat/interpret.py` | RAG import (optional), `_llm_interpret()`에 컨텍스트 주입 |

---

## 아키텍처

```
사용자 질의
    ↓
interpret.py
    ├─ _rag_get_context(user_text, top_k=3)
    │      ↓ cosine 유사도 (numpy)
    │   rag_store.json (청크 + 임베딩)
    │      ↓ 관련 청크 top-3 (score ≥ 0.3)
    │   "[참조 문서]\n..." 컨텍스트 문자열
    ↓
LLM 프롬프트:
    [참조 문서]         ← RAG 주입 (있을 때만)
    [Active] ...        ← DB 번들
    [Question] ...      ← 사용자 질의
```

---

## 설치 및 색인

```bash
export OPENAI_API_KEY=sk-...
bash scripts/rag/install.sh
```

또는 단계별:

```bash
pip install pypdf openai numpy scikit-learn  # pypdf만 신규
python scripts/rag/ingest.py                  # rag_store.json 생성
python scripts/rag/retrieve.py "PORT_DOWN 이벤트 조치"  # 검색 테스트
```

---

## 벡터 스토어 설정

| 파라미터 | 값 |
|---------|-----|
| 임베딩 모델 | `text-embedding-3-small` |
| 청크 크기 | 400자 |
| 청크 오버랩 | 80자 |
| 저장 형식 | `scripts/rag/rag_store.json` (JSON + float 배열) |
| 유사도 임계치 | score ≥ 0.3 (미만은 주입 안 함) |

---

## 폴백 동작

- `OPENAI_API_KEY` 없음 → `get_context()` 빈 문자열 반환, LLM 호출 정상 진행
- `rag_store.json` 없음 → 동일
- import 실패 → `_RAG_AVAILABLE = False`, 더미 함수 사용

---

## 제약 및 다음 단계

| 항목 | 상태 |
|------|------|
| `rag_store.json` 미생성 (OPENAI_API_KEY 필요) | 서버 측 `OPENAI_API_KEY` 설정 후 실행 |
| 색인 후 서버 재시작 없이 반영 | `_store_cache` 에 `None` 할당 후 재시작 권장 |
| 한국어 특화 임베딩 | `text-embedding-3-small`은 다국어 지원. 성능 개선 필요 시 `paraphrase-multilingual-MiniLM` 고려 |
| RAG 품질 평가 | eval 시나리오에 이벤트코드 조치 검증 시나리오 추가 권고 |
