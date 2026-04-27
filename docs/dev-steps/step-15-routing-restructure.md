# Step 15 — 라우팅 구조 개선: Fast Path 확장 + Summary Cache

**날짜:** 2026-04-27  
**목적:** SLM이 처리하는 양을 줄이고 구조적으로 빠른 경로를 확장

---

## 1. 문제 진단

이전 구조에서 SLM(EXAONE 2.4B)이 처리하던 것:
- "미복구 알람 현황" → DB 직접 가능한데 interpret tier (~161s)
- "타입별 집계" → NAT ReAct (~112s)
- "알람 요약해줘" → 매 요청마다 fresh LLM 호출 (~161s)

근본 문제: **SLM이 1회 fresh 호출로 처리할 수 없는 속도 요구를 받고 있었음**

---

## 2. 구조 변경

### 이전
```
Fast Path (이력 패턴만) → interpret tier (LLM, 161s) → NAT (112s)
```

### 이후
```
Fast Path (이력 + 미복구 + 타입집계)   → ~3-10ms
Summary Cache (요약/분석/상황 의도)    → <1ms (EXAONE 품질 유지)
Live Interpret (특정 장비 / 캐시 cold) → ~161s (유지)
NAT ReAct fallback                     → ~112s (유지)
```

---

## 3. 구현 내용

### 신규: `interpret_cache.py`

| 항목 | 내용 |
|------|------|
| `_PRECOMPUTE_QUERY` | "지난 24시간 NMS 알람 현황을 종합해서 요약해줘" |
| `get_cached_summary()` | `(result, age_s) \| None` |
| `_refresh_once()` | `_fetch_bundle_compact()` + `_llm_interpret()` 1회 |
| `run_cache_scheduler(ttl)` | 시작 직후 1회 갱신, 이후 TTL마다 반복 |
| TTL 환경변수 | `INTERPRET_CACHE_TTL_SECONDS` (기본 300초) |

### 수정: `fast_path.py`

추가된 패턴:
- `_UNREC_RE`: `미복구|미처리.*알람` → `fetch_unrecovered_markdown()`
- `_TYPE_COUNT_RE`: `타입별\s*(집계|건수|현황)|타입\s*집계` → `fetch_type_count_markdown()`
- 해석 의도 키워드 포함 시 fast path 스킵 (interpret/cache로 fall-through)

### 수정: `app.py`

캐시 서비스 조건 (`_is_cacheable_summary()`):
- NMS 컨텍스트 키워드 포함 (`알람`, `이력`, `장애` 등)
- 요약 의도 키워드 포함 (`요약`, `상황`, `분석`, `어때`, `어떤가`, `평가`)
- 특정 장비 지정 없음 (`장비 N번` 패턴 → 캐시 미사용)

`create_app()`에 `on_startup` / `on_cleanup` 훅 추가 (스케줄러 생명주기 관리)

### 수정: `config.py`

`interpret_cache_ttl()` 추가: `INTERPRET_CACHE_TTL_SECONDS` (기본 300)

---

## 4. 검증 결과

### E2E 라우팅 테스트 (HTTP curl)

| 쿼리 | 이전 | 이후 model | 이후 ms |
|------|------|------------|---------|
| 현재 미복구 알람 현황 | interpret 161s | **fast-path** | **8ms** |
| 타입별 집계 | NAT 112s | **fast-path** | **3ms** |
| 지난 6시간 높음 알람 5건 | fast-path | fast-path | 10ms |
| 알람 상황 어때 | interpret 161s | **interpret-cached** | **0ms** |
| 지난 24시간 알람 요약해줘 | interpret 161s | **interpret-cached** | **0ms** |
| 현재 알람 분석해줘 | interpret 161s | **interpret-cached** | **0ms** |
| 미복구 알람 어때 | interpret 161s | **interpret-cached** | **0ms** |
| 장비 195번 알람 상황 분석해줘 | interpret | **interpret (live)** | ~161s |

**특정 장비 질의는 캐시 미사용 → live interpret 유지** ✅

### 서버 로그 확인
```
cache: 스케줄러 시작 (ttl=300s)
cache: 갱신 완료 (total_rows=13, elapsed_ms=173055)
cache hit: age_s=14 query=알람 상황 어때
fast-path hit(unrec): query=현재 미복구 알람 현황
fast-path hit(type_count): query=타입별 집계
```

---

## 5. 현재 구조 (최종)

```
User
  ↓
web-nat-chat
  ├─ [Fast Path]
  │    이력 패턴 (N시간)    → DB → 마크다운 → ~3-10ms
  │    미복구 현황          → DB → 마크다운 → ~8ms
  │    타입별 집계          → DB → 마크다운 → ~3ms
  │
  ├─ [Summary Cache]
  │    요약/상황/분석 의도  → 캐시 반환 → <1ms (EXAONE 품질)
  │    백그라운드: 5분마다 EXAONE으로 갱신
  │
  ├─ [Live Interpret]
  │    캐시 cold 또는 특정 장비 질의 → DB 번들 + LLM → ~161s
  │
  └─ [NAT ReAct]
       판단 불가 질의 → ~112s
```

---

## 6. 한계 및 다음 단계

| 항목 | 내용 |
|------|------|
| 캐시 범위 | 24h 종합 요약 고정. "지난 6시간 요약"도 24h 캐시 반환 |
| 캐시 워밍업 | 서버 시작 후 ~173s 동안 캐시 cold → live interpret fallback |
| 특정 장비 분석 | live interpret (~161s) 유지. 추가 Fast Path 확장 가능 |
| 스트리밍 | 미지원. live interpret 요청 시 여전히 침묵 161s |

**다음:**
- [ ] 특정 장비 이력 조회 Fast Path 추가 (`장비 N번 이력`)
- [ ] 캐시 이벤트 트리거 (신규 긴급 알람 발생 시 즉시 갱신)
- [ ] 스트리밍 응답 (live interpret 161s 침묵 개선)
