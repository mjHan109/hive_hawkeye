# hive_proj — Claude Code instructions

## Project goal (option 2)

**Hive** is the orchestration, monitoring, and multi-entrypoint layer; **NeMo Agent Toolkit (NAT)** is the NMS query and tool-execution layer. For architecture and role split, see `docs/hive-nat-option2-analysis-and-claude-setup.md`.

Reference material is copied under `docs/nemo-notification-reference/` (source: `nemo-openai-notification-agent`).

**Runnable NAT workflows** (tool registrations, YAML, gateways) live under `workflows/`, imported from the sibling `../noti` tree. See `docs/workflows-import-from-noti.md` for exclusions and the **single** NAT config at `workflows/nms_alarm_query/configs/config.yml` (`llms.agent_llm` is for `nat serve` / `react_agent`, separate from Hive orchestration).

**Hive ↔ NAT integration (implementation order):** `docs/hive-nat-integration-roadmap.md` — phases 0–4, HTTP vs MCP, env layout, Claude handoff checklist.

**User UI vs Hive (who sees what):** `docs/architecture-user-vs-ops-paths.md` — `web_nat_chat` → NAT for simple Q&A; Hive for webhooks, batch, and ops (not mandatory for end-user browser).

**Phased implementation (Claude + agent teams):** `docs/implementation-phases-claude-agent-teams.md` — Phase 0–5 checklists, agent ownership, `dev-steps` handoff.

---

## Development steps (follow in order)

After each step **ends**, create or update `docs/dev-steps/step-NN-<short-title>.md` with:

- Scope (what was done)
- Summary of design/code/config changes
- How it was verified and the outcome (QA agent or manual)
- Known limits and what to do in the next step

### Step 1 — Repo layout, docs, Claude settings aligned

- **Do**: Align `.claude/settings.json`, `.claude/agents/`, `CLAUDE.md`, and reference docs; sketch directories that match the Hive/NAT boundary.
- **Do not**: Commit real DB connection strings or API keys; large unrelated refactors.

### Step 2 — NAT tool layer scaffolding

- **Do**: Draft `nat`/workflow or package layout per `docs/nemo-notification-reference/`; state read-only DB and API boundaries.
- **Do not**: Write to production DB; ship all 15 tools at once—start with a minimal verifiable set.

### Step 3 — Hive integration points

- **Do**: Follow `docs/hive-nat-integration-roadmap.md`: verify NAT alone (Phase 0), freeze a minimal JSON contract (`docs/contracts/` if added), then wire Hive → NAT (HTTP tool or MCP bridge per roadmap).
- **Do not**: Skip `nat serve` verification; do not commit `.env`; avoid `pip install -e .` at `hive/` root (use Hive `quickstart.sh`).

### Step 4 — NC_NOTI / gateway integration design

- **Do**: Use `docs/nc-noti-gateway-integration.md` — webhook vs chat, payload mapping to `04-API` spec, timeouts, auth, checklist.
- **Do not**: Change production routing without documentation and validation.

### Step 5 — Integration testing and hardening

- **Do**: Failure cases (timeouts, NAT 5xx, LLM hallucination) and fallbacks; cost and logging requirements.
- **Do not**: `rm -rf`, bulk destructive deletes, or store secrets in plain text.

---

## Agent roles

| File | Role |
|------|------|
| `.claude/agents/developer_agent.md` | Implementation and integration |
| `.claude/agents/qa_agent.md` | Tests and checklists |
| `.claude/agents/debugging_agent.md` | Root-cause analysis and reproduction |

Multi-agent (experimental agent teams) is enabled via `env` in `.claude/settings.json`. Use `/status` to confirm settings are loaded.
