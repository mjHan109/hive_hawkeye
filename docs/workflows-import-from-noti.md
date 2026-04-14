# Workflow import from `noti`

NeMo Agent Toolkit workflow packages were copied from:

**Source:** `/home/bigeye/mjhan/NeMo/noti` (as `../noti` from this project).

## What was copied

| Path | Description |
|------|-------------|
| `workflows/nms_alarm_query/` | NAT workflow: registered tools, NMS DB helpers, YAML config, scripts. |
| `workflows/web_nat_chat/` | Browser UI gateway to `nat serve`. |
| `workflows/teams_nat_adapter/` | Microsoft Teams ↔ NAT bridge. |
| `prompts/nms_alarm_react_additional_instructions.md` | Extra ReAct instructions (referenced from `configs/config.yml`). |

## What was excluded or removed later

- **Docker / Ollama runtime** at `noti` repo root was not copied.
- **Ollama-only assets** (`ollama_start.sh`, `ollama.yml`) were removed on first import.
- **Consolidated config (current):** `workflows/nms_alarm_query/configs/config.yml` is a **single file** (merged former `common_config.yml` and model overlays). Per-provider `configs/models/*.yml`, benchmark YAMLs, and multi-provider `*_start.sh` scripts were removed; use `scripts/start_nat.sh` and edit `llms.agent_llm` in place if the endpoint changes.

## Relation to `docs/nemo-notification-reference/`

That tree remains a **documentation snapshot** from `nemo-openai-notification-agent`. Runnable NAT code lives under `workflows/`.

## Install (sketch)

From `hive_proj` root:

```bash
pip install -e ./workflows/nms_alarm_query
pip install -e ./workflows/web_nat_chat
```

Copy each workflow’s `.env.example` to `.env` and set `NMS_DATABASE_URL` and LLM credentials per `workflows/nms_alarm_query/README.md`.
