# Phase 0 — Architecture compliance audit

**Date:** 2026-04-15  
**Reference:** `docs/implementation-phases-claude-agent-teams.md` Phase 0  
**North-star doc:** `docs/architecture-user-vs-ops-paths.md`

---

## Scope

Confirm the repo matches **"user UI → NAT only; Hive for ops/backends"** and run a NAT smoke test.

---

## Task 0.1 — End-user browser → Hive (8787) code paths

**Owner:** qa-agent (performed by main agent)  
**Result:** PASS — no violations found.

Audit method:

- Grepped entire `workflows/` and `integrations/` trees for `8787`, `hive`, `Hive`, `HIVE`, `HIVE_BASE`, `hive_base`, `hive.*api`.
- **Zero matches** in user-facing code.
- Port 8787 only appears in `hive/core/framework/runner/cli.py` (Hive's own CLI default) — ops-side only.
- `integrations/nat_mcp/nat_mcp_server.py` header explicitly states: "exposes NAT as an MCP tool for **Hive**" — this is ops/backend, not user-facing.

**Conclusion:** No code path where end-user browser would hit Hive (8787) for the productized user chat.

---

## Task 0.2 — Verify `web_nat_chat` uses only `NAT_BASE_URL` / `nat_base_url()`

**Owner:** developer-agent (performed by main agent)  
**Result:** PASS — confirmed NAT-only.

Evidence:

- `config.py:60-73`: `nat_base_url()` reads `NAT_BASE_URL` env var; falls back to `NAT_HOST`:`NAT_PORT` (default `127.0.0.1:8080`).
- `app.py:196`: sole upstream call is `nat_base_url() + nat_chat_path()` → `POST` to NAT.
- Frontend `app.js:368`: calls relative `/api/chat` (web_nat_chat's own endpoint, which proxies to NAT).
- `.env.example`: only NAT-related vars (`NAT_BASE_URL`, `NAT_HOST`, `NAT_PORT`, `NAT_CHAT_PATH`, `NAT_CHAT_TEMPERATURE`).
- Grep for `8787|hive|Hive|HIVE` across all files in `workflows/web_nat_chat/`: zero matches.

No exceptions found. No Hive API references.

---

## Task 0.3 — Document user-facing path in `web_nat_chat/README.md`

**Owner:** developer-agent (performed by main agent)  
**Result:** DONE.

Added blockquote at the top of `workflows/web_nat_chat/README.md`:

> **User-facing path — does not call Hive.**  
> This package is the default browser entry point for end-user NMS Q&A.  
> It talks **only** to NAT (`nat serve`, OpenAI-compatible HTTP via `NAT_BASE_URL`) — it never contacts Hive (port 8787) or any Hive API.  
> See `docs/architecture-user-vs-ops-paths.md` for the full traffic-split rationale.

---

## Task 0.4 — `nat validate` + `nat serve` smoke test

**Owner:** developer-agent (performed by main agent)  
**Result:** PASS.

### `nat validate`

```
$ cd workflows/nms_alarm_query && nat validate --config_file configs/config.yml
✓ Configuration file is valid!
Workflow Type: react_agent
Number of Functions: 15
Number of LLMs: 1
```

### `nat serve` startup

Attempted `nat serve --config_file configs/config.yml --host 127.0.0.1 --port 8080`:

- Application started successfully (all 15 tools loaded).
- Port 8080 was already in use (an existing `nat serve` instance is running).
- Warnings about missing `FunctionImpl` descriptions — non-blocking (NAT falls back to instance name).

### Health + chat smoke test (against running instance)

```
$ curl -s http://127.0.0.1:8080/health → HTTP 200

$ curl -s -X POST http://127.0.0.1:8080/v1/chat/completions \
    -H "Content-Type: application/json" \
    -d '{"messages":[{"role":"user","content":"현재 시간은?"}],"temperature":0}'
→ HTTP 200, model: unknown-model, reply: "현재 시간을 알 수 없습니다."
```

Coherent Korean response received. `unknown-model` is expected when the upstream doesn't report its model name — `web_nat_chat` handles this via `_resolve_display_model()` + `web_chat_display_model()` fallback.

---

## Known limits / follow-ups for Phase 1

1. **Tool descriptions missing** — all 15 tools emit `WARNING: No description set for FunctionImpl`. Consider adding `description` fields to `@register_function` decorators (non-blocking but improves OpenAI tool-calling quality when `use_native_tool_calling: true`).
2. **`model: unknown-model`** in NAT responses — cosmetic; `web_nat_chat` already has a fallback chain (`_resolve_display_model` → YAML label → env label).
3. **Root `.env` missing** — `hive_proj/.env` does not exist; secrets are in `workflows/nms_alarm_query/.env` only. Phase 1 (task 1.3) should document both `.env` files and confirm `.gitignore` coverage.
4. **DB connectivity not tested** — the smoke query "현재 시간은?" does not require DB. DB-dependent tools (e.g. `get_recent_critical_alarms`) need `NMS_DATABASE_URL` — to be verified in Phase 1.
5. **`use_native_tool_calling: false`** — currently using text ReAct to avoid `ReActAgentParsingFailedError`. Phase 1 (task 1.1) should confirm this is the correct setting for the active LLM endpoint.

---

## Checklist summary

| # | Task | Status |
|---|------|--------|
| 0.1 | No end-user → Hive (8787) code paths | PASS |
| 0.2 | `web_nat_chat` uses NAT only | PASS |
| 0.3 | README documents "user-facing, no Hive" | DONE |
| 0.4 | `nat validate` + `nat serve` smoke | PASS |
