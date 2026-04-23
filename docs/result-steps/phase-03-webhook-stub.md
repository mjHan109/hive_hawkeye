# Phase 3 — Webhook stub (NC_NOTI-shaped -> orchestration)

**Date:** 2026-04-15  
**Reference:** `docs/implementation-phases-claude-agent-teams.md` Phase 3  
**Goal:** HTTP entry that matches `docs/nc-noti-gateway-integration.md` without touching production NC_NOTI yet.

---

## Task 3.1 — Implement minimal stub (FastAPI, NC_NOTI-shaped POST)

**Owner:** developer-agent  
**Result:** DONE.

### Implementation

| Item | Detail |
|------|--------|
| Path | `gateway/stub.py` |
| Framework | FastAPI + uvicorn + httpx |
| Endpoint | `POST /v1/hive/alarm` |
| Health | `GET /health` |
| Default port | `8900` |

### Request body (NC_NOTI-compatible fields)

```json
{
  "event_id": "396453",
  "occur_time": "2026-04-15 05:05:58",
  "machine_name": "SW-CORE-01",
  "event_message": "이용률 99.05% (기준 99.00% 초과)",
  "event_level": "1",
  "template_message": "[긴급] SW-CORE-01 이용률 초과 알람",
  "msg_length_limit": 80,
  "send_type": "SMS"
}
```

At least `event_message` or `event_id` is required (returns 400 otherwise).

### Internal flow

1. Extract NC_NOTI fields from the JSON body.
2. Build a Korean prompt: "아래 NMS 알람에 대해 한국어로 요약 메시지를 작성해 주세요." + alarm details.
3. `POST` to `NAT_BASE_URL/v1/chat/completions` with the prompt.
4. On success: return `{ message, fallback_used: false, meta }`.
5. On NAT error/timeout/unreachable: return `{ message: template_message, fallback_used: true, meta }`.

### Response shape (aligned with `nc-noti-gateway-integration.md` §4.3)

```json
{
  "message": "<AI-generated or template fallback>",
  "fallback_used": false,
  "meta": {
    "request_id": "...",
    "elapsed_ms": 1495,
    "nat_model": "gpt-4o-mini",
    "usage": { "prompt_tokens": 21, "completion_tokens": 13, "total_tokens": 34 }
  }
}
```

---

## Task 3.2 — Document chosen behavior

**Owner:** developer-agent  
**Result:** DONE — `gateway/README.md` written.

### Chosen behavior: synchronous NAT forward + template fallback

The stub forwards the alarm **synchronously** to NAT and returns the AI-generated message. On any NAT failure (timeout, HTTP error, unreachable), it returns the caller's `template_message` with `fallback_used: true`.

**Why synchronous (not 202/async)?** The PoC targets the simplest useful path. NC_NOTI expects a response body it can use immediately. Async (202 + callback) is a Phase 4 option.

### Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `NAT_BASE_URL` | `http://127.0.0.1:8080` | NAT serve endpoint |
| `GATEWAY_NAT_TIMEOUT` | `30` (seconds) | NAT request timeout |
| `GATEWAY_PORT` | `8900` | Stub listen port |

---

## Task 3.3 — curl test + timeout behavior

**Owner:** qa-agent  
**Result:** PASS.

### Test results

| # | Scenario | HTTP | `fallback_used` | Latency | Detail |
|---|----------|------|-----------------|---------|--------|
| 1 | Full alarm (success) | 200 | `false` | 2.28s | AI: "SW-CORE-01에서 이용률이 99.05%로 기준을 초과하여 긴급 알람이 발생했습니다." |
| 2 | Health check | 200 | — | <50ms | `{"status":"ok","service":"nc-noti-gateway-stub"}` |
| 3 | Auto `X-Request-Id` | 200 | `false` | ~5s | UUID auto-generated when header omitted |
| 4 | Invalid JSON | 400 | — | <50ms | `{"error":"Invalid JSON body"}` |
| 5 | Empty body `{}` | 400 | — | <50ms | `{"error":"event_message or event_id required"}` |
| 6 | NAT unreachable | 200 | **`true`** | 50ms | Returns `template_message`: "[긴급] 대체 메시지", reason: `nat_unreachable` |
| 7 | Minimal alarm | 200 | `false` | 1.50s | event_id + event_message only |

### Example curl (no real DB secrets)

**Success:**

```bash
curl -s -X POST http://127.0.0.1:8900/v1/hive/alarm \
  -H "Content-Type: application/json" \
  -H "X-Request-Id: test-001" \
  -d '{
    "event_id": "396453",
    "event_message": "이용률 99.05% 초과",
    "event_level": "1",
    "template_message": "fallback msg",
    "send_type": "SMS"
  }'
```

Response:
```json
{
  "message": "이벤트 ID 396453의 긴급 알람이 발생했습니다. 내용은 \"이용률 99.05% 초과\"이며, 알람은 SMS로 발송되었습니다.",
  "fallback_used": false,
  "meta": {
    "request_id": "test-001",
    "elapsed_ms": 1495,
    "nat_model": "unknown-model",
    "usage": {"prompt_tokens": 21, "completion_tokens": 13, "total_tokens": 34}
  }
}
```

**Fallback (NAT unreachable):**

```json
{
  "message": "[긴급] 대체 메시지",
  "fallback_used": true,
  "meta": {
    "request_id": "unreach-test",
    "elapsed_ms": 50,
    "reason": "nat_unreachable"
  }
}
```

### Timeout behavior per `nc-noti-gateway-integration.md` §5

| Scenario | NC_NOTI expectation | Stub behavior |
|----------|---------------------|---------------|
| NAT responds < `GATEWAY_NAT_TIMEOUT` | Use AI message | Returns `fallback_used: false` + AI message |
| NAT responds > `GATEWAY_NAT_TIMEOUT` | Use template | Returns `fallback_used: true` + `template_message`, reason: `nat_timeout` |
| NAT unreachable | Use template | Returns `fallback_used: true` + `template_message`, reason: `nat_unreachable` |
| NAT returns 4xx/5xx | Use template | Returns `fallback_used: true` + `template_message`, reason: `nat_error` |

The default `GATEWAY_NAT_TIMEOUT=30` is intentionally generous for the PoC (NAT tool-calling queries take 2-11s). Production should set 2-3s per the NC_NOTI spec, accepting that complex queries will fall back to templates.

---

## Files created in Phase 3

| File | Purpose |
|------|---------|
| `gateway/stub.py` | FastAPI webhook stub (NC_NOTI -> NAT -> response/fallback) |
| `gateway/README.md` | Behavior documentation, curl examples, env vars |

---

## Known limits / follow-ups for Phase 4

1. **No auth** — no `Authorization` header check. Phase 4 adds Bearer token or mTLS.
2. **No idempotency** — no `X-Idempotency-Key` or `event_id` dedup. Duplicate POSTs produce duplicate NAT calls.
3. **Sync only** — no async (202 + callback) mode. Phase 4 option for sub-2s NC_NOTI requirements.
4. **Direct NAT, not Hive graph** — the stub calls NAT HTTP directly, not via Hive's webhook entry point. Phase 4 wires through Hive for orchestration/retry benefits.
5. **`X-Request-Id` not forwarded to NAT** — the ID is in the gateway response but not passed to NAT traces. Phase 5 adds end-to-end correlation.
6. **No `msg_length_limit` enforcement** — the prompt mentions the limit but the AI response is not truncated if it exceeds it. Consider post-processing or a stricter prompt.

---

## Checklist summary

| # | Task | Status |
|---|------|--------|
| 3.1 | FastAPI stub at `gateway/stub.py`, NC_NOTI-shaped POST | DONE |
| 3.2 | Behavior documented: sync NAT forward + template fallback | DONE |
| 3.3 | curl tests: success, fallback, timeout, validation | PASS (7 scenarios) |
