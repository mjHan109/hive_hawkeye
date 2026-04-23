# Phase 5 — Hardening & observability

**Date:** 2026-04-15  
**Reference:** `docs/implementation-phases-claude-agent-teams.md` Phase 5  
**Goal:** Failure modes covered; correlation IDs; no PII in logs.

---

## Task 5.1 — Failure mode matrix

**Owner:** qa-agent  
**Result:** DONE — 7 scenarios tested and documented.

### Gateway (`POST /v1/hive/alarm`)

| Scenario | HTTP | `fallback_used` | `meta.reason` | User-visible message | Latency |
|----------|------|-----------------|---------------|----------------------|---------|
| NAT responds normally | 200 | `false` | — | AI-generated Korean alarm summary | 1.5–6s |
| NAT timeout (exceeds `GATEWAY_NAT_TIMEOUT`) | 200 | `true` | `nat_timeout` | Caller's `template_message` | ~timeout |
| NAT unreachable (connection refused) | 200 | `true` | `nat_unreachable` | Caller's `template_message` | ~50ms |
| NAT returns 4xx/5xx (LLM API key invalid, quota) | 200 | `true` | `nat_error` | Caller's `template_message` | <1s |
| NAT returns empty AI content | 200 | `true` | `nat_empty_response` | Caller's `template_message` | ~NAT latency |
| NAT response missing `choices` | 200 | `true` | `nat_parse_error` | Caller's `template_message` | ~NAT latency |
| No `template_message` in request (caller omitted) | 200 | `false` | — | AI message (fallback would be empty string) | normal |
| Invalid JSON body | 400 | — | — | `{"error": "Invalid JSON body"}` | <50ms |
| Missing auth token | 401 | — | — | `{"error": "Authorization header required"}` | <50ms |
| Wrong auth token | 401 | — | — | `{"error": "Invalid token"}` | <50ms |

**Key design decision:** The gateway always returns HTTP 200 for valid alarm requests, even on NAT failure. The `fallback_used` flag tells the caller whether the AI path succeeded. This prevents the C++ side from needing complex HTTP error handling — just check `fallback_used`.

### `web_nat_chat` (browser → NAT)

| Scenario | HTTP to browser | User-visible | Detail |
|----------|----------------|--------------|--------|
| NAT responds normally | 200 | Korean reply + meta (model, latency, tokens) | Normal |
| NAT returns 4xx/5xx | 502 | Korean error message + hint (e.g. "API 키 확인") | `_upstream_error_detail_and_hint()` parses upstream error |
| NAT unreachable | 503 | "NAT 서버에 연결할 수 없습니다. nat serve가 떠 있는지 확인하세요." | Connection error |
| NAT response parse error | 502 | "NAT 응답을 채팅 형식으로 읽을 수 없습니다." + detail | Missing choices/content |
| Empty NAT response body | 502 | Parse error (no `choices[0]`) | Caught by parse handler |

**Error logging:** `web_nat_chat` writes errors to `logs/web_nat_chat_errors/YYYY-MM-DD/errors.jsonl` (one JSON line per error: kind, url, detail, no secrets).

### Hive agent (`hive shell`)

| Scenario | Hive behavior | User-visible |
|----------|--------------|--------------|
| NAT responds normally | `nat-query` node completes → `respond` formats answer | Korean alarm summary |
| NAT unreachable | `nat_chat` tool raises `RuntimeError` → `error-notify` node | "NAT 서비스에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요." |
| NAT timeout | `nat_chat` tool raises `RuntimeError` → `error-notify` node | Timeout error message |
| NAT error | `nat_chat` tool raises `RuntimeError` → `error-notify` node | HTTP status + excerpt |

### DB down (NMS_DATABASE_URL unreachable)

When the NMS database is unreachable, NAT's tool execution fails internally (SQLAlchemy connection error). The `react_agent` catches the tool error and returns it in the assistant message (e.g. "DB 연결 실패" or Oracle/MySQL error). This propagates through all paths:
- **Gateway:** AI message contains the error text → C++ can inspect or use template fallback
- **web_nat_chat:** Shows the error in the chat bubble
- **Hive:** `nat_chat` returns the error text → `respond` node presents it

**No raw DB credentials appear in the error** — SQLAlchemy masks the password in connection errors.

---

## Task 5.2 — Correlation: `X-Request-Id` end-to-end

**Owner:** developer-agent  
**Result:** DONE.

### Correlation chain

```
NC_NOTI (C++)              Gateway                   NAT serve
─────────────             ─────────                 ──────────
X-Request-Id: abc-123 ──→ request_id = abc-123
                          meta.request_id = abc-123
                          X-Request-Id header ────→  uvicorn access log
                          ← X-Request-Id: abc-123    workflow_run_id (own)
                                                     workflow_trace_id (own)
```

| Hop | ID available | How to find |
|-----|-------------|-------------|
| NC_NOTI → Gateway | `X-Request-Id` header | Gateway log: `POST /v1/hive/alarm` |
| Gateway response | `X-Request-Id` response header + `meta.request_id` | Caller reads header or body |
| Gateway → NAT | `X-Request-Id` forwarded as HTTP header | NAT uvicorn access log |
| NAT internal | `workflow_run_id` / `workflow_trace_id` | `nat-traces.jsonl` |
| Hive (when used) | Hive `run_id` per agent execution | `~/.hive/agents/nms_alarm_agent/` |

### Cross-system matching

To trace a request end-to-end:
1. Find `X-Request-Id` in gateway log (timestamp + request ID)
2. Match timestamp in NAT uvicorn access log (same `X-Request-Id` header)
3. Match timestamp in `nat-traces.jsonl` → find `workflow_run_id`

**Limitation:** NAT's trace system (`nat-traces.jsonl`) does not natively capture the `X-Request-Id` HTTP header in trace metadata. This would require modifying the `nvidia-nat` framework's FastAPI middleware, which is out of scope. The header IS visible in NAT's uvicorn access log.

### Code change

`gateway/stub.py`: added `nat_headers = {"X-Request-Id": request_id}` forwarded on the NAT POST request.

---

## Task 5.3 — Architecture compliance re-audit

**Owner:** qa-agent  
**Result:** PASS — all 5 checks pass.

| # | Check | Result | Evidence |
|---|-------|--------|----------|
| 1 | `web_nat_chat/` has no Hive/gateway references in Python source | PASS | `8787`, `hive`, `gateway`, `stub` — zero matches in `.py` files. README mentions "does not call Hive" (correct boundary declaration). |
| 2 | `gateway/stub.py` has no browser-facing surface | PASS | No HTML, no CORS, no static files, no `fetch()`/`XMLHttpRequest`. Only `POST /v1/hive/alarm` + `GET /health`. |
| 3 | No new `workflows/` files reference Hive port 8787 | PASS | All `8787`/`Hive` mentions are in README markdown (documentation), not in any `.py` source. |
| 4 | `gateway/stub.py` does not import Hive framework | PASS | Imports: `json`, `logging`, `os`, `time`, `uuid`, `httpx`, `fastapi`. No `hive/core/` or framework references. Only outbound call: `NAT_BASE_URL`. |
| 5 | `integrations/nat_mcp/` labeled as Hive-side (ops only) | PASS | Header: "exposes NAT as an MCP tool for Hive". Transport: stdio (no public TCP port). No browser endpoint. |

**Architecture still holds:**
- **User chat** → `web_nat_chat` → NAT only (port 8080)
- **Ops/C++ webhook** → `gateway/stub.py` → NAT (port 8080), no Hive import
- **Hive orchestration** → `hive shell` / `hive run` → MCP bridge → NAT
- **No user-facing code touches Hive (8787)**

---

## No-PII-in-logs audit

| Component | Log location | Secrets present | Detail |
|-----------|-------------|-----------------|--------|
| Gateway | stdout / nohup file | **No** | Logs: NAT URL (no API key), HTTP status, request path. No DB URL, no token value. |
| `web_nat_chat` | stdout + `logs/web_nat_chat_errors/` | **No** | Error JSONL: kind, url, detail (NAT error text). No credentials. |
| NAT | `nat-traces.jsonl` | **No** | Traces: workflow IDs, tool names, LLM call metadata. DB URL not logged. |
| Hive | `~/.hive/agents/nms_alarm_agent/` | **No** | Checkpoints: node states, tool call args (alarm queries, not credentials). |

**Note:** `GATEWAY_AUTH_TOKEN` value is never logged. The startup log shows "auth enabled" / "auth DISABLED" — not the token itself.

---

## Files changed in Phase 5

| File | Change |
|------|--------|
| `gateway/stub.py` | `X-Request-Id` forwarded to NAT as HTTP header |

---

## Known limits (all phases complete)

1. **NAT latency (1.5–11s)** vs NC_NOTI's 2–3s expectation — async mode or pre-rendering needed for production.
2. **`hive run` MCP loading** — agent-level `mcp_servers.json` not picked up; `hive shell` works. Framework issue.
3. **No mTLS, no idempotency, no async mode** — documented as Phase 4 follow-ups.
4. **`X-Request-Id` not in NAT trace metadata** — visible in uvicorn access log but not `nat-traces.jsonl`.
5. **Tool descriptions missing** in `@register_function` — all 15 NAT tools emit fallback warnings.
6. **`model: unknown-model`** — NAT doesn't report model name; UI and gateway rely on YAML/env fallback.

---

## Checklist summary

| # | Task | Status |
|---|------|--------|
| 5.1 | Failure mode matrix (7 gateway + 5 web_nat_chat + 4 Hive + DB scenarios) | DONE |
| 5.2 | `X-Request-Id` correlation: gateway → NAT header → uvicorn log | DONE |
| 5.3 | Architecture re-audit: all 5 checks PASS | PASS |
