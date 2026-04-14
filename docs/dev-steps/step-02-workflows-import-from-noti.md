# Step 02: Import NeMo NAT workflows from `noti`

## Scope

- Copy NeMo Agent Toolkit workflow packages from `/home/bigeye/mjhan/NeMo/noti` into `hive_proj`, excluding Docker/Ollama-centric runtime files.
- Subsequent edits: single `config.yml`, removed multi-provider YAML/scripts (see Step 03 / `docs/workflows-import-from-noti.md`).

## Changes (initial import)

- `workflows/nms_alarm_query/`, `workflows/web_nat_chat/`, `workflows/teams_nat_adapter/` — rsync from `noti/workflows/` with excludes (`.env`, `egg-info`, `logs`, `*.jsonl`, caches).
- `prompts/nms_alarm_react_additional_instructions.md` — from `noti/prompts/` (referenced via `file://../../../prompts/...` in `configs/config.yml`).
- Removed on import: `ollama_start.sh`, `configs/models/ollama.yml`.

## Verification

- `find workflows -type f | wc -l` — file count OK after excludes.
- `test -f prompts/nms_alarm_react_additional_instructions.md`.

## Next step

- Config consolidation and README cleanup (Hive vs NAT clarification): see current `workflows/nms_alarm_query/README.md` and `docs/workflows-import-from-noti.md`.
