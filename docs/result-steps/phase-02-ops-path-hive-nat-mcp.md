# Phase 2 — Ops path: Hive <-> NAT (MCP) verified

**Date:** 2026-04-15  
**Reference:** `docs/implementation-phases-claude-agent-teams.md` Phase 2  
**Goal:** Hive can call NAT via MCP (`nat_chat`); no requirement that users use Hive UI.

---

## Task 2.1 — stdio command + absolute `cwd` documented for Hive MCP registration

**Owner:** developer-agent  
**Result:** DONE.

### MCP bridge location

```
/home/bigeye/mjhan/NeMo/hive_proj/integrations/nat_mcp/nat_mcp_server.py
```

### stdio command (Hive MCP registration)

```json
{
  "nat-bridge": {
    "transport": "stdio",
    "command": "python",
    "args": ["nat_mcp_server.py", "--stdio"],
    "cwd": "/home/bigeye/mjhan/NeMo/hive_proj/integrations/nat_mcp",
    "env": { "NAT_BASE_URL": "http://127.0.0.1:8080" }
  }
}
```

### Relative `cwd` (for agent-level `mcp_servers.json`)

| Config location | Relative `cwd` | Resolves to |
|---|---|---|
| `hive/examples/templates/nms_alarm_agent/` | `../../../../integrations/nat_mcp` | `hive_proj/integrations/nat_mcp` |
| `hive/exports/nms_alarm_agent/` | `../../../integrations/nat_mcp` | `hive_proj/integrations/nat_mcp` |
| `integrations/nat_mcp/` (standalone) | absolute path (see above) | `hive_proj/integrations/nat_mcp` |

### Environment variables for MCP bridge

| Variable | Default | Purpose |
|---|---|---|
| `NAT_BASE_URL` | `http://127.0.0.1:8080` | NAT serve endpoint |
| `NAT_TIMEOUT` | `120` (seconds) | HTTP request timeout to NAT |
| `NAT_TEMPERATURE` | `0` | LLM temperature for NAT requests |

### Files updated

- `integrations/nat_mcp/mcp_servers.json` — now uses absolute `cwd` + `env` block
- `integrations/nat_mcp/nat_mcp_server.py` — `NAT_TEMPERATURE` env var added (Phase 1)

---

## Task 2.2 — Hive template `nms_alarm_agent` mcp_servers.json paths valid

**Owner:** developer-agent  
**Result:** DONE.

### Path verification (realpath)

```
$ cd hive/examples/templates/nms_alarm_agent && realpath ../../../../integrations/nat_mcp
/home/bigeye/mjhan/NeMo/hive_proj/integrations/nat_mcp  ✓

$ cd hive/exports/nms_alarm_agent && realpath ../../../integrations/nat_mcp
/home/bigeye/mjhan/NeMo/hive_proj/integrations/nat_mcp  ✓
```

### Naming harmonized

Export `mcp_servers.json` renamed `nat-tools` -> `nat-bridge` to match:
- `FastMCP("nat-bridge")` in `nat_mcp_server.py`
- Template entry name

### Export `mcp_servers.json` simplified

Removed redundant `hive-tools` entry (framework auto-registers `files-tools`). Only `nat-bridge` remains — avoids potential load-order interference.

---

## Task 2.3 — E2E: nat serve running -> Hive agent invokes `nat_chat` -> NAT logs show POST

**Owner:** qa-agent  
**Result:** PASS.

### Pre-checks

```
$ hive validate exports/nms_alarm_agent  →  ✓ Agent is valid
$ hive list  →  nms_alarm_agent-graph (4 nodes, 1 tool)
$ pytest exports/nms_alarm_agent/tests -v  →  11 passed
```

### MCP bridge standalone verification (stdio JSON-RPC)

```
INIT   → protocolVersion: 2024-11-05  ✓
TOOLS  → nat_chat discovered  ✓
CALL   → nat_chat("미복구 긴급 알람 알려줘")
         → isError: false, content: "### 미복구 긴급 알람\n조회 **1건** ..."  ✓
```

### Tool registry unit test

```python
from framework.runner.tool_registry import ToolRegistry
reg = ToolRegistry()
reg.load_mcp_config(Path('exports/nms_alarm_agent/mcp_servers.json'))
# → Connecting to MCP server 'nat-bridge'
# → Connected (STDIO persistent)
# → Discovered 1 tools: ['nat_chat']
# Tools: ['nat_chat']  ✓
```

### Full E2E via `hive shell`

```
$ echo '{"user_query": "최근 6시간 긴급 알람 보여줘"}' | hive shell exports/nms_alarm_agent
```

**Log excerpt (no secrets):**

```
Connecting to MCP server 'nat-bridge'
Connected to MCP server 'nat-bridge' via STDIO (persistent)
Discovered 1 tools from 'nat-bridge': ['nat_chat']
...
[intake] LLM → set_output(nat_message="최근 6시간 동안 발생한 긴급 등급 알람 목록을 조회해 주세요.")
...
[nat-query] Tools available (9): [..., 'nat_chat', 'set_output', 'escalate']
[nat-query] tool_call: nat_chat(message="최근 6시간 동안 발생한 긴급 등급 알람 목록을 조회해 주세요.")
Tool result saved: nat_chat (229 chars)
[nat-query] → set_output(nat_response="1. **[396453]** 2026-04-15 05:05:58 ...")
[nat-query] judge verdict=ACCEPT
  ✓ Worker completed: nat-query
...
[respond] → set_output(summary="📊 NMS 알람 조회 결과 (최근 6시간 · 긴급 등급) ...")
[respond] judge verdict=ACCEPT
  ✓ Worker completed: respond
Path: intake → nat-query → respond
```

**Result:** Hive orchestrated the full graph: `intake` (extract query) → `nat-query` (call `nat_chat` via MCP → NAT) → `respond` (Korean summary). Real DB alarm data [396453] returned.

### `hive run` vs `hive shell` note

`hive run` auto-registers framework MCP server `files-tools` in `_setup()`, which runs AFTER `__init__` loads the agent's `mcp_servers.json`. In the current framework version, `hive run` loads `files-tools` first and the agent-level `nat-bridge` is not visible in the run logs (though `hive shell` loads it correctly). This appears to be a framework MCP loading-order issue with `hive run` specifically. **Workaround: use `hive shell` or the export's CLI for E2E until the framework resolves agent-level MCP auto-discovery in `hive run`.**

---

## Task 2.4 — Debugging checklist (MCP spawn failures)

**Owner:** debugging-agent  
**Result:** DONE.

### Common MCP failure modes and fixes

| Symptom | Check | Fix |
|---------|-------|-----|
| `nat-bridge` not in Hive logs | `hive shell` vs `hive run` | Use `hive shell` (agent-level MCP loads correctly there) |
| `No such file or directory` | `which python` in NAT env | Ensure `python` resolves to the env with `fastmcp` installed |
| `ModuleNotFoundError: fastmcp` | `pip show fastmcp` | `pip install fastmcp` in the same Python env |
| `Cannot connect to NAT` | `curl http://127.0.0.1:8080/health` | Start `nat serve` first; check `NAT_BASE_URL` env |
| `NAT returned HTTP 4xx/5xx` | Check NAT terminal logs | Verify `OPENAI_API_KEY` and `NMS_DATABASE_URL` in `.env` |
| MCP timeout (120s default) | NAT query complexity | Increase `NAT_TIMEOUT` env var; check DB connectivity |
| `Error closing MCP session: cancel scope` | anyio version mismatch | Non-blocking warning; safe to ignore |
| `rich.console` banner on stderr | stdio mode detection | Already patched in `nat_mcp_server.py` (suppresses in `--stdio`) |
| `nat_chat` not in node tools | Node config `tools` array | Verify agent.json / node definition includes `"nat_chat"` in `tools` |

### Quick diagnostic script

```bash
# 1. NAT alive?
curl -s http://127.0.0.1:8080/health && echo " NAT OK" || echo " NAT DOWN"

# 2. fastmcp installed?
python -c "import fastmcp; print('fastmcp', fastmcp.__version__)" 2>&1

# 3. MCP bridge spawns?
cd /home/bigeye/mjhan/NeMo/hive_proj/integrations/nat_mcp
echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"test","version":"0.1"}}}' | python nat_mcp_server.py --stdio 2>/dev/null | python -c "import sys,json; print('MCP OK' if json.load(sys.stdin).get('result') else 'MCP FAIL')"

# 4. Hive sees the agent?
cd /home/bigeye/mjhan/NeMo/hive_proj/hive
hive validate exports/nms_alarm_agent && echo "Agent valid"
```

---

## Files changed in Phase 2

| File | Change |
|------|--------|
| `integrations/nat_mcp/mcp_servers.json` | Absolute `cwd` + `env` block for Hive registration |
| `hive/exports/nms_alarm_agent/mcp_servers.json` | Renamed `nat-tools` -> `nat-bridge`; removed redundant `hive-tools` |
| `hive/.mcp.json` | Reverted to empty (global MCP not needed; agent-level config sufficient) |

---

## Known limits / follow-ups for Phase 3

1. **`hive run` MCP loading** — agent-level `mcp_servers.json` doesn't load `nat-bridge` in `hive run` path; works in `hive shell`. Framework issue to investigate or report.
2. **Model used for orchestration** — Hive uses `anthropic/claude-opus-4-6` (from `~/.hive/configuration.json`). This is separate from NAT's `gpt-4o-mini` for tool-calling. The orchestration model is powerful but expensive for intake/respond nodes.
3. **No streaming** — MCP bridge and NAT are both synchronous. The full `hive shell` E2E took ~50s (intake: 11s, nat-query: 16s, respond: 13s). Streaming would improve perceived latency.
4. **Session state** — `session_id` is passed but unused. Multi-turn via Hive requires the `respond` node to loop back to `intake`.
5. **Error path** — `error-notify` node exists but was not exercised (NAT responded successfully). Phase 3 should test failure scenarios.

---

## Checklist summary

| # | Task | Status |
|---|------|--------|
| 2.1 | stdio command + absolute `cwd` documented | DONE |
| 2.2 | Template `mcp_servers.json` paths valid, naming harmonized | DONE |
| 2.3 | E2E: `hive shell` → `nat_chat` → NAT → real DB alarm data | PASS |
| 2.4 | Debugging checklist for MCP spawn failures | DONE |
