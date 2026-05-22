#!/bin/bash
# EXAONE LoRA 파인튜닝 환경 설치
# 사용: bash scripts/finetune/setup.sh

set -e

echo "[1/3] pip 패키지 설치..."
pip install \
    "transformers>=4.40" \
    "peft>=0.10" \
    "datasets>=2.19" \
    "trl>=0.8" \
    "accelerate>=0.29" \
    "bitsandbytes>=0.43" \
    --quiet

echo "[2/3] 학습 데이터 확인..."
LATEST=$(ls -t scripts/eval/results/finetune_chatml_*.jsonl 2>/dev/null | head -1)
if [ -z "$LATEST" ]; then
    echo "  → 학습 데이터 없음. 생성 중..."
    python scripts/eval/finetune_prep.py
    LATEST=$(ls -t scripts/eval/results/finetune_chatml_*.jsonl | head -1)
fi
COUNT=$(wc -l < "$LATEST")
echo "  → 데이터: $LATEST ($COUNT 건)"

echo "[3/3] 준비 완료."
echo ""
echo "실행 명령:"
echo "  # CPU (검증용, 느림)"
echo "  python scripts/finetune/train_lora.py --data $LATEST"
echo ""
echo "  # GPU 있을 경우"
echo "  python scripts/finetune/train_lora.py --data $LATEST --device cuda --batch-size 4"
