# Step 29 — Webhook Auth + Idempotency

## Scope

Production-readiness for `POST /api/v1/webhook/alarm`:

1. **Auth** — `Authorization: Bearer <token>` header validation via `WEBHOOK_SECRET` env var.
2. **Idempotency** — `event_id` dedup: duplicate requests return the existing
   job/result without triggering a new LLM call.

---

## Design

### Auth

| `WEBHOOK_SECRET` env | Behavior |
|---------------------|----------|
| Empty (default)     | Auth disabled — all requests pass (dev/test mode) |
| Non-empty           | Validates `Authorization: Bearer <token>` header; returns 401 on mismatch |

Implemented in `_check_webhook_auth(request)` — called at the top of
`handle_webhook_alarm` before JSON parsing.

### Idempotency

- `_webhook_event_dedup: dict[event_id → job_id]` — in-memory, cleaned up
  alongside `_webhook_jobs` (1 h TTL).
- On receive: if `event_id` is in dedup store and job exists:
  - job `done` → return 200 + original message + `"deduplicated": true`
  - job `pending` → return 202 + job_id + `"deduplicated": true`
- On new job (async or sync): register `event_id → job_id` in dedup store.
- `event_id` absent: dedup skipped (backward compatible).

---

## Code changes

| File | Change |
|------|--------|
| `config.py` | `webhook_secret()` — reads `WEBHOOK_SECRET` env var |
| `app.py` | `_check_webhook_auth()` — Bearer token validation |
| `app.py` | `_webhook_event_dedup` dict + eviction in `_evict_old_jobs()` |
| `app.py` | Dedup check + registration in `handle_webhook_alarm()` |

---

## Configuration

`.env` (web_nat_chat):
```
# 웹훅 인증 시크릿 (빈 문자열 = 비활성화)
WEBHOOK_SECRET=your-shared-secret-here
```

---

## Verification (2026-05-21)

| Test | Expected | Actual |
|------|----------|--------|
| No `Authorization` header (secret set) | 401 | ✅ |
| Wrong token | 401 | ✅ |
| Correct token | 202 | ✅ |
| Same `event_id` after job done | 200 + original message + `deduplicated: true` | ✅ |
| Same `event_id` while pending | 202 + job_id + `deduplicated: true` | (design) |
| No `event_id` field | dedup skipped, normal flow | ✅ |
| `WEBHOOK_SECRET` unset | All requests pass (no auth) | ✅ |

---

## Known Limits

- Dedup store is in-memory: server restart clears it. NC_NOTI retries after
  restart will create a new LLM call.
- `event_id` uniqueness is NC_NOTI's responsibility. If NC_NOTI reuses
  event_ids across different alarms, dedup will return stale messages.

## Next Step → Step 30: Webhook 번들 DB 보강
