# Step 31 — Hive 연동

## Scope

NC_NOTI 알람 페이로드를 Hive `nms_alarm_agent` 그래프를 통해 처리하는
새 엔드포인트 `POST /api/v1/hive/alarm` 추가.
기존 `/api/v1/webhook/alarm`(Step 27~30)은 변경하지 않음.

---

## Design

```
POST /api/v1/hive/alarm
  ├─ 번들 빌드 (NC_NOTI payload → bundle)
  ├─ DB 보강 (enrich_bundle_for_webhook — Step 30과 동일)
  ├─ _ensure_hive_session() → 기존 nms_alarm_agent 세션 재사용 또는 신규 생성
  ├─ events.jsonl offset 기록 (새 이벤트만 스캔)
  ├─ POST /api/sessions/{id}/trigger  {"entry_point_id": "default", "input_data": {"user_query": bundle}}
  ├─ _poll_hive_terminal()
  │    ├─ events.jsonl 폴링 (3초 간격, 최대 300초)
  │    ├─ client_input_requested → _pick_auto_reply() → asyncio.create_task(_inject_queen_chat())
  │    └─ worker_completed/failed + worker_id ∈ {respond, error-notify} → return output
  └─ output.summary → message (없으면 generate_alarm_message 폴백)
```

### 세션 관리

| 전역 변수 | 역할 |
|-----------|------|
| `_hive_session_id` | 발견/생성된 세션 ID 캐시 |
| `_hive_exec_lock` | asyncio.Lock — 세션 내 실행 직렬화 |
| `_HIVE_BASE_URL` | `HIVE_BASE_URL` 환경 변수 (기본 `http://127.0.0.1:8787`) |
| `_HIVE_AGENT_PATH` | `HIVE_AGENT_PATH` 환경 변수 (기본 `exports/nms_alarm_agent`) |

### Queen 자동 승인 (Auto-approval)

`nms_alarm_agent` queen은 인터랙티브 모드에서 운영자 승인을 요구한다.
웹훅 자동화를 위해 `_poll_hive_terminal`이 `client_input_requested` 이벤트를
감지하면 `_pick_auto_reply`가 적절한 응답을 선택해 `/api/sessions/{id}/chat`에
비동기 주입(fire-and-forget)한다.

자동 응답 우선순위:
1. "run it"/"run with"/"query" 포함 → 진행 선택
2. "report"/"finish" 포함 → 오류 후 종료 선택
3. "retry" 포함 → 재시도 선택
4. "stop" 미포함 첫 번째 옵션 → fallback 선택

---

## Code Changes

| File | Symbol | Description |
|------|--------|-------------|
| `app.py` | `_HIVE_BASE_URL`, `_HIVE_AGENT_PATH` 등 | Hive 연결 상수 |
| `app.py` | `_hive_session_id`, `_hive_exec_lock` | 세션·잠금 전역 상태 |
| `app.py` | `_ensure_hive_session()` | 세션 발견/생성 |
| `app.py` | `_pick_auto_reply()` | Queen 인터랙티브 응답 선택 로직 |
| `app.py` | `_inject_queen_chat()` | `/chat` 엔드포인트 비동기 주입 |
| `app.py` | `_poll_hive_terminal()` | events.jsonl 폴링 + auto-inject |
| `app.py` | `handle_hive_alarm()` | `POST /api/v1/hive/alarm` 핸들러 |
| `app.py` | `create_app()` | 라우트 등록 추가 |

---

## Fallback 체계

```
Hive 세션 없음        → generate_alarm_message()  {"fallback_used": true, "meta.source": "direct_llm_no_hive"}
trigger HTTP 오류     → generate_alarm_message()  {"fallback_used": true, "meta.source": "direct_llm_trigger_fail"}
  └─ _hive_session_id = None 리셋 (다음 호출 시 재발견)
300초 타임아웃        → generate_alarm_message()  {"fallback_used": true, "meta.source": "direct_llm_hive_timeout"}
output 비어 있음      → generate_alarm_message()  {"fallback_used": true, "meta.source": "direct_llm_empty_output"}
Hive 정상 완료        →                           {"fallback_used": false, "meta.source": "hive"}
```

---

## Verification (2026-05-22)

| Test | Expected | Actual |
|------|----------|--------|
| `POST /api/v1/hive/alarm` 라우트 존재 | HTTP 응답 | ✅ 200 응답 |
| Hive 세션 발견 (`GET /api/sessions`) | 기존 세션 재사용 | ✅ `hive: found existing session` 로그 |
| Hive trigger 성공 | `POST /api/sessions/{id}/trigger` 200 | ✅ `hive/alarm: triggered exec=... session=...` |
| 세션 만료 후 trigger 404 | fallback + 세션 리셋 | ✅ `trigger failed (HTTP 404) — fallback; reset session` |
| fallback → direct LLM | `fallback_used: true`, HTTP 200 | ✅ 648 bytes 응답 |
| OpenAI queen (gpt-4o-mini) 전체 경로 | `fallback_used: false`, `meta.source: "hive"` | ✅ 250 bytes 응답, Hive 경로 정상 완료 |
| nat_chat 60초 타임아웃 → auto-reply 에스컬레이션 | queen → `respond` 완료 | ✅ 3회 타임아웃 후 auto-reply 주입 → `respond` 완료 |

---

## Known Limits

### 환경 제약 (현 테스트 환경)
- **NAT 컨텍스트 오버플로**: EXAONE n_ctx 증가(2048→4096) 후에도 nat_chat MCP 툴이 60초 타임아웃 발생 → queen이 3회 재시도 후 `respond` 노드에서 에러 요약으로 완료
- **nat_chat 60초 타임아웃**: EXAONE CPU 전용 추론 속도(~78s/req)로 인해 60s 타임아웃 빈번 발생; NAT 쿼리 결과 없이 에러 메시지만 반환

### 설계 제약
- **직렬화**: `_hive_exec_lock`으로 세션 내 실행이 직렬화됨 → 동시 요청 시 큐 대기 발생
- **인터랙티브 queen**: auto-approval 인젝션은 queen 응답 내용에 의존 — 새 프롬프트 패턴이 나오면 `_pick_auto_reply` 업데이트 필요
- **메모리 세션**: `_hive_session_id`는 서버 재시작 시 초기화됨 — 다음 요청 시 재발견

### 완전한 NAT 쿼리를 위한 필요 조건
1. NAT llama-server `n_ctx` 증가 완료 (2048→4096) ✅
2. Hive queen LLM OpenAI gpt-4o-mini 전환 완료 ✅
3. EXAONE CPU 추론 속도 개선 또는 GPU 활성화 (`-ngl` > 0) → nat_chat 60s 타임아웃 해결 필요

---

## 응답 형식

```json
{
  "message": "104번서버(10.110.1.104) 서버 이상 발생. 긴급 조치 필요.",
  "fallback_used": false,
  "meta": {
    "source": "hive",
    "execution_id": "session_20260522_...",
    "session_id": "session_20260522_...",
    "byte_length_utf8": 74
  }
}
```

---

## Next Step → Step 32: Webhook eval
