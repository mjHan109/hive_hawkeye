# Step 27 — NC_NOTI → Hive Webhook Stub

## Scope

Added `POST /api/v1/webhook/alarm` endpoint so NC_NOTI (C++ alarm dispatcher) can
call the web-nat-chat server and receive an AI-generated SMS/mail body text.

---

## Design

NC_NOTI sends a JSON payload per alarm event and expects a short text reply:

| Request field    | Used for |
|------------------|----------|
| `machine_name`   | Bundle header |
| `machine_ip`     | Bundle header |
| `machine_group`  | Bundle (optional) |
| `machine_type`   | Bundle (optional) |
| `event_name`     | Bundle — event label |
| `event_message`  | Bundle — detail (≤120 chars) |
| `event_code`     | Bundle — code |
| `event_level`    | Bundle — severity label |
| `hist_gb`        | 1:발생 / 2:변경 / 3:복구 → bundle header |
| `occur_time`     | Bundle header timestamp |
| `msg_length_limit` | UTF-8 byte truncation of LLM output |
| `template_message` | Fallback text when LLM fails |

Response shape (matches NeMo doc §2):

```json
{"message": "...", "fallback_used": false, "meta": {"byte_length_utf8": N}}
```

On LLM exception the handler returns `fallback_used: true` with status 200 so
NC_NOTI always receives a usable message.

---

## Code changes

### `interpret.py`

- `_SMS_SYSTEM_PROMPT` — short system prompt for alarm message generation
  (no markdown, include device name / event name / 발생·변경·복구 status).
- `generate_alarm_message(bundle, msg_length_limit)` — async function; reuses
  `_get_llm_lock()` and `analyze_llm_base_url/model_name` config; `max_tokens=80`;
  byte-truncates result if `msg_length_limit > 0`.

### `app.py`

- Added import: `generate_alarm_message` alongside `try_interpret_tier`.
- `handle_webhook_alarm()` — parses NC_NOTI payload, builds a compact bundle
  text (no DB query — payload-only), calls `generate_alarm_message()`.
- Route registered: `POST /api/v1/webhook/alarm`.

---

## Verification

```bash
curl -s -X POST http://localhost:8088/api/v1/webhook/alarm \
  -H "Content-Type: application/json" \
  -d '{
    "machine_name": "IDC_CORE_RTR_1",
    "machine_ip":   "10.1.1.1",
    "machine_group": "IDC",
    "machine_type":  "Router",
    "event_name":   "CPU 이용률 초과",
    "event_message": "CPU 이용률 현재[92%] 기준[80%] 초과",
    "event_code":   "0301",
    "event_level":  2,
    "hist_gb":      1,
    "occur_time":   "2026-05-21 09:00:00",
    "msg_length_limit": 0,
    "template_message": "[긴급] IDC_CORE_RTR_1 CPU이용률초과"
  }' | python3 -m json.tool
```

Actual T1 response (2026-05-21):
```json
{
  "message": "IDC_CORE_RTR_1(10.1.1.1) CPU 이용률 초과(0301) 현재92% 기준80% 긴급 조치 필요합니다.",
  "fallback_used": false,
  "meta": {"byte_length_utf8": 110}
}
```

Additional tests: T2 복구(hist_gb=3) → 한 문장 복구 메시지 ✅  
T3 msg_length_limit=80 → byte_length_utf8: 78 ✅

### Post-test fixes

Initial runs showed EXAONE ignoring "마크다운 없이" in the system prompt:

1. `_SMS_SYSTEM_PROMPT` rewritten with numbered rules + concrete example.
2. `re.sub(r"[*#\`]", "", text)` post-processing guard added in `generate_alarm_message()`.
3. `max_tokens`: 80 → 120 to prevent mid-sentence truncation.

---

## Known Limits

- **Timeout mismatch**: NC_NOTI client timeout is 2–3 s; EXAONE 2.4B CPU
  inference takes 90–300 s.  In production NC_NOTI will timeout before the LLM
  responds.  Mitigation requires one of:
  - Immediate HTTP 202 Accepted + async push-back (callback URL)
  - Pre-computed message cache
  - Faster GPU inference
- Bundle is payload-only (no DB enrichment).  Active alarm count, related
  device history, and `[ROOT CAUSE]` annotation are not included.

## Next Step → Step 28: TBD
