# Step 12 — Fast Path 구현 (Phase 1)

**날짜:** 2026-04-27  
**목적:** "지난/최근 N시간 이력" 패턴 쿼리를 LLM 없이 직접 DB 처리, E2E 응답 <10ms (warm)

---

## 1. 구현 범위

| 항목 | 내용 |
|------|------|
| 대상 패턴 | `지난 N시간 이내/동안 이력`, `최근 N시간 이력` |
| 처리 경로 | 패턴 감지 → DB 직접 호출 → 마크다운 반환 (LLM 우회) |
| fall-through | 패턴 미감지 · count 키워드 포함 · DB 오류 → 기존 NAT(LLM) 경로 |

---

## 2. 변경 파일

### 신규: `workflows/web_nat_chat/src/web_nat_chat/fast_path.py`

**역할:** 패턴 파서 + 직접 DB 호출 + 마크다운 생성

| 함수 | 설명 |
|------|------|
| `parse_history_query(text)` | 한국어 정규식으로 hours / event_levels / limit 추출. 미감지 시 None |
| `fetch_history_markdown(hours, event_levels, limit)` | `run_query()` → `build_summary_ko()` → 마크다운 문자열 |
| `try_fast_path(text)` | 위 두 함수를 래핑. 예외 포함 모든 실패 시 None 반환 |

**패턴 규칙:**

```
_HOURS_RE  = r"(?:지난|최근)\s*(\d+)\s*시간"
_LEVEL_URGENT = r"긴급"   → event_levels=[1]
_LEVEL_HIGH   = r"높음"   → event_levels=[2]
(없으면 default [1, 2])
_LIMIT_RE  = r"(\d+)\s*건"  → limit=N (없으면 10)
count 키워드 포함 시 skip → NAT count 경로 유지
```

### 수정: `workflows/web_nat_chat/src/web_nat_chat/app.py`

`handle_chat()` 내 fast path 분기 추가 (NAT 호출 전):

```python
fp_t0 = time.perf_counter()
fp_reply = try_fast_path(last_user_text)
if fp_reply is not None:
    fp_ms = round((time.perf_counter() - fp_t0) * 1000)
    return web.json_response({"reply": fp_reply, "meta": {"elapsed_ms": fp_ms, "model": "fast-path"}})
# 이하 기존 NAT 경로 그대로
```

### 수정: `workflows/nms_alarm_query/src/nms_alarm_query/nms_db/session.py`

`get_engine()` engine 캐시 추가 (프로세스당 1회 생성):

```python
_engine: Engine | None = None

def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_engine(url, pool_pre_ping=True)
    return _engine
```

---

## 3. 실측 성능

| 구분 | 소요 시간 | 비고 |
|------|---------|------|
| **Fast Path (cold, 첫 요청)** | **~2.9초** | TCP 연결 + engine 초기화 1회 |
| **Fast Path (warm, 이후)** | **7~9ms** | connection pool 재사용 |
| LLM 경로 (Qwen2.5-1.5B) | ~2분 | 비교 기준 |
| **개선 배율 (warm 기준)** | **~13,000×** | |

> **Cold start**: 서버 기동 후 fast path 첫 요청만 느림. 이후 모든 요청 10ms 이내.
> NAT 경로와 병행 운영 중이면 사실상 warm 상태 유지.

---

## 4. 패턴 감지 검증

| 입력 | 결과 | 파라미터 |
|------|------|---------|
| `지난 24시간 이내 긴급과 높음 등급 알람 이력을 표로 보여줘` | ✅ HIT | hours=24, levels=[1,2], limit=10 |
| `최근 6시간 알람 이력 20건` | ✅ HIT | hours=6, levels=[1,2], limit=20 |
| `지난 12시간 긴급 이력` | ✅ HIT | hours=12, levels=[1], limit=10 |
| `최근 3시간 높음 이력 50건` | ✅ HIT | hours=3, levels=[2], limit=50 |
| `지난 24시간 타입별 집계` | ✅ miss | count 키워드 → NAT count |
| `지난 24시간 장비별 건수` | ✅ miss | count 키워드 → NAT count |
| `현재 미복구 알람` | ✅ miss | 패턴 없음 → NAT minimal |
| `이력 조회` | ✅ miss | hours 없음 → NAT history |

---

## 5. 출력 샘플 (실 DB 데이터)

```
1. **[407505]** 2026-04-27 08:05:10  
   · 장비: `99`  · 위치: —  · 레벨: **2**  
   · 구간응답시간 이벤트:...

2. **[407482]** 2026-04-27 07:40:03  
   · 장비: `139`  · 위치: —  · 레벨: **2**  
   · 서비스 포트 다운 이벤트 발생
...
```

→ LLM이 생성하던 것과 동일한 `build_summary_ko()` 출력. UI 변경 없음.

---

## 6. 아키텍처 (변경 후)

```
User
  ↓  HTTP POST /api/chat
web-nat-chat (8765)
  ├─ [Fast Path 감지] → DB 직접 호출 → 마크다운 → <10ms 응답
  ├─ [집계 키워드]   → NAT count (8082) → LLM (~2분)
  ├─ [이력 키워드]   → NAT history (8083) → LLM (~2분)
  └─ [기타]          → NAT minimal (8080) → LLM (~2분)
```

---

## 7. 한계 및 다음 단계

| 한계 | 내용 |
|------|------|
| Cold start 2.9s | 서버 기동 직후 첫 fast path 요청만 느림. warm-up 요청으로 제거 가능 |
| 패턴 커버리지 | 현재 history 쿼리만. count/unrecovered는 LLM 경로 유지 |
| 복잡 조건 | "이번 주", "오전에 발생한", "장비 X의 이력" 등은 LLM 필요 |

**다음:**
- [ ] 방안 B: 스트리밍 (LLM 경로 체감 속도 개선)
- [ ] warm-up 요청으로 cold start 제거
- [ ] count/unrecovered 패턴 fast path 확장 검토
