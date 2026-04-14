# Step 01: Claude setup and reference documentation bootstrap

## Scope

- Claude Code project configuration for Hive **option 2** development (Hive orchestration + NAT tool layer).
- Local copy of NeMo notification agent reference docs with provenance recorded.

## Changes

- `.claude/settings.json`: SessionStart with `conda activate py311`, `permissions`, multi-agent `env`.
- `.claude/agents/`: `developer_agent.md`, `qa_agent.md`, `debugging_agent.md` (subagent definitions).
- `CLAUDE.md`: Development steps and requirement to write `docs/dev-steps/` after each step.
- `docs/nemo-notification-reference/`: Full copy of `nemo-openai-notification-agent` plus `README.md`.
- `docs/hive-nat-option2-analysis-and-claude-setup.md`: Architecture analysis and settings summary.

## Verification

- `python3 -m json.tool .claude/settings.json` to validate JSON.
- In Claude Code, `/status` to confirm settings load and hook behavior (requires Conda and `py311` locally).

## Issues and limits

- Requested path `nemo-smart-notification-agent` was missing; `nemo-openai-notification-agent` was used as the copy source.
- SessionStart hook needs a working Conda install and matching env name; on failure, prefer `.claude/settings.local.json`.

## Next step

- NAT tool-layer scaffolding and Hive integration interface draft (`CLAUDE.md` Steps 2–3).
