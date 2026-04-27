# Step 14c — 해석 티어 구현 및 스파이크 결과

**날짜:** 2026-04-27  
**목적:** Phase 0 스파이크 실행 + Phase 1 `interpret.py` 구현 완료

---

## 1. Phase 0 스파이크 결과

### 1차 스파이크 (컴팩트 번들 설계 전)

| 항목 | 실측 |
|------|------|
| 번들 포맷 | `build_summary_ko()` 마크다운 (이력5건+집계6타입+미복구10건) |
| 번들 크기 | 2,260자 → **실제 1,719 prompt tokens** |
| E2E 소요 | **287초 (4.8분)** |
| ReAct 대비 | ❌ 더 느림 (ReAct 112초) |
| 원인 | 한국어 토큰 밀도: ~1.4자/토큰 (chars/3 가정 오류) |
| LLM 응답 품질 | DB 데이터 기반 해석 가능, 세부 해석 일부 부정확 |

**스파이크 결론:** 번들 압축 없이는 ReAct보다 느림 → 컴팩트 포맷 필수.

### 2차 스파이크 (컴팩트 번들 적용 후)

| 항목 | 실측 |
|------|------|
| 번들 포맷 | 1줄 컴팩트 (이력3건+집계5타입+미복구5건) |
| 번들 크기 | **352자 → 추정 ~250 tokens** |
| 시스템+번들+질문 전체 | **~353 tokens** |
| E2E 소요 | **100.5초 (~1분 40초)** |
| ReAct 대비 | ✅ 10% 빠름 (112초 → 100초) |
| LLM 응답 품질 | 한국어 해석 가능, Qwen 1.5B 한계 존재 |

**확인된 사항:**
- ✅ llama-server 직접 호출 (`NAT_OPENAI_BASE_URL`: 8081) → ReAct 우회 성공
- ✅ Qwen 1.5B가 DB 데이터 기반 한국어 해석 수행
- ✅ 1회 LLM 호출로 처리 (ReAct 2회 → 1회)
- ⚠️ 해석 품질: 단순 요약 가능, 복잡 분석은 아직 제한적

---

## 2. 구현 완료 내용

### 신규: `workflows/web_nat_chat/src/web_nat_chat/interpret.py`

| 함수 | 설명 |
|------|------|
| `_is_nms_query(text)` | `_NMS_KEYWORDS` 포함 여부 감지 |
| `_build_compact_bundle(...)` | 3종 DB 결과 → 컴팩트 1줄 포맷 |
| `_fetch_bundle_compact()` | 동기 DB 조회 (이력3·집계5·미복구5) |
| `_llm_interpret(user_text, bundle)` | llama-server 직접 async POST |
| `try_interpret_tier(text)` | 비동기 진입점. None = NAT fallback |

**컴팩트 번들 포맷 예시:**
```
[이력24h 3건] L2 장195 04-27 10:00 Ping Fault | L1 장3 04-27 09:48 이용률99%초과 | L2 장99 08:05 응답39ms초과
[타입집계] SW_00=33 TMP_00=27 SVR_00=5 WA_01=3 SW_03=2
[미복구 5건] 407415 L2 04-27 10:32 포트다운 | 407420 L2 포트다운 | ...
```

**LLM 호출 구조:**
```
시스템 (~50토큰): "NMS 해석 보조, 한국어 답변, 범위 밖이면 안내"
유저: {compact_bundle}\n\n[질문] {user_text}
→ max_tokens=350, temperature=0
```

### 수정: `workflows/web_nat_chat/src/web_nat_chat/config.py`

`llm_base_url()`, `llm_model_name()` 추가:
- `NAT_OPENAI_BASE_URL` → llama-server 직접 URL (현재 `http://127.0.0.1:8081/v1`)
- `NAT_OPENAI_MODEL` → 모델 alias

### 수정: `workflows/web_nat_chat/src/web_nat_chat/fast_path.py`

`_INTERPRET_KEYWORDS` 추가 — 해석 의도 쿼리는 Fast Path skip:
```python
_INTERPRET_KEYWORDS = frozenset(["요약", "분석", "설명", "이유", "원인", "평가", "어때", "상황"])
```
> **이유:** "지난 24시간 이력 요약해줘"는 `_HOURS_RE` 감지 후 Fast Path가 잡을 수 있음. raw 이력 표 대신 LLM 해석이 적합.

### 수정: `workflows/web_nat_chat/src/web_nat_chat/app.py`

```python
# Fast Path → Interpret Tier → NAT fallback
fp_reply = try_fast_path(last_user_text)
if fp_reply: return fp_reply

it_reply = await try_interpret_tier(last_user_text)  # 신규
if it_reply: return web.json_response({"reply": it_reply, "meta": {"model": "interpret"}})

url = _route_nat_url(last_user_text)  # 기존 유지
```

---

## 3. 라우팅 검증 결과

### Python 직접 호출 (스파이크)

| 입력 | 경로 | 결과 |
|------|------|------|
| `지난 24시간 이내 긴급 알람 이력 표로 보여줘` | Fast Path | ✅ HIT (raw 표) |
| `지난 24시간 알람 상황 요약해줘` | Interpret Tier | ✅ MISS fast-path, NMS 감지 |
| `최근 6시간 알람 분석해줘` | Interpret Tier | ✅ MISS fast-path, NMS 감지 |
| `지난 24시간 타입별 집계` | Interpret Tier | ✅ MISS fast-path, 번들 집계로 처리 |
| `현재 미복구 알람 현황` | Interpret Tier | ✅ NMS 감지 |
| `현재 미복구 알람 어때` | Interpret Tier | ✅ NMS 감지 |

### HTTP E2E 검증 (`curl http://127.0.0.1:8766/api/chat`)

| 입력 | meta.model | elapsed_ms | 결과 |
|------|------------|------------|------|
| `지난 24시간 이내 긴급 알람 이력 표로 보여줘` | fast-path | 22ms | ✅ raw 표 반환 |
| `지난 24시간 알람 상황 요약해줘` | interpret | 42,438ms | ✅ LLM 해석 반환 |
| `현재 미복구 알람 현황 어때` | interpret | 18,627ms | ✅ LLM 해석 반환 |
| `지난 6시간 높음 알람 5건 보여줘` | fast-path | 9ms | ✅ raw 표 반환 |

**서버 로그 확인:**
- `interpret-tier LLM ok: prompt_tokens=381 completion_tokens=105`
- `HTTP Request: POST http://127.0.0.1:8081/v1/chat/completions "HTTP/1.1 200 OK"`
- asyncio `run_in_executor` + aiohttp 경계 정상 동작

---

## 4. 현재 구조

```
User
  ↓
web-nat-chat
  ├─ [Fast Path 감지]          → DB 직접 → 마크다운 → ~7-9ms
  ├─ [해석 의도 / NMS 키워드]   → DB 번들(코드) + LLM 해석(1회) → ~100초
  └─ [판단 불가]               → NAT (ReAct) → ~112초 (기존 유지)
```

---

## 5. 한계 및 다음 단계

| 항목 | 내용 |
|------|------|
| Qwen 1.5B 해석 품질 | 단순 요약 가능, 장비별 분류 혼동 발생 |
| 번들 고정 범위 | 24h 이력·타입집계·미복구만. "장비 99번 이력"은 NAT fallback |
| EXAONE 재검증 미완 | ReAct 없이 해석 품질 재확인 필요 (Phase 2) |
| 스트리밍 미지원 | 100초 침묵 유지. 방안 B(Streaming) 별도 검토 |

**다음:**
- [ ] Phase 2: EXAONE-3.5-2.4B로 interpret tier 재테스트 (품질 비교)
- [x] HTTP E2E 검증 완료 (curl → aiohttp → interpret tier → llama-server)
- [ ] 번들 범위 확장 검토 (장비 ID 기반 필터)
