# Step 14 — 해석 티어 구조 변경 계획

**날짜:** 2026-04-27  
**목적:** ReAct 루프를 제거하고 "코드가 DB 조회, LLM이 해석"하는 구조로 전환하기 위한 검토·구현 계획

---

## 1. 현재 구조 vs 목표 구조

### 현재 (ReAct)
```
User
  ↓
web-nat-chat
  ├─ [Fast Path 감지] → DB 직접 → 마크다운 → <10ms
  └─ [나머지]         → NAT (LLM) → LLM이 도구 선택 + 결과 정리 → ~2분
```

### 목표 (해석 티어 추가)
```
User
  ↓
web-nat-chat
  ├─ [Fast Path 감지]       → DB 직접 → 마크다운 → <10ms
  ├─ [NMS 쿼리로 판단됨]    → DB 번들 조회(코드) → LLM 해석 → ~1~2분
  └─ [판단 불가 / fallback] → NAT (ReAct) → ~2분 (기존 경로 유지)
```

---

## 2. 해석 티어 동작 방식

### DB 번들 (MVP 기본)

Fast Path 패턴에 걸리지 않는 NMS 쿼리에 대해 3종 데이터를 항상 조회:

| 번들 항목 | 함수 | 기본 파라미터 |
|----------|------|------------|
| 최근 24시간 이력 | `get_recent_critical_alarms` | hours=24, levels=[1,2], limit=10 |
| 장비 타입별 집계 | `count_critical_alarms_by_equipment_type` | — |
| 현재 미복구 알람 | `list_unrecovered_critical_alarms` | — |

총 컨텍스트 예상: ~500~800 토큰 (DB 결과 크기에 따라 변동)

### LLM 프롬프트 구조

```
[시스템 지시 ~50토큰]
당신은 NMS 알람 데이터 해석 보조입니다.
아래 데이터를 참고해 사용자 질문에 한국어로 답하세요.
데이터가 질문과 관련 없으면 "조회 범위 밖"이라고 안내하세요.

[DB 번들 결과 ~500~800토큰]
---이력---
{history_summary}
---집계---
{count_summary}
---미복구---
{unrecovered_summary}

[사용자 질문]
{user_query}
```

**ReAct 시스템 프롬프트(~400토큰)와의 차이:**
- 도구 스키마 없음
- Thought/Action/Observation 형식 없음
- 단일 응답만 요구

---

## 3. 속도 재산정 (현실적 추정)

| 모델 | Prefill 속도 | 총 입력 (~550tok) | 생성 (~150tok) | 예상 E2E |
|------|------------|-----------------|--------------|---------|
| Qwen2.5-1.5B | 8.12 tok/s | ~68초 | ~29초 | **~1분 30초** |
| EXAONE-3.5-2.4B | ~1.5~2 tok/s | ~275~367초 | ~60초 | **~5~7분** |
| Phi-3.5-mini 3.8B | 2.82 tok/s | ~195초 | ~53초 | **~4분** |

> **주의:** ReAct 대비 2회→1회 LLM 호출 + 시스템 프롬프트 400→50토큰 감소.
> 그러나 DB 결과 토큰이 추가되어 prefill이 일부 복귀됨.
> Qwen 기준 2분→1분 30초. EXAONE은 9분→5~7분이나 **ReAct 프로토콜 실패가 없어** 정확도 기대.

---

## 4. 라우터 경계 정의

```
사용자 입력
    ↓
[1단계] Fast Path 패턴 감지?
    YES → Fast Path (DB 직접, <10ms) → 반환
    NO  ↓
[2단계] NMS 쿼리 키워드 있음?
    (알람, 이력, 집계, 장비, 미복구, 이상, 현황 등)
    YES → 해석 티어 (DB 번들 + LLM 해석) → 반환
    NO  ↓
[3단계] NAT fallback (기존 ReAct 경로)
```

**UX 일관성:** "지난 24시간 이력 보여줘"는 Fast Path → 즉시 표.
"지난 24시간 이력 요약해줘"는 해석 티어 → LLM이 한국어 해석.
두 경로의 차이를 UI에서 model 라벨로 구분 (`fast-path` vs `interpret`).

---

## 5. 구현 단계 (Phase)

### Phase 0 — 검증 스파이크 (1일, 구현 전 필수)

**목적:** 아키텍처 가정을 코드 없이 데이터로 검증.

```bash
# nat-traces.jsonl에서 실제 DB 결과 추출
# → 수동으로 "interpret this data" 프롬프트 작성
# → EXAONE / Qwen / Phi 각각에 curl로 전송
# → E2E 시간 측정 + 응답 품질 평가
```

**검증 항목:**
- [ ] EXAONE이 ReAct 없이 한국어 해석을 올바르게 하는가?
- [ ] 실제 prefill 시간이 추정치(~550토큰)와 맞는가?
- [ ] DB 번들 결과 크기가 LLM 컨텍스트 한도 내인가?
- [ ] Qwen이 DB 데이터를 해석하는 품질이 ReAct보다 나은가?

**→ 스파이크 실패 시 계획 전체 재검토. 성공 시 Phase 1 진행.**

---

### Phase 1 — 해석 티어 엔드포인트 구현 (기존 경로 병행 유지)

**신규 파일:** `web_nat_chat/interpret.py`

```python
async def try_interpret_tier(text: str) -> str | None:
    """NMS 키워드 감지 시 DB 번들 조회 + LLM 해석 반환. 실패 시 None."""
    if not _is_nms_query(text):
        return None
    bundle = await _fetch_bundle()          # 3종 DB 조회
    return await _llm_interpret(text, bundle)  # LLM 1회 호출
```

**`app.py` 라우터 순서:**
```python
fp_reply = try_fast_path(text)           # 1순위: Fast Path
if fp_reply: return fp_reply

it_reply = await try_interpret_tier(text) # 2순위: 해석 티어 (신규)
if it_reply: return it_reply

url = _route_nat_url(text)               # 3순위: NAT fallback (기존 유지)
```

**변경 파일:**
- `web_nat_chat/interpret.py` (신규)
- `web_nat_chat/app.py` (라우터 순서 추가)

---

### Phase 2 — 모델 재테스트

Phase 0 스파이크 결과를 바탕으로 해석 티어에서 모델별 E2E 측정.

| 모델 | 테스트 내용 |
|------|-----------|
| Qwen2.5-1.5B | 기준선. 속도 + 해석 품질 |
| EXAONE-3.5-2.4B | ReAct 없이 한국어 해석 재검증 |
| Phi-3.5-mini 3.8B | 한국어 해석 품질 재평가 |

---

### Phase 3 — NAT 경로 평가 및 정리 결정

Phase 2 결과에 따라:
- 해석 티어가 NAT를 완전 대체 가능 → NAT fallback 제거 검토
- 복잡 쿼리(비교 분석, 다단계)는 NAT 유지
- 파인튜닝 여부 결정 (Phase 2 품질 기준)

---

## 6. 잔여 위험

| 위험 | 내용 | 완화 방법 |
|------|------|---------|
| DB 번들 토큰 초과 | 알람 많을 때 결과가 수천 토큰 | limit 엄격 제한 (이력 5건, 집계 10타입) |
| EXAONE 한국어 환각 | ReAct 없어도 DB 결과 무시 가능 | Phase 0 스파이크로 사전 검증 |
| 번들 3종이 질문과 무관 | "장비 99번 이력" 요청 시 번들이 맞지 않음 | LLM에게 "관련 없으면 안내" 지시 추가 |
| Fast Path와 해석 티어 중복 | 동일 쿼리가 두 경로에서 다른 결과 | 라우터 순서 명확히 (Fast Path 우선) |
| NAT fallback 제거 시 회귀 | 복잡 쿼리가 해석 티어에서 답 못할 수 있음 | Phase 3까지 NAT 유지 |

---

## 7. 다음 즉시 행동

1. **Phase 0 스파이크 실행** — nat-traces.jsonl에서 DB 결과 추출 + 수동 프롬프트 테스트
2. 스파이크 결과를 `step-14b-spike-results.md`에 기록
3. 결과 기반으로 Phase 1 구현 착수
