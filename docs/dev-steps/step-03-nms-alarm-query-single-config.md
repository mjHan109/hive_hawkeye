# Step 03: Single NAT config and README (no Ollama / multi-provider split)

## Scope

- One `workflows/nms_alarm_query/configs/config.yml` containing functions, `llms`, `workflow`, and `general`.
- Remove `common_config.yml`, `configs/models/*.yml`, benchmark configs, and per-provider `scripts/*_start.sh`.
- README: drop Ollama-specific instructions; document **Hive vs NAT LLM** separation.
- `web_nat_chat`: simplify `nat_base_url()` (no `NAT_PROFILE` port map).
- Add `scripts/start_nat.sh`.

## Changes

- Merged YAML; default `llms.agent_llm` uses `_type: openai` (OpenAI-**compatible** HTTP API; configure via provider env vars).
- Deleted benchmark scripts tied to removed YAMLs.
- Updated `workflows/web_nat_chat/.env.example` and `docs/workflows-import-from-noti.md`.

## Verification

- `configs/` contains only `config.yml` under `nms_alarm_query/configs/`.
- `python3 -c "import yaml; yaml.safe_load(open('workflows/nms_alarm_query/configs/config.yml'))"` (optional YAML parse).

## Notes

- Hive orchestration (failure handling, routing) is **not** implemented inside this YAML; it is a separate layer when integrated.
