# Implementation phases (Claude Code + agent teams)

Use this document to drive development in order. After each phase, add **`docs/dev-steps/step-XX-*.md`** and tick the checkboxes below.

**Agent roles** (see `.claude/agents/`):

| Phase focus | Primary | Support |
|-------------|---------|---------|
| Code, wiring, configs | `developer-agent` | — |
| Checklists, regression, doc compliance | `qa-agent` | — |
| Logs, 422/5xx, empty LLM, MCP spawn failures | `debugging-agent` | — |

**Settings:** `.claude/settings.json` enables `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS` — use agent teams when parallel work helps; otherwise subagents above are enough.

**North-star doc (must not violate):** `docs/architecture-user-vs-ops-paths.md`

---

## Phase 0 — Architecture compliance audit (read-only + small fixes)

**Goal:** Confirm the repo matches **“user UI → NAT only; Hive for ops/backends.”**

| # | Task | Owner | Done |
|---|------|--------|------|
| 0.1 | Read `docs/architecture-user-vs-ops-paths.md` and list any code paths where **end-user browser** would hit Hive (8787) — there should be **none** for the productized user chat. | qa-agent | [ ] |
| 0.2 | Verify `workflows/web_nat_chat` uses only `NAT_BASE_URL` / `nat_base_url()` → **no Hive API**. If found, document exception or fix. | developer-agent | [ ] |
| 0.3 | Document in `workflows/web_nat_chat/README.md` (short paragraph): **“This is the user-facing path; it does not call Hive.”** | developer-agent | [ ] |
| 0.4 | `nat validate` + `nat serve` smoke from `workflows/nms_alarm_query` per `docs/hive-nat-integration-roadmap.md` Phase 0. | developer-agent | [ ] |

**Exit:** Checkboxes ticked + `docs/dev-steps/step-XX-architecture-audit.md`.

---

## Phase 1 — User path: NAT + `web_nat_chat` stable

**Goal:** Operators can rely on **browser → web_nat_chat → NAT** for Korean Q&A without Hive.

| # | Task | Owner | Done |
|---|------|--------|------|
| 1.1 | `configs/config.yml`: `use_native_tool_calling` / temperature / ReAct errors resolved per last known good (see past `ReActAgentParsingFailedError` notes). | developer-agent | [ ] |
| 1.2 | `integrations/nat_mcp/nat_mcp_server.py`: request payload includes `temperature` where needed. | developer-agent | [ ] |
| 1.3 | Root `.env` + `workflows/nms_alarm_query/.env` documented; no secrets in git (`.gitignore`). | qa-agent | [ ] |
| 1.4 | Manual test: POST chat from `web_nat_chat` → 200 + plausible answer (DB optional). | qa-agent | [ ] |

**Refs:** `workflows/nms_alarm_query/README.md`, `docs/workflows-import-from-noti.md`

**Exit:** dev-step doc + QA note on latency and model.

---

## Phase 2 — Ops path: Hive ↔ NAT (MCP) verified

**Goal:** **Hive** can call **NAT** via MCP (`nat_chat`); no requirement that **users** use Hive UI.

| # | Task | Owner | Done |
|---|------|--------|------|
| 2.1 | `integrations/nat_mcp/`: stdio command + **absolute `cwd`** documented for Hive MCP registration. | developer-agent | [ ] |
| 2.2 | Hive template `hive/examples/templates/nms_alarm_agent/` (if present): `mcp_servers.json` paths valid from Hive’s working directory. | developer-agent | [ ] |
| 2.3 | E2E: `nat serve` running → Hive agent run (or Queen test) invokes `nat_chat` → NAT logs show POST. | qa-agent | [ ] |
| 2.4 | On failure: `debugging-agent` checklist — MCP spawn, `PATH`, `fastmcp`, `NAT_BASE_URL`. | debugging-agent | [ ] |

**Refs:** `docs/contracts/hive-nat-v1.md`, `docs/hive-nat-integration-roadmap.md` Phase 2

**Exit:** dev-step + screenshot or log excerpt in doc (no secrets).

---

## Phase 3 — Webhook stub (NC_NOTI-shaped → orchestration)

**Goal:** HTTP entry that matches **`docs/nc-noti-gateway-integration.md`** without touching production NC_NOTI yet.

| # | Task | Owner | Done |
|---|------|--------|------|
| 3.1 | Implement minimal **stub** (e.g. FastAPI under `hive_proj/gateway/` or agreed path): `POST` body compatible with NeMo sample in `docs/nemo-notification-reference/docs/04-API-스펙-및-폴백.md` §1 (or subset). | developer-agent | [ ] |
| 3.2 | Stub either forwards to Hive session/trigger API **or** enqueues and returns `202` — **document chosen behavior** in stub README. | developer-agent | [ ] |
| 3.3 | `curl` test + timeout behavior per `docs/nc-noti-gateway-integration.md` §5. | qa-agent | [ ] |

**Refs:** `docs/hive-nat-integration-roadmap.md` Phase 3, `docs/nc-noti-gateway-integration.md`

**Exit:** dev-step + example `curl` without real DB secrets.

---

## Phase 4 — Production gateway & NC_NOTI contract

**Goal:** Align with C++ team: URL, auth, `X-Request-Id`, fallback to `template_message` on failure.

| # | Task | Owner | Done |
|---|------|--------|------|
| 4.1 | Replace stub with **secured** endpoint (auth header or mTLS design — config only if code not ready). | developer-agent | [ ] |
| 4.2 | Response JSON matches **`message` / `fallback_used` / `meta`** expectations. | qa-agent | [ ] |
| 4.3 | Runbook paragraph for operators (Korean or English) in `docs/` or `gateway/README.md`. | developer-agent | [ ] |

**Refs:** `docs/nc-noti-gateway-integration.md` §4–§7

**Exit:** CAB/sign-off note in dev-step (no prod deploy without approval).

---

## Phase 5 — Hardening & observability (CLAUDE Step 5)

**Goal:** Failure modes covered; correlation IDs; no PII in logs.

| # | Task | Owner | Done |
|---|------|--------|------|
| 5.1 | Matrix: NAT 5xx, timeout, empty LLM, DB down — expected behavior + user-visible message. | qa-agent | [ ] |
| 5.2 | Correlation: `X-Request-Id` from stub through NAT trace / Hive run id (where applicable). | developer-agent | [ ] |
| 5.3 | Confirm `architecture-user-vs-ops-paths.md` still holds after changes. | qa-agent | [ ] |

**Refs:** `CLAUDE.md` Step 5

**Exit:** `docs/dev-steps/step-XX-hardening.md`

---

## How to run this in Claude Code

1. Paste: **“Follow `docs/implementation-phases-claude-agent-teams.md`; start at Phase 0; stop after each phase and write `docs/dev-steps/`.”**
2. `/status` — confirm `.claude/settings.json` and permissions.
3. For parallel tasks (e.g. doc audit + NAT smoke), enable **agent teams** if your Claude build supports it (`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`).

## Document map

| Document | Role |
|----------|------|
| `docs/architecture-user-vs-ops-paths.md` | **Must-check** each phase for UX/Hive split |
| `docs/hive-nat-integration-roadmap.md` | NAT/Hive technical phases |
| `docs/nc-noti-gateway-integration.md` | C++/webhook |
| `docs/contracts/hive-nat-v1.md` | Hive ↔ NAT MCP |
