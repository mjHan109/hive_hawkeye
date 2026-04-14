# Step 04: Hive integration points (Step 3 in CLAUDE.md)

## Scope

Followed `docs/hive-nat-integration-roadmap.md` phases 0–2:
- Phase 0: Verified NAT standalone (`nat validate`, `nat serve`, curl test).
- Phase 1: Froze Hive↔NAT JSON contract (`docs/contracts/hive-nat-v1.md`).
- Phase 2: Created MCP bridge + Hive agent template wiring Hive → NAT.

## Changes

### Phase 0 — NAT standalone verification

- Reinstalled `nms-alarm-query-workflow` editable from `hive_proj/workflows/nms_alarm_query` (was previously pointing at `noti` tree).
- `nat validate --config_file configs/config.yml` — passed (15 functions, 1 LLM, react_agent).
- `nat serve` on `127.0.0.1:8080` — health check OK, `POST /v1/chat/completions` returned HTTP 200 with Korean response.

### Phase 1 — Contract

- `docs/contracts/hive-nat-v1.md`: Defines the MCP tool `nat_chat` (message + optional session_id → content + usage + nat_model), underlying HTTP contract, and environment variables.

### Phase 2 — MCP bridge and Hive agent

- `integrations/nat_mcp/nat_mcp_server.py`: FastMCP server exposing `nat_chat` tool. Supports STDIO (for Hive) and HTTP (for standalone testing). Forwards to `NAT_BASE_URL/v1/chat/completions`.
- `integrations/nat_mcp/mcp_servers.json`: MCP server registration for reference.
- `hive/examples/templates/nms_alarm_agent/`: Hive agent template with:
  - `agent.json` — 3-node graph (intake → process-alarm → respond), uses `nat_chat` tool.
  - `mcp_servers.json` — registers `nat-bridge` (stdio → `integrations/nat_mcp/`) and `hive-tools`.
  - Two entry points: `start` (chat) and `webhook` (alarm trigger, future use).

## Verification

| Test | Result |
|------|--------|
| `nat validate` | Config valid, 15 functions |
| `nat serve` + curl | HTTP 200, response: `안녕하세요!` |
| MCP bridge direct call (`nat_chat("hello")`) | `content: 안녕하세요!`, usage returned |
| MCP bridge STDIO (`tools/list`) | `nat_chat` tool discovered via JSON-RPC |

## Known limits

- **No DB-backed tool test yet**: `nat serve` was tested with a simple greeting, not a real DB query (requires `NMS_DATABASE_URL`). Phase 0 is satisfied per the roadmap ("HTTP 200 and a coherent assistant message").
- **Hive runtime not tested**: The agent template exists but was not run via `./hive` CLI (requires `quickstart.sh` setup and LLM provider config in `~/.hive/configuration.json`). This is Phase 2 "done when" — deferred to when Hive runtime is configured.
- **FunctionImpl warnings**: NAT logs `No description set for FunctionImpl` for all 15 tools — cosmetic, falls back to instance names.
- **nvidia-nat-mcp not installed**: NAT's own MCP client tool list routes are skipped. Not needed for this integration path.

## Next step

- Run the Hive agent end-to-end (`./hive` with `nms_alarm_agent` template) once Hive quickstart is complete.
- Phase 3 (roadmap): Stub webhook entry point for NC_NOTI.
- Step 4 in CLAUDE.md: NC_NOTI / gateway integration design.
