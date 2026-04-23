# Hive step visibility in web chat

## Problem

When the web chat (`web_nat_chat`) routes through the Hive gateway, the user sees only the final answer. The Hive graph runs three nodes — intake, nat-query, respond — each with LLM calls, tool invocations, and judge verdicts, but none of this is visible in the browser.

The Hive dashboard (`:8787`) shows this execution trace, but it is a separate UI for operators, not connected to the web chat.

## Design

Add per-node execution metadata (`hive_steps`) to the Hive gateway's response, pass it through `web_nat_chat`, and render it as a collapsible trace panel below each chat bubble.

## Data flow

```
Browser (:8766)
  ↓ POST /api/chat {messages}
web_nat_chat
  ↓ POST /v1/chat/completions {messages}
Hive gateway (:8901)
  ↓ NmsAlarmAgent.trigger_and_wait()
  ↓ [HiveStepCollector captures node events from framework logs]
  ↓ Returns OpenAI-format + hive_steps
web_nat_chat
  ↓ Passes hive_steps in meta
Browser
  ↓ hive_trace.js renders collapsible panel
```

## JSON schema

### Hive gateway response (`/v1/chat/completions`)

Standard OpenAI chat completion fields plus:

```json
{
  "choices": [{"message": {"content": "..."}}],
  "hive_steps": [
    {
      "node": "intake",
      "elapsed_ms": 7474,
      "status": "completed",
      "tools_called": [],
      "model": "gpt-4o-mini",
      "judge": "ACCEPT"
    },
    {
      "node": "nat-query",
      "elapsed_ms": 16365,
      "status": "completed",
      "tools_called": ["nat_chat"],
      "model": "gpt-4o-mini",
      "judge": "ACCEPT"
    },
    {
      "node": "respond",
      "elapsed_ms": 12811,
      "status": "completed",
      "tools_called": [],
      "model": "gpt-4o-mini",
      "judge": "ACCEPT"
    }
  ],
  "hive_path": "intake → nat-query → respond",
  "hive_total_ms": 38550
}
```

### `hive_steps[]` field reference

| Field | Type | Description |
|-------|------|-------------|
| `node` | string | Node ID (`intake`, `nat-query`, `respond`, `error-notify`) |
| `elapsed_ms` | int | Wall-clock time for this node's execution |
| `status` | string | `completed` or `running` (if graph didn't finish) |
| `tools_called` | string[] | MCP tools invoked (excludes `set_output`) |
| `model` | string? | LLM model used for this node's turns |
| `judge` | string? | Judge verdict (`ACCEPT`, `REJECT`, or null) |

### web_nat_chat `/api/chat` response

```json
{
  "reply": "...",
  "meta": {
    "elapsed_ms": 38550,
    "model": "hive-nms-alarm-agent",
    "hive_steps": [...],
    "hive_path": "intake → nat-query → respond",
    "hive_total_ms": 38550
  }
}
```

## Implementation

### 1. Gateway: `HiveStepCollector` (gateway/hive_gateway.py)

A `logging.Handler` subclass attached to Hive framework loggers during `trigger_and_wait()`. Captures node events via regex:

- `[node_id] iter=0: running LLM` → node started
- `[node_id] tool_call: tool_name(...)` → tool invocation
- `[node_id] LLM response (Nms)` → LLM timing + model
- `[node_id] iter=0: LLM done (Nms)` → node total time
- `[node_id] iter=0: judge verdict=X` → judge result
- `Worker completed: node_id` → node status

Handler is added before and removed after each request (no cross-request leakage).

### 2. web_nat_chat backend (app.py)

Passes through `hive_steps`, `hive_path`, `hive_total_ms` from the upstream response body to `meta` in the `/api/chat` response. No transformation — just forwarding.

### 3. Frontend: `hive_trace.js`

`buildHiveTraceEl(meta)` returns a DOM element:

```
┌─────────────────────────────────────────────┐
│ [Hive]  intake → nat-query → respond  38.5s │  ← summary (clickable)
├─────────────────────────────────────────────┤
│ ✉ Intake      7.47s                         │  ← step rows (expanded)
│ ⚡ NAT Query  16.37s  nat_chat · gpt-4o-mini │
│ ✅ Respond     12.81s  judge: ACCEPT         │
└─────────────────────────────────────────────┘
```

Uses `<details>/<summary>` for collapse. Collapsed by default — user clicks to expand. Reuses existing dark-theme CSS patterns from `nms_trace.js`.

### 4. `meta_ui.js`

`normalizeAssistantMeta()` passes through `hive_steps`, `hive_path`, `hive_total_ms`. `formatAssistantMetaLine()` prepends "Hive N steps" when present.

## Files changed

| File | Change |
|------|--------|
| `gateway/hive_gateway.py` | `HiveStepCollector` class + `hive_steps` in `/v1/chat/completions` response |
| `workflows/web_nat_chat/src/web_nat_chat/app.py` | Pass through `hive_steps/hive_path/hive_total_ms` in meta |
| `workflows/web_nat_chat/src/web_nat_chat/static/js/hive_trace.js` | New: `buildHiveTraceEl()` |
| `workflows/web_nat_chat/src/web_nat_chat/static/js/meta_ui.js` | Pass through hive fields, "Hive N steps" in meta line |
| `workflows/web_nat_chat/src/web_nat_chat/static/js/app.js` | Call `buildHiveTraceEl()` in `addMsg()` |
| `workflows/web_nat_chat/src/web_nat_chat/static/css/app.css` | `.hive-trace-*` CSS classes |
| `workflows/web_nat_chat/src/web_nat_chat/static/index.html` | `<script src="js/hive_trace.js">` |

## Backward compatibility

- When `web_nat_chat` connects to NAT directly (no Hive gateway), the response has no `hive_steps` → `buildHiveTraceEl()` returns `null` → nothing rendered. No visual change.
- When connected to the Hive gateway, `hive_steps` appears → trace panel renders below the chat bubble.
- Switching between NAT-direct and Hive gateway is a `NAT_BASE_URL` env var change on `web_nat_chat`.

## Limitations

- Step data is captured via log parsing (regex on framework log messages). If the Hive framework changes its log format, the regex patterns in `HiveStepCollector` need updating.
- Token usage per node is not captured (framework logs total tokens per node but not in a consistently parseable format for all models).
- The `<details>` element is collapsed by default. Users must click to see steps.
