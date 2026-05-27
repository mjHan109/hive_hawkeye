#!/usr/bin/env bash
# eval_loop.sh — 자율 평가 루프: DB 채점 → 신뢰도 산출 → 임계치 경고
#
# 환경 변수 (필수):
#   NMS_DATABASE_URL   — MySQL 연결 문자열
#   OPENAI_API_KEY     — GPT-4o 채점용 (없으면 채점 생략)
#
# 사용법:
#   bash scripts/eval/eval_loop.sh          # 단일 실행 (cron에서 호출)
#   bash scripts/eval/eval_loop.sh --dry    # DB 연결 없이 신뢰도 재산출만

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${PYTHON:-python3}"
RESULTS_DIR="$REPO/scripts/eval/results"
LOG_FILE="$RESULTS_DIR/eval_loop.log"
THRESHOLD_WARN=75   # confidence% 이하면 WARN
THRESHOLD_CRIT=60   # confidence% 이하면 CRIT

mkdir -p "$RESULTS_DIR"

ts() { date '+%Y-%m-%dT%H:%M:%S'; }

log() { echo "[$(ts)] $*" | tee -a "$LOG_FILE"; }

DRY=0
for arg in "$@"; do [[ "$arg" == "--dry" ]] && DRY=1; done

log "=== eval_loop 시작 ==="

# ── 1. DB 채점 ────────────────────────────────────────────────────────────────
if [[ $DRY -eq 0 ]]; then
    if [[ -z "${NMS_DATABASE_URL:-}" ]]; then
        log "SKIP batch_db_eval: NMS_DATABASE_URL 미설정"
    else
        log "batch_db_eval.py 실행 중..."
        if "$PYTHON" "$REPO/scripts/eval/batch_db_eval.py" --hours 1 >> "$LOG_FILE" 2>&1; then
            log "batch_db_eval.py 완료"
        else
            log "WARN: batch_db_eval.py 실패 (채점 건너뜀, 신뢰도 재산출 계속)"
        fi
    fi
else
    log "[dry] batch_db_eval 건너뜀"
fi

# ── 2. 신뢰도 재산출 ──────────────────────────────────────────────────────────
CONF_JSON="$RESULTS_DIR/model_confidence.json"

if [[ ! -f "$RESULTS_DIR/dataset.jsonl" ]]; then
    log "SKIP confidence_score: dataset.jsonl 없음"
    exit 0
fi

log "confidence_score.py 실행 중..."
"$PYTHON" "$REPO/scripts/eval/confidence_score.py" \
    --output "$CONF_JSON" >> "$LOG_FILE" 2>&1
log "model_confidence.json 갱신 완료: $CONF_JSON"

# ── 3. 임계치 체크 ────────────────────────────────────────────────────────────
CONF_VALUE=$("$PYTHON" -c "
import json, sys
d = json.loads(open('$CONF_JSON').read())
print(d.get('default_confidence', 81))
" 2>/dev/null || echo "81")

log "현재 신뢰도: ${CONF_VALUE}%"

if (( CONF_VALUE <= THRESHOLD_CRIT )); then
    log "CRIT: AI 신뢰도 ${CONF_VALUE}% — 임계치(${THRESHOLD_CRIT}%) 이하. 즉시 점검 필요."
    # 알림 확장 포인트: 여기서 Slack/이메일/SMS 호출 가능
    echo "CRIT ${CONF_VALUE}" > "$RESULTS_DIR/eval_loop_alert.txt"
elif (( CONF_VALUE <= THRESHOLD_WARN )); then
    log "WARN: AI 신뢰도 ${CONF_VALUE}% — 임계치(${THRESHOLD_WARN}%) 이하. 점검 권고."
    echo "WARN ${CONF_VALUE}" > "$RESULTS_DIR/eval_loop_alert.txt"
else
    log "OK: AI 신뢰도 ${CONF_VALUE}%"
    rm -f "$RESULTS_DIR/eval_loop_alert.txt"
fi

log "=== eval_loop 완료 ==="
