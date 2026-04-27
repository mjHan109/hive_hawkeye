# Step 11 — 응답 속도 개선 분석

**날짜:** 2026-04-26  
**목적:** Qwen2.5-1.5B 기준 ~2분 E2E 응답 시간을 구조적으로 개선하는 방안 분석

---

## 1. 현재 병목 분석

### 아키텍처

```
User
  ↓  HTTP POST /api/chat
web-nat-chat (8765)  ← Semantic Router (키워드 기반 NAT 선택)
  ↓  HTTP POST /v1/chat/completions
NAT serve (8080/8082/8083)  ← LLM ReAct 루프
  ↓  HTTP  (OpenAI 호환)
llama-server (8081, Qwen2.5-1.5B)  ← 추론
  ↓  SQLAlchemy
DB (NMS)
```

### 실측 시간 분해 (Qwen2.5-1.5B, history.yml, 400토큰 프롬프트)

| 단계 | 시간 | 비고 |
|------|------|------|
| NAT 초기화 / 시스템 프롬프트 prefill | ~49초 | 400 tok ÷ 8.12 tok/s |
| LLM Thought + Action 생성 | ~20~40초 | ReAct 텍스트 생성 |
| DB 쿼리 실행 | < 0.1초 | 무시 가능 |
| LLM Final Answer 생성 | ~30~50초 | 표 + 텍스트 |
| **E2E 합계** | **~2분** | 캐시 miss 기준 |

**핵심 병목: LLM 추론 (98%)** — DB 쿼리 자체는 < 0.1초.

---

## 2. 개선 방안 (구조 변경 기준)

### 방안 A — Fast Path Layer (★★★★★ 최우선 권장)

**아이디어:** 구조화된 쿼리는 LLM을 완전히 건너뛰고 DB를 직접 호출한다.

```
User
  ↓
web-nat-chat
  ├─ [Known Pattern] → Fast Path (regex 파서 + DB 직접 호출 + 표 포맷) → Response (< 1초)
  └─ [Complex/Unknown] → NAT (LLM) → llama-server → DB → Response (~2분)
```

**패턴 예시 (한국어 NER-lite):**

| 사용자 입력 예 | 추출 파라미터 | 호출 함수 |
|--------------|------------|---------|
| "지난 24시간 이내 긴급과 높음 이력" | hours=24, levels=[1,2] | `get_recent_critical_alarms` |
| "최근 6시간 알람 이력 20건" | hours=6, limit=20, levels=[1,2] | `get_recent_critical_alarms` |
| "타입별 집계", "장비별 건수" | — | `count_critical_alarms_by_equipment_type` |
| "현재 미복구 알람" | — | `list_unrecovered_critical_alarms` |

**구현 옵션:**

| 옵션 | 설명 | 장점 | 단점 |
|------|------|------|------|
| **A-1** web-nat-chat에서 nms_alarm_query 직접 import | 네트워크 불필요 | 의존성 결합 증가 |
| **A-2** 경량 FastAPI 서비스 추가 (`/tool/{name}`) | 깔끔한 분리 | 프로세스 하나 추가 |
| **A-3** NAT에 LLM-free 엔드포인트 추가 | NAT 인프라 재사용 | NAT 프레임워크 수정 필요 |

→ **A-2 권장**: `nms_alarm_query` 패키지를 직접 실행하는 경량 FastAPI가 `:8084` 등에서 동작.
web-nat-chat이 패턴 감지 시 `:8084/tool/get_recent_critical_alarms` 먼저 호출,
NAT는 complex fallback 전용.

**기대 효과:** 일반 쿼리(~80%) 응답 2분 → **< 1초**

---

### 방안 B — 스트리밍 출력 (★★★★ 체감 속도)

**아이디어:** LLM이 생성하는 토큰을 기다리지 않고 사용자에게 실시간 전달.

현재: 2분 침묵 → 완성 결과 일괄 표시  
개선: 첫 토큰 ~50초 만에 표시 시작, 이후 계속 스트리밍

**변경 범위:**

| 파일 | 변경 내용 |
|------|---------|
| `web_nat_chat/app.py` | `stream: False` → `True`, SSE/chunked 응답 처리 |
| `web_nat_chat/static/` | EventSource 또는 fetch streaming 처리 |
| `nat serve` YAML | 변경 없음 (NAT 자체 streaming 지원) |

**기대 효과:** 실제 처리 시간 동일, 체감 대기 50초로 단축 (현재 2분 공백 → 실시간 표시)

---

### 방안 C — KV 캐시 Warm-up (★★★ 첫 쿼리 개선)

**현상:** NAT 재시작 직후 첫 쿼리는 항상 시스템 프롬프트 400토큰을 full prefill.
`--cache-prompt` 는 이후 요청에만 캐시 재사용.

**해결:** NAT 기동 스크립트에 더미 warm-up 요청 추가.

```bash
# NAT 기동 후 warm-up (시스템 프롬프트를 캐시에 미리 채움)
sleep 3 && curl -s -X POST http://127.0.0.1:8083/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"ping"}],"stream":false,"max_tokens":1}' \
  > /dev/null &
```

**기대 효과:** 재시작 후 첫 실제 쿼리 ~49초 → ~25초 단축

---

### 방안 D — 시스템 프롬프트 압축 (★★ 소폭 개선)

현재 history.yml 프롬프트 (~400토큰)를 ~200토큰으로 축소 시도.

| 전략 | 예상 절감 |
|------|---------|
| ReAct 예시 Step 1/2 → 간략 포맷 문자열로 대체 | ~100토큰 |
| 불필요한 규칙 제거 | ~50토큰 |
| **합계** | ~150토큰 (~37% 절감) |

**기대 효과:** prefill ~49초 → ~30초 (전체 E2E ~2분 → ~1분 40초)

---

### 방안 E — 결과 캐싱 (★★ 동일 쿼리 반복)

동일한 쿼리가 N분 이내 재요청될 때 LLM/DB 없이 캐시 반환.

```python
# web-nat-chat 내 TTL 캐시 (예: 2분)
from functools import lru_cache
import time
_cache: dict[str, tuple[float, str]] = {}
TTL = 120

def get_cached(key: str) -> str | None:
    if key in _cache:
        ts, val = _cache[key]
        if time.time() - ts < TTL:
            return val
    return None
```

**기대 효과:** 동일 쿼리 반복 시 즉시 응답 (< 0.01초)

---

## 3. 구현 우선순위 및 로드맵

| 우선순위 | 방안 | 예상 공수 | 효과 |
|---------|------|---------|------|
| **1** | **방안 A (Fast Path)** | 1~2일 | 2분 → <1초 (공통 쿼리) |
| **2** | **방안 B (Streaming)** | 0.5~1일 | 체감 대기 50초 |
| **3** | 방안 C (Warm-up) | 30분 | 첫 쿼리 ~25초 개선 |
| **4** | 방안 D (프롬프트 압축) | 1~2시간 | E2E ~20초 개선 |
| **5** | 방안 E (캐싱) | 1~2시간 | 반복 쿼리 즉시 |

---

## 4. Fast Path 상세 설계 (방안 A-2)

### 신규 서비스: `nms_fast_query` (`:8084`)

```
workflows/nms_alarm_query/
  src/nms_alarm_query/
    fast_api.py          ← 신규: FastAPI 앱 (LLM 없음)
  configs/
    fast.yml             ← 신규: 기동 설정 (포트, DB URL 등)
```

### 엔드포인트

```
POST /tool/get_recent_critical_alarms
  Body: {"hours": 24, "event_levels": [1, 2], "limit": 20}
  → {"rows": [...], "summary_ko": "...", "pagination": {...}}

POST /tool/count_critical_alarms_by_equipment_type
  Body: {}
  → {"rows": [...], "summary_ko": "..."}

POST /tool/list_unrecovered_critical_alarms
  Body: {}
  → {"rows": [...], "summary_ko": "..."}
```

### web-nat-chat 패턴 파서

```python
import re

_HISTORY_PATTERNS = [
    # "지난 N시간 이내/동안 이력"
    re.compile(r"지난\s*(\d+)\s*시간"),
    re.compile(r"최근\s*(\d+)\s*시간"),
]
_LEVEL_URGENT   = re.compile(r"긴급")
_LEVEL_HIGH     = re.compile(r"높음")
_LIMIT_PATTERN  = re.compile(r"(\d+)\s*건")

def try_fast_path(text: str) -> dict | None:
    """패턴 감지 시 파라미터 dict 반환, 미감지 시 None."""
    for p in _HISTORY_PATTERNS:
        m = p.search(text)
        if m:
            hours = int(m.group(1))
            levels = []
            if _LEVEL_URGENT.search(text): levels.append(1)
            if _LEVEL_HIGH.search(text):   levels.append(2)
            if not levels: levels = [1, 2]
            limit_m = _LIMIT_PATTERN.search(text)
            limit = int(limit_m.group(1)) if limit_m else 10
            return {"hours": hours, "event_levels": levels, "limit": limit}
    return None
```

### 표 포맷터 (LLM 없이 마크다운 생성)

DB 결과 → 마크다운 표 직접 생성. `nms_alarm_query.nms_db.display` 의 `build_tool_payload` 에 이미 `summary_ko` 가 있으므로 재사용 가능.

---

## 5. 현재 상태 및 다음 단계

**현재:** Qwen2.5-1.5B, E2E ~2분 (확인된 동작, 단 실용성 한계)

**즉시 적용 가능:**
- [ ] 방안 C: NAT 기동 스크립트에 warm-up 추가 (30분)
- [ ] 방안 E: web-nat-chat TTL 캐시 추가 (1~2시간)

**다음 Sprint:**
- [ ] 방안 B: 스트리밍 구현 (반나절)
- [ ] 방안 A: Fast Path 서비스 구현 (1~2일)
