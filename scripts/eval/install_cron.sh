#!/usr/bin/env bash
# install_cron.sh — eval_loop.sh 를 매시간 cron에 등록
#
# 사용법:
#   bash scripts/eval/install_cron.sh           # 등록
#   bash scripts/eval/install_cron.sh --remove  # 제거

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LOOP_SCRIPT="$REPO/scripts/eval/eval_loop.sh"
CRON_TAG="# hawkeye-eval-loop"
ENV_FILE="$REPO/.env.eval"   # NMS_DATABASE_URL, OPENAI_API_KEY 보관용

REMOVE=0
for arg in "$@"; do [[ "$arg" == "--remove" ]] && REMOVE=1; done

# 기존 등록 항목 제거
crontab -l 2>/dev/null | grep -v "$CRON_TAG" | crontab - || true

if [[ $REMOVE -eq 1 ]]; then
    echo "eval_loop cron 제거 완료."
    exit 0
fi

# .env.eval 파일 없으면 안내
if [[ ! -f "$ENV_FILE" ]]; then
    echo "주의: $ENV_FILE 파일이 없습니다."
    echo "아래 내용으로 생성 후 다시 실행하세요:"
    echo ""
    echo "  NMS_DATABASE_URL=mysql+pymysql://user:pass@host:3306/NMC_DB"
    echo "  OPENAI_API_KEY=sk-..."
    echo ""
    echo "  echo 'NMS_DATABASE_URL=...' > $ENV_FILE"
    echo "  echo 'OPENAI_API_KEY=...'   >> $ENV_FILE"
    echo "  chmod 600 $ENV_FILE"
    exit 1
fi

PYTHON="$(which python3)"

# 매시간 정각에 실행 (로그는 eval_loop.sh 내부에서 results/eval_loop.log로 저장)
CRON_LINE="0 * * * * set -a && . $ENV_FILE && set +a && bash $LOOP_SCRIPT >> /dev/null 2>&1 $CRON_TAG"

(crontab -l 2>/dev/null; echo "$CRON_LINE") | crontab -

echo "cron 등록 완료:"
echo "  $CRON_LINE"
echo ""
echo "확인: crontab -l | grep eval-loop"
