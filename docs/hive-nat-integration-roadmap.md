# Hive ↔ NAT integration roadmap (option 2)

This document turns the “design-only” step into **ordered work** you can hand to Claude Code or a human developer.

## Preconditions (already in `hive_proj`)

- NAT workflow: `workflows/nms_alarm_query/` (`nat serve`, `configs/config.yml`, OpenAI via env).
- Hive clone: `hive/` (use **`./quickstart.sh`** inside `hive/` — not `pip install -e .` at Hive root).
- Secrets: `hive_proj/.env` at repo root (never commit). Load before running Hive or NAT.

---

## Integration surface (pick one path first)

| Approach | Pros | Cons |
|----------|------|------|
| **A. HTTP from Hive** (node/tool calls `POST /v1/chat/completions` on NAT) | Minimal moving parts; NAT stays a plain HTTP service | You must implement or generate the HTTP client inside Hive’s agent/tool layer per Hive docs |
| **B. MCP bridge** (small stdio MCP that forwards to NAT HTTP) | Matches Hive’s **MCP** model; reusable tools list | Extra process; you maintain a tiny MCP server |
| **C. Custom Hive integration** (SDK / plugin per Aden docs) | Best long-term fit | Highest upfront reading of Hive internals |

**Recommendation for a first milestone:** **B (MCP bridge)** or **A (HTTP tool)**. Many teams prototype with **A** (direct HTTP) inside one worker node, then promote to **B** if multiple agents must share the same NAT access.

NAT exposes an **OpenAI-compatible** API; Hive workers only need a **base URL + API key behavior** (many setups use the same `OPENAI_API_KEY` for both OpenAI and compatible gateways — align with your security policy).

---

## Phase 0 — Verify NAT alone

1. `cd workflows/nms_alarm_query && pip install -e .` (with `nvidia-nat[langchain]` as in README).
2. `source ../../.env` (from `hive_proj` root).
3. `nat validate --config_file configs/config.yml`
4. `nat serve --config_file configs/config.yml --host 127.0.0.1 --port 8080`
5. `curl` or minimal Python `httpx` `POST http://127.0.0.1:8080/v1/chat/completions` with a tiny JSON body.

**Done when:** HTTP 200 and a coherent assistant message (DB tools may need valid `NMS_DATABASE_URL`).

---

## Phase 1 — Contract freeze (small JSON)

Define a **single request/response contract** between “Hive side” and “NAT side” for the first use case (e.g. “summarize last N hours of critical alarms in Korean”).

- Inputs: alarm context or free-form user text, optional `session_id`.
- Outputs: `message` string + optional `meta` (tool names called, latency).

Store as `docs/contracts/hive-nat-v1.md` or JSON Schema under `docs/contracts/` when you implement.

**Done when:** Both teams (Hive graph + NAT) agree on one example payload pair.

---

## Phase 2 — Wire Hive → NAT (first vertical slice)

### Path A — HTTP tool in Hive

1. Read Hive docs for **custom tools / HTTP** (or queen-generated nodes that perform HTTP).
2. Implement one action: **POST** to `NAT_BASE_URL` + `/v1/chat/completions` (or your chosen path).
3. Map NAT response `choices[0].message.content` into the Hive node output.

Environment:

- `NAT_BASE_URL=http://127.0.0.1:8080` (or Docker/host network as appropriate).
- Reuse `OPENAI_API_KEY` if NAT expects it in the same way as OpenAI clients.

**Done when:** A Hive-run agent completes one end-to-end run that results in NAT being called and a visible result in Hive UI/logs.

### Path B — MCP bridge

1. Add a **stdio MCP server** project under `hive_proj` (e.g. `integrations/nat_mcp/`) that:
   - Exposes one tool, e.g. `nat_chat`, with arguments `{ "message": "..." }`.
   - Internally `POST`s to `NAT_BASE_URL/v1/chat/completions`.
2. Register it in Hive’s **`.mcp.json`** (see `hive/.mcp.json` and `hive/docs/configuration.md` for MCP layout; template examples under `hive/examples/templates/*/mcp_servers.json`).
3. Reload Hive / queen so the new MCP tools appear.

**Done when:** Queen or a worker can invoke the MCP tool and NAT logs show the request.

---

## Phase 3 — Entry point (stub first)

1. Implement a **stub HTTP webhook** (FastAPI/Starlette in `hive_proj` or inside `hive/` per your deployment rules) that accepts the same JSON shape NC_NOTI will eventually send.
2. Hive workflow: Webhook → classify/route → call NAT (Phase 2) → format response → return 200 + body (or enqueue).

**Done when:** `curl` to the stub webhook triggers NAT and returns a stable JSON body.

**Design reference:** `docs/nc-noti-gateway-integration.md` (NC_NOTI + Teams/Web + C++ contract).

---

## Phase 4 — NC_NOTI / real gateway

1. Align with C++ pipeline: URL, auth, timeout, retry (`docs/nc-noti-gateway-integration.md` §5–§6).
2. Replace stub with real sender or reverse proxy.
3. Add observability (correlation IDs, Hive run id ↔ NC_NOTI message id).

---

## What to tell Claude at session start

1. “Follow `docs/hive-nat-integration-roadmap.md` from Phase 0; do not skip NAT-only verification.”
2. “Do not commit `.env`; use `hive_proj/.gitignore`.”
3. “Hive commands run from `hive_proj/hive/` after `source ../.env`.”
4. “NAT commands run from `hive_proj/workflows/nms_alarm_query/` with the same env.”
5. “Prefer minimal diffs; add contracts under `docs/contracts/` when changing payloads.”

---

## Suggested `docs/dev-steps` handoff

After each phase, add `docs/dev-steps/step-0X-*.md` with: scope, commands run, verification, and follow-ups (per `docs/dev-steps/README.md`).

---

## References

- Hive configuration: `hive/docs/configuration.md` (global `~/.hive/configuration.json`, env vars).
- Hive MCP examples: `hive/examples/templates/*/mcp_servers.json`.
- NAT serve: `workflows/nms_alarm_query/README.md`.
