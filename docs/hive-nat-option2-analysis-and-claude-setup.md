# Option 2: Hive + NeMo NAT — Architecture notes and Claude setup

## 1. Why option 2 helps

**Option 2** in `todo.md` splits the two frameworks into **vertical layers**.

| Layer | Responsibility | Expected benefit |
|-------|----------------|------------------|
| **Hive** | Workflow orchestration, recovery/self-evolution on failure, cost/checkpoints, **multi-entry** (Webhook/Chat, etc.) | Operational control under alarm storms and multi-channel entry |
| **NAT** | **Tool execution** via `@register_function` (NMS DB, snapshots, search—aligned with the 15-tool direction) | Reuse domain tools and toolkit conventions; faster PoC |
| **LLM inside Hive nodes** | Per-recipient/channel messaging, Korean summaries | Templates and policy controlled on the Hive side |

To get real value from **automated orchestration**, keep a clear line between what belongs in Hive vs NAT.

- **Fit Hive well**: Entry routing (alarm vs chat), per-step timeouts/retries, cost caps, human-in-the-loop approval, graph/node adjustments on failure.
- **Fit NAT well**: **Concrete data access** to NMS (SQL/API wrappers), per-tool tests, a thin HTTP boundary via `nat serve`.

That split lets NAT changes focus on “tool contracts” and Hive changes on “when to call which tool and how to handle failure.”

## 2. Integration boundaries

1. **Sync/async**: Alarm webhooks may be latency-sensitive—document **separate** NAT call timeouts and Hive node timeouts.
2. **Fallback**: Align with API/fallback rules under `docs/nemo-notification-reference/docs` to avoid clashing with NC_NOTI template fallback.
3. **Security**: DB accounts read-only and least privilege; secrets via environment or a secret manager, not code.

## 3. Recommended layout and artifacts (when implementing)

- `docs/nemo-notification-reference/`: NeMo/NMS rules already copied (baseline).
- `docs/dev-steps/`: Per-step completion notes (see development procedure in this doc and `CLAUDE.md`).
- When Hive project code exists: keep entrypoint config, NAT base URL, and shared JSON schema in one place with a version.

## 4. Claude Code settings in this repo

| Item | Location | Notes |
|------|----------|--------|
| SessionStart | `.claude/settings.json` → `hooks.SessionStart` | On session start: `conda activate py311`, then write PATH to `CLAUDE_ENV_FILE` |
| Permissions | Same file, `permissions` | `deny`: `Bash(rm -rf *)`; `allow`: Read/Edit/Write/Glob/Grep and the listed Bash patterns |
| Multi-agent | Same file, `env` | `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` (experimental agent teams), `CLAUDE_CODE_MAX_TOOL_USE_CONCURRENCY`, `CLAUDE_AUTO_BACKGROUND_TASKS` |
| Subagents | `.claude/agents/*.md` | `developer-agent`, `qa-agent`, `debugging-agent` |

### 4.1 If SessionStart fails

If Conda is not on `PATH` or the env name is not `py311`, the hook may fail. Use `.claude/settings.local.json` for machine-specific commands or adjust Conda init inside the hook.

### 4.2 Permission rules vs tool names

Claude Code tool names must match the official schema. If the main session needs subagent delegation or broader Bash, you may need to **add** rules under `permissions.allow`.

### 4.3 Multi-agent-related env (per official docs)

- **`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS`**: `1` enables [agent teams](https://code.claude.com/en/agent-teams) (experimental).
- **`CLAUDE_CODE_MAX_TOOL_USE_CONCURRENCY`**: Parallelism cap for read-only tools and subagents.
- **`CLAUDE_AUTO_BACKGROUND_TASKS`**: Auto-background long tasks (often used alongside subagents).

See [Environment variables](https://code.claude.com/docs/en/env-vars) for the full list.

## 5. Development steps and documentation (summary)

Follow the per-step **do / do not** list in `CLAUDE.md`. After each step, add a Markdown file under `docs/dev-steps/` so the next session or another agent can pick up context on features, configuration, and verification.
