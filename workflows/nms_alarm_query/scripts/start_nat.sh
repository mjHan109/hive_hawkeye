#!/usr/bin/env bash
# Start nat serve with the single workflow config (configs/config.yml).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
exec nat serve \
  --config_file configs/config.yml \
  --host "${NAT_HOST:-0.0.0.0}" \
  --port "${NAT_PORT:-8080}"
