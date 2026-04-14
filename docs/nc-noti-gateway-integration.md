# NC_NOTI / gateway integration design (Hive + NAT, option 2)

This document is the **Step 4** deliverable in `CLAUDE.md`: how alarms and chat enter **Hive**, how they reach **NAT**, and how that aligns with the **existing C++ NC_NOTI** contract—without changing production until explicitly approved.

## 1. Goals

| Goal | Detail |
|------|--------|
| G1 | **Alarm path**: New or updated alarms can trigger a **Hive entry** (webhook-style) with enough context to generate a message. |
| G2 | **Chat path**: Operators use **Teams / Web** to ask questions; Hive routes to the same NAT-backed logic as in `hive/examples/templates/nms_alarm_agent/`. |
| G3 | **C++ contract**: Request/response shapes stay compatible with `docs/nemo-notification-reference/docs/04-API-스펙-및-폴백.md` where applicable (field names, fallback rule). |
| G4 | **No surprise prod changes**: Routing changes in NC_NOTI are **documented and reviewed** before rollout. |

## 2. Logical architecture

```mermaid
flowchart LR
  subgraph cpp [NC_NOTI C++]
    EH[EventHist / CreateMsg]
    HTTP[HTTP client optional]
  end
  subgraph hive [Hive]
    WH[Webhook entry]
    AG[nms_alarm_agent graph]
  end
  subgraph nat [NAT]
    NS[nat serve]
    DB[(NMS DB)]
  end
  EH --> HTTP
  HTTP --> WH
  WH --> AG
  AG -->|MCP nat_chat| NS
  NS --> DB
```

- **Hive** owns orchestration, retries at harness level, and future HITL.
- **NAT** owns tool execution (`react_agent` + registered functions).
- **NC_NOTI** remains the source of truth for tagging and template fallback; see §7.

## 3. Entry points

### 3.1 Webhook (alarm-driven)

| Item | Proposal |
|------|----------|
| Purpose | Push **one alarm context** (or batch id) to Hive when `CreateMsg` needs AI-assisted body text. |
| Method | `POST` |
| Suggested path | `/v1/hive/alarm` or `/webhooks/nc-noti/alarm` (prefix with deployment base URL) |
| Body | JSON: **either** (a) the **NeMo request shape** from §4 of `04-API-스펙-및-폴백.md`, **or** (b) a minimal `{ "event_id", "raw_payload_ref" }` if Hive loads detail from NMS by id (heavier; avoid in v1). |
| Headers | `Content-Type: application/json`; `Authorization: Bearer <token>` or mTLS as required by ops; `X-Request-Id` for correlation. |
| Hive routing | Map to graph `entry_points.webhook` → node that builds `query` / `message` for `nat_chat` (see `nms_alarm_agent/agent.json`). |

**v1 recommendation:** Send the **same JSON fields** as the NeMo sample in `04-API-스펙-및-폴백.md` so C++ can reuse one serialization path for “NeMo URL” vs “Hive URL” with only base URL + path config.

### 3.2 Chat (Teams / Web)

| Item | Proposal |
|------|----------|
| Teams | Existing **Teams ↔ NAT** bridge (`workflows/teams_nat_adapter/`) can stay for **direct NAT**; for **Hive-first**, Teams should call **Hive’s HTTP/chat API** (if exposed) or a small gateway that forwards to Hive’s chat entry—not NAT directly—so one policy layer applies. |
| Web | `workflows/web_nat_chat` today targets **NAT** only. To align with option 2: either (a) point `NAT_BASE_URL` at a **Hive-exposed OpenAI-compatible** facade, or (b) add a **gateway** that sends user text to Hive and streams back. **v1:** Keep web NAT for dev; document Teams/Web → Hive as **Phase 2** of gateway work. |

## 4. Payload and response mapping

### 4.1 NC_NOTI → Hive webhook

- **Input (aligned with NeMo doc §1):** `event_id`, `occur_time`, `machine_name`, `event_message`, `event_level`, `template_message`, `msg_length_limit`, `send_type`, etc.
- **Hive internal:** Webhook handler transforms this into a **single string** (or structured object) passed to the agent as `query` / `message` for `nat_chat`, e.g.  
  `"Summarize this alarm for SMS (max 80 chars): ..."` + structured fields in the prompt.

### 4.2 Hive → NAT (already frozen)

- See `docs/contracts/hive-nat-v1.md` (`nat_chat` MCP tool).

### 4.3 Response to NC_NOTI

- **Aligned with NeMo doc §2:**  
  `{ "message": "<string>", "fallback_used": false, "meta": { ... } }`
- **C++ side:** If HTTP fails or `message` empty → use `template_message` per existing fallback (§4 of API doc).

## 5. Non-functional requirements

| Topic | Target |
|-------|--------|
| Timeout | NC_NOTI client: **2–3 s** per existing API doc; if Hive + NAT exceeds this, use **async** (queue + callback) or **pre-render**—do not block CreateMsg indefinitely. |
| Auth | Webhook: shared secret or OAuth2 client credentials; never commit secrets. |
| Idempotency | Optional `X-Idempotency-Key` or `event_id` dedup to avoid duplicate sends on retries. |
| Observability | `X-Request-Id` from NC_NOTI through Hive run id and NAT `nat-traces.jsonl` (if enabled). |

## 6. Implementation checklist (for engineering)

- [ ] Confirm **Hive** deployment exposes webhook URL and auth model.
- [ ] Implement **HTTP adapter** in C++ or sidecar: `POST` to Hive with NeMo-shaped JSON.
- [ ] Map Hive graph output to **`message`** string for `MakeMessage` / `Send_Rule`.
- [ ] Load test: p95 latency under alarm burst; tune Hive/NAT timeouts.
- [ ] Runbook: fallback to template only, log lines to grep.

## 7. Explicit non-goals (this step)

- Changing **production** NC_NOTI URLs or firewall rules without CAB/sign-off.
- Replacing **SMS/Mail** transport in C++—only the **body generation** path is in scope for AI.

## 8. Related files

- `docs/nemo-notification-reference/docs/04-API-스펙-및-폴백.md` — NeMo HTTP contract and fallback.
- `docs/contracts/hive-nat-v1.md` — Hive ↔ NAT MCP contract.
- `docs/hive-nat-integration-roadmap.md` — Phases 3–4.
- `hive/examples/templates/nms_alarm_agent/` — Reference graph (`webhook` → `process-alarm`).
