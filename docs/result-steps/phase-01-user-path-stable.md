# Phase 1 — User path: NAT + `web_nat_chat` stable

**Date:** 2026-04-15  
**Reference:** `docs/implementation-phases-claude-agent-teams.md` Phase 1  
**Goal:** Operators can rely on **browser -> web_nat_chat -> NAT** for Korean Q&A without Hive.

---

## Task 1.1 — `configs/config.yml`: tool-calling / temperature / ReAct stability

**Owner:** developer-agent  
**Result:** PASS — confirmed stable.

### Current settings (`workflows/nms_alarm_query/configs/config.yml`)

| Setting | Value | Rationale |
|---------|-------|-----------|
| `use_native_tool_calling` | `false` | Text ReAct avoids `ReActAgentParsingFailedError` with `gpt-4o-mini` |
| `temperature` | `0.0` | Deterministic tool-calling |
| `max_tool_calls` | `24` | Sufficient for multi-step queries |
| `retry_agent_response_parsing_errors` | `true` | Recovers from transient LLM parse failures |
| `parse_agent_response_max_retries` | `4` | 4 retries before giving up |
| `tool_call_max_retries` | `3` | Retries on tool execution failure |

### Verification (direct NAT POST)

```
POST http://127.0.0.1:8080/v1/chat/completions
Body: {"messages":[{"role":"user","content":"최근 6시간 긴급 알람 보여줘"}],"temperature":0}
Result: HTTP 200, 5.36s, real DB alarm [396453] returned, no parsing errors
```

No `ReActAgentParsingFailedError` observed. Text ReAct (`use_native_tool_calling: false`) is the correct mode for this LLM endpoint.

---

## Task 1.2 — `nat_mcp_server.py`: temperature in request payload

**Owner:** developer-agent  
**Result:** DONE — made configurable.

### Change

`integrations/nat_mcp/nat_mcp_server.py`:

- Added `NAT_TEMPERATURE = float(os.getenv("NAT_TEMPERATURE", "0"))` alongside existing `NAT_BASE_URL` and `NAT_TIMEOUT`.
- Changed hardcoded `"temperature": 0` to `"temperature": NAT_TEMPERATURE` in the POST payload.
- Default remains `0` (deterministic), consistent with `web_nat_chat`'s `NAT_CHAT_TEMPERATURE=0`.

---

## Task 1.3 — `.env` files documented; no secrets in git

**Owner:** qa-agent  
**Result:** PASS — no secrets tracked.

### `.env` file inventory

| Path | Exists | Tracked in git | Purpose |
|------|--------|----------------|---------|
| `hive_proj/.env` | No | N/A | Reserved for future root-level secrets (Hive integration roadmap Phase 2+) |
| `workflows/nms_alarm_query/.env` | Yes | **No** (excluded by `.gitignore` line 1) | DB URL, API keys, log paths |
| `workflows/web_nat_chat/.env` | No (`.env.example` provided) | **No** (excluded by `.gitignore` line 1) | NAT URL, web port, temperature |

### `.gitignore` coverage

| File | Patterns |
|------|----------|
| Root `.gitignore` | `.env`, `.env.local`, `.env.*.local` (matches at **all** depths) |
| `workflows/nms_alarm_query/.gitignore` | `.env` |
| `workflows/web_nat_chat/.gitignore` | `.env` |
| `hive/.gitignore` | `.env`, `.env.local`, `.env.*.local` |

### Verification

```
$ git ls-files workflows/nms_alarm_query/.env
(empty — not tracked)

$ git ls-files | grep -iE '\.env$|\.key$'
(empty — no secret files tracked)
```

The `credential` module paths returned by `git ls-files` are Hive framework source code, not secret files.

### `.env.example` files

Both workflows have `.env.example` files with all secrets commented out and documentation:
- `workflows/nms_alarm_query/.env.example` — DB URL format, API keys, log config, tracing
- `workflows/web_nat_chat/.env.example` — NAT URL, port, temperature, model label

---

## Task 1.4 — Manual test: `web_nat_chat` -> NAT -> 200 + plausible answer

**Owner:** qa-agent  
**Result:** PASS.

### Setup

```
web-nat-chat  →  0.0.0.0:8766  (model label: gpt-4o-mini)
nat serve     →  0.0.0.0:8080  (already running)
```

### Test results

| # | Query | Tool triggered | HTTP | Gateway latency | Model | DB data |
|---|-------|----------------|------|-----------------|-------|---------|
| 1 | 최근 6시간 긴급 알람 보여줘 | `get_recent_critical_alarms` | 200 | **4,265 ms** | gpt-4o-mini | [396453] 이용률 99.05% |
| 2 | 미복구 긴급 알람 알려줘 | `list_unrecovered_critical_alarms` | 200 | **10,903 ms** | gpt-4o-mini | [396241] Ping Fault Occurred! |

Both queries returned:
- HTTP 200
- `reply` field with Korean Markdown (alarm ID, timestamp, level, description)
- `meta.elapsed_ms` (gateway round-trip)
- `meta.model` = `gpt-4o-mini`
- `meta.usage` with token counts

### QA notes — latency and model

- **Model:** `gpt-4o-mini` (from `configs/config.yml` `llms.agent_llm.model_name`; UI shows it via YAML fallback since NAT returns `unknown-model`)
- **Latency range:** 4.3s–10.9s for tool-calling queries. The spread depends on the number of ReAct iterations (DB query complexity, result set size). Simple non-tool queries (e.g. "현재 시간은?") return in ~5s.
- **Token usage:** 5–28 completion tokens per response. Low because NAT reports only the final LLM call, not intermediate ReAct steps.
- **No errors or parsing failures** across both test queries.

---

## Files changed in Phase 1

| File | Change |
|------|--------|
| `integrations/nat_mcp/nat_mcp_server.py` | `temperature` made configurable via `NAT_TEMPERATURE` env var |

(No changes to `configs/config.yml` — current settings confirmed correct.)

---

## Known limits / follow-ups for Phase 2

1. **Tool descriptions missing** (carried from Phase 0) — all 15 tools emit `WARNING: No description set for FunctionImpl`. Non-blocking with `use_native_tool_calling: false` but could reduce accuracy if switched to `true` later.
2. **`model: unknown-model`** from NAT — `web_nat_chat` handles it via YAML/env fallback. MCP bridge returns whatever NAT sends; Hive agents should not rely on this field being accurate.
3. **Root `.env` not created** — will be needed when Hive integration (Phase 2) requires shared secrets. The roadmap says "load before running Hive or NAT."
4. **Latency variance** (4–11s) — acceptable for PoC. Multi-turn context may increase latency with longer message arrays.
5. **`web_nat_chat` version 0.1.0** — startup log shows `0.1.0`, not `0.2.0` as referenced in some README sections about Windows `netstat` troubleshooting.

---

## Checklist summary

| # | Task | Status |
|---|------|--------|
| 1.1 | config.yml verified (ReAct stable, temperature 0, retries on) | PASS |
| 1.2 | nat_mcp_server.py temperature configurable via `NAT_TEMPERATURE` | DONE |
| 1.3 | `.env` documented, no secrets in git, `.gitignore` coverage confirmed | PASS |
| 1.4 | POST from web_nat_chat → 200 + plausible Korean answer (DB data) | PASS |
