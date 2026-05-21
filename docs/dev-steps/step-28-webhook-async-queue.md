# Step 28 — Webhook Async Queue (202 Accepted + Job Polling + Callback)

## Scope

Resolves the NC_NOTI timeout mismatch (2–3 s client / 90–300 s EXAONE).

`POST /api/v1/webhook/alarm` now supports two modes:
- **Sync** (default, no change): waits for LLM, returns 200 + message body.
- **Async**: returns 202 immediately; background worker generates the LLM
  message; result retrievable via polling or callback.

---

## Architecture

```
NC_NOTI                web-nat-chat
  │                         │
  │  POST /alarm            │
  │  {"async": true, ...}  ──►  enqueue → 202 {"job_id": "..."}
  │                         │
  │  GET /alarm/jobs/{id}  ──►  {"status": "pending"}
  │  (poll)                 │
  │                         │      asyncio worker
  │                         │   ┌─ await generate_alarm_message()
  │                         │   └─ store result in _webhook_jobs
  │  GET /alarm/jobs/{id}  ──►  {"status": "done", "message": "...", ...}
  │
  │  (or callback_url, async mode)
  │       POST callback_url ◄── worker fires when done
```

---

## Code changes (`app.py`)

| Symbol | Description |
|--------|-------------|
| `_webhook_jobs` | `dict[job_id → {status, message, ...}]` — in-memory, 1 h TTL |
| `_webhook_job_queue` | `asyncio.Queue` — lazy-created, one consumer |
| `_evict_old_jobs()` | Removes entries older than `_WEBHOOK_JOB_TTL` (1 h) |
| `_webhook_job_worker()` | Background coroutine: dequeue → LLM → store → optional callback POST |
| `handle_webhook_alarm()` | If `"async": true` or `callback_url` present → enqueue + 202; else sync path unchanged |
| `handle_webhook_job()` | `GET /api/v1/webhook/alarm/jobs/{job_id}` → polling |
| `_on_startup` | Starts `_webhook_job_worker` as asyncio task |
| `_on_cleanup` | Cancels worker task on shutdown |

---

## API

### Async request (new)
```
POST /api/v1/webhook/alarm
{"async": true, "callback_url": "http://...", ...}  ← either or both
→ 202 {"job_id": "uuid4", "status": "accepted"}
```

### Sync request (unchanged)
```
POST /api/v1/webhook/alarm
{...}  ← no async / callback_url
→ 200 {"message": "...", "fallback_used": false, "meta": {...}}
```

### Polling
```
GET /api/v1/webhook/alarm/jobs/{job_id}
→ pending: {"job_id": "...", "status": "pending", "created_at": ...}
→ done:    {"job_id": "...", "status": "done", "message": "...", "fallback_used": ..., "meta": {...}}
→ 404 if job_id unknown
```

### Callback (when callback_url provided)
Worker POSTs `{"job_id": "...", "status": "done", "message": "...", ...}` to
`callback_url` when LLM completes. Callback failure is logged as WARNING and
ignored — does not affect job store.

---

## Verification (2026-05-21)

| Test | Expected | Actual |
|------|----------|--------|
| `"async": true` → immediate response | 202 + job_id within 1 s | ✅ |
| Poll while pending | `{"status": "pending"}` | ✅ |
| Poll after completion | `{"status": "done", "message": "..."}` | ✅ `fallback=False` |
| `callback_url` unreachable | WARNING log, job still stored | ✅ |
| Sync mode (no async flag) | 200 + message (unchanged) | ✅ (Step 27 tests) |

Sample done response:
```json
{
  "job_id": "6addb895-...",
  "status": "done",
  "message": "알림: IDC_CORE_RTR_1(10.1.1.1)에서 CPU 이용률이 높아져 경고 상태입니다(코드:0301). 즉시 조치 필요합니다.",
  "fallback_used": false,
  "meta": {"byte_length_utf8": 135}
}
```

---

## Known Limits

- **Job store is in-memory**: server restart loses all pending/done jobs.
  NC_NOTI should retry on 202 + missing job or use sync mode as fallback.
- **Single worker**: LLM lock (`_LLM_LOCK`) serializes inference, so queued
  jobs run one at a time. Under burst traffic jobs queue up rather than
  fan-out (acceptable for current load).
- **NC_NOTI callback support**: NC_NOTI C++ does not currently send
  `callback_url`. Use polling from NC_NOTI side, or update C++ to include
  the field.

## Next Step → Step 29: TBD
