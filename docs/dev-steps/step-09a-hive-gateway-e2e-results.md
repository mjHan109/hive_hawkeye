# Step 09a — `hive_gateway.py` E2E 검증 결과

**날짜:** 2026-04-24  
**참조:** `docs/dev-steps/step-09-validation-and-improvements.md` 항목 2

---

## 환경

| 항목 | 상태 |
|------|------|
| `hive_gateway.py` 포트 | `:8901` — 이미 실행 중 |
| NAT serve 포트 | `:8080` — `configs/config.yml` (15툴) |
| NAT LLM 백엔드 | `http://127.0.0.1:8081/v1` (llama-server CPU, hermes-pro) |
| Hive 오케스트레이션 LLM | `gpt-4o-mini` (`~/.hive/configuration.json`) |
| `OPENAI_API_KEY` | 설정됨 (Hive 오케스트레이션용) |

---

## 검증 결과

### `/health` — PASS

```json
{ "status": "ok", "service": "nc-noti-hive-gateway", "version": "0.2.0", "agent_loaded": true }
```

### `/v1/chat/completions` — 구조적 PASS, LLM 성능으로 fallback

```
입력: "미복구 긴급 알람 몇 건이야?"
총 소요: 206,726ms (206초)
```

**Hive 그래프 실행 경로 (hive_steps):**

| 노드 | 소요 시간 | 상태 | 호출 툴 | LLM | judge |
|------|-----------|------|---------|-----|-------|
| intake | 6,312ms | completed | — | gpt-4o-mini | ACCEPT |
| nat-query | 187,415ms | running | `nat_chat`, `escalate` | gpt-4o-mini | — |

**결과:** `"Hive 처리 실패: Execution cancelled"`

### `/v1/hive/alarm` — 동일 원인으로 fallback

```json
{ "message": "[긴급] SW-CORE-01 알람", "fallback_used": true,
  "meta": { "reason": "hive_error", "detail": "Execution cancelled" } }
```

---

## 구조 검증 결과 (PASS)

| 검증 항목 | 결과 |
|-----------|------|
| `NmsAlarmAgent.validate()` | `valid: true, errors: []` |
| 에이전트 노드 로드 | `['intake', 'nat-query', 'respond', 'error-notify']` |
| `agent_loaded: true` (런타임 초기화) | ✅ |
| Hive 그래프 실행: `intake` 노드 완료 | ✅ 6.3초 |
| MCP 브릿지 연결 + `nat_chat` 툴 디스커버리 | ✅ |
| `nat_chat` 호출 → NAT으로 HTTP 전달 | ✅ |
| 실패 시 `escalate` → `fallback_used: true` | ✅ (폴백 경로 동작) |

---

## 실패 원인 분석

**경로:** `hive_gateway.py` → Hive graph → `nat_chat` MCP tool → NAT (`/v1/chat/completions`) → llama-server(CPU)

**근본 원인:** NAT serve가 CPU llama-server(hermes-pro)를 LLM 백엔드로 사용 중.
- CPU 처리 속도: ~4 tok/s
- NAT config.yml 시스템 프롬프트: ~4,364 토큰 → 첫 응답까지 ~18분
- MCP 브릿지 기본 타임아웃: 120초
- → `nat_chat` → `RuntimeError("NAT request timed out after 120.0s")`
- → `nat-query` 노드 LLM이 `escalate` 호출
- → 그래프 실행 취소 (Execution cancelled)

이는 Step 07a에서 결론 내린 **"CPU 단독 운영 비현실적"** 과 동일한 제약.

---

## 재테스트 조건 (PASS를 위해 필요)

| 조건 | 방법 |
|------|------|
| OpenAI API 사용 | NAT serve 재시작: `unset NAT_OPENAI_BASE_URL && nat serve ...` |
| 협소 태스크 config | `nat serve --config_file configs/query.yml` (1,266 토큰) |
| GPU 환경 | `llama-server -ngl 99 ...` (35–50 tok/s) |
| MCP timeout 연장 | `NAT_TIMEOUT=300` 환경 변수 (임시 방편, GPU 없이는 의미 없음) |

**권장:** OpenAI API (`NAT_OPENAI_BASE_URL` 미설정)로 NAT serve 재시작 후 재검증.

---

## 알려진 한계

- `hive run` MCP 버그(Phase 2에서 확인)는 `hive_gateway.py` 경로(`create_agent_runtime`)에서는 **재현되지 않음** — `nat_chat` 툴이 정상 디스커버리됨
- `nat-query` 노드에서 `escalate` 호출 후 `error-notify` 노드로 라우팅되지 않고 "Execution cancelled"로 처리됨 — 오류 경로(error-notify) 미검증

---

## 다음 단계

- NAT serve를 OpenAI 백엔드로 재시작 후 완전한 E2E (PASS 기준: `fallback_used: false`, `hive_path: "intake → nat-query → respond"`)
- `error-notify` 노드 경로 별도 검증 (NAT 고의 장애 시나리오)
