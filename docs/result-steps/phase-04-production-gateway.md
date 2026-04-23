# Phase 4 — Production gateway & NC_NOTI contract

**Date:** 2026-04-15  
**Reference:** `docs/implementation-phases-claude-agent-teams.md` Phase 4  
**Goal:** Align with C++ team: URL, auth, `X-Request-Id`, fallback to `template_message` on failure.

---

## Task 4.1 — Secured endpoint (Bearer-token auth)

**Owner:** developer-agent  
**Result:** DONE.

### Changes to `gateway/stub.py` (v0.1.0 -> v0.2.0)

| Feature | v0.1.0 (Phase 3) | v0.2.0 (Phase 4) |
|---------|-------------------|-------------------|
| Auth | None | `GATEWAY_AUTH_TOKEN` env → `Authorization: Bearer <token>` (401 on missing/wrong) |
| `X-Request-Id` response header | Not sent | Always sent in response header |
| Empty AI response | Returned as-is | Detected → `fallback_used: true`, reason `nat_empty_response` |
| NAT parse error | Unhandled KeyError | Caught → `fallback_used: true`, reason `nat_parse_error` |
| Helper functions | Inline | `_check_auth`, `_make_response`, `_fallback_response` |
| Version | 0.1.0 | 0.2.0 |

### Auth design

```
GATEWAY_AUTH_TOKEN=<secret>  →  require Authorization: Bearer <secret>
GATEWAY_AUTH_TOKEN unset     →  auth disabled (dev/test only)
```

- Token is a **shared secret** (env var, never committed).
- Health endpoint (`GET /health`) does **not** require auth.
- Future: mTLS or OAuth2 client credentials as alternatives.

---

## Task 4.2 — Response JSON matches contract

**Owner:** qa-agent  
**Result:** PASS (7 tests).

### Test matrix

| # | Scenario | HTTP | `fallback_used` | `X-Request-Id` header | Shape |
|---|----------|------|------------------|-----------------------|-------|
| 1 | No auth header | 401 | — | yes | `{error, request_id}` |
| 2 | Wrong token | 401 | — | yes | `{error, request_id}` |
| 3 | Correct token + success | 200 | `false` | `auth-ok-001` (echoed) | `{message, fallback_used, meta}` |
| 4 | `X-Request-Id` echo | 200 | `false` | `header-check-42` (in header) | verified |
| 5 | Health check (no auth) | 200 | — | — | `{status, service, version}` |
| 6 | Response shape (9 field checks) | 200 | `false` | auto-generated | **All 9 PASS** |
| 7 | Fallback shape (4 field checks) | 200 | `true` | `fb-shape` (echoed) | **All 4 PASS** |

### Response shape contract (verified)

**Success path** — all present and correctly typed:

| Field | Type | Present |
|-------|------|---------|
| `message` | non-empty string | PASS |
| `fallback_used` | `false` (bool) | PASS |
| `meta.request_id` | string | PASS |
| `meta.elapsed_ms` | int | PASS |
| `meta.nat_model` | string | PASS |
| `meta.usage` | object | PASS |

**Fallback path** — all present and correctly typed:

| Field | Type | Present |
|-------|------|---------|
| `message` | string (= `template_message` from request) | PASS |
| `fallback_used` | `true` (bool) | PASS |
| `meta.request_id` | string (echoed from `X-Request-Id`) | PASS |
| `meta.reason` | string (`nat_timeout` / `nat_unreachable` / `nat_error` / ...) | PASS |

---

## Task 4.3 — Operator runbook

**Owner:** developer-agent  
**Result:** DONE — added to `gateway/README.md`.

### Runbook summary (English)

1. **Pre-start**: verify NAT health (`curl http://127.0.0.1:8080/health`), set `GATEWAY_AUTH_TOKEN`
2. **Start**: `python gateway/stub.py` → log shows "auth enabled"
3. **Verify**: `GET /health` → 200; `POST /v1/hive/alarm` with auth → `fallback_used: false`
4. **On failure**: check `meta.reason` in response:
   - `nat_unreachable` → restart `nat serve`
   - `nat_timeout` → increase `GATEWAY_NAT_TIMEOUT` or check DB
   - `nat_error` → check `OPENAI_API_KEY`, LLM quota
5. **Fallback behavior**: `fallback_used: true` means C++ can use its own `template_message` safely
6. **Logs**: gateway on stdout; NAT in `nat-traces.jsonl`

Full Korean runbook (운영 가이드) included in `gateway/README.md`.

---

## CAB / sign-off note

**This gateway is a PoC — no production deployment without approval.**

Before deploying to production:

- [ ] C++ team confirms URL, auth model, and payload fields
- [ ] Firewall rule change approved (if gateway runs on a different host)
- [ ] `GATEWAY_AUTH_TOKEN` provisioned via secrets manager (not `.env` in prod)
- [ ] Timeout tuned: NC_NOTI expects 2-3s; current PoC NAT latency is 1.5-11s
- [ ] Load test under alarm burst: p95 latency, concurrent connections
- [ ] Monitoring/alerting for `fallback_used: true` rate

**Decision needed:** If NC_NOTI's 2-3s timeout cannot accommodate synchronous NAT (which takes 1.5-11s for tool-calling queries), switch to async mode (return `202` + callback) or pre-render messages.

---

## Files changed in Phase 4

| File | Change |
|------|--------|
| `gateway/stub.py` | v0.2.0: auth, `X-Request-Id` header, empty-message fallback, parse-error handling |
| `gateway/README.md` | Full rewrite: auth docs, response contract, Korean operator runbook, CAB note |

---

## Known limits / follow-ups for Phase 5

1. **No mTLS** — Bearer token only. mTLS design documented as future option.
2. **No idempotency** — duplicate `event_id` requests call NAT again. Dedup via cache or DB needed for production.
3. **No async mode** — synchronous only. Production NC_NOTI may require `202` + callback.
4. **Direct NAT** — gateway calls NAT HTTP directly, not through Hive graph. Hive orchestration (retries, HITL, logging) bypassed.
5. **No `msg_length_limit` enforcement** — prompt mentions the limit but AI response not truncated.
6. **`X-Request-Id` not forwarded to NAT** — gateway-level correlation only; Phase 5 adds end-to-end.

---

## Checklist summary

| # | Task | Status |
|---|------|--------|
| 4.1 | Secured endpoint (Bearer auth, `X-Request-Id` header, empty-fallback) | DONE |
| 4.2 | Response JSON matches `message` / `fallback_used` / `meta` contract | PASS (7 tests, all 13 field checks passed) |
| 4.3 | Operator runbook (Korean + English) in `gateway/README.md` | DONE |
