"""EXAONE-3.5-2.4B-Instruct LoRA 파인튜닝.

사전 요구사항:
  pip install transformers>=4.40 peft>=0.10 datasets trl accelerate bitsandbytes

사용법:
  # CPU (느림, 검증용)
  python scripts/finetune/train_lora.py --data results/finetune_chatml_20260522_165047.jsonl

  # GPU 있을 경우
  python scripts/finetune/train_lora.py \\
      --data results/finetune_chatml_20260522_165047.jsonl \\
      --device cuda --batch-size 4

출력:
  scripts/finetune/output/  — LoRA 어댑터 (adapter_model.safetensors 등)
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[2]
DEFAULT_DATA = REPO / "scripts/eval/results"
DEFAULT_OUTPUT = Path(__file__).parent / "output"
MODEL_ID = "LGAI-EXAONE/EXAONE-3.5-2.4B-Instruct"


# ── 데이터 로드 ──────────────────────────────────────────────────────────────

def load_chatml_dataset(path: Path):
    """ChatML JSONL → HuggingFace Dataset."""
    from datasets import Dataset

    records = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            messages = obj.get("messages", [])
            # ChatML 형식: system / user / assistant 메시지 → 단일 text 필드로 합산
            text = ""
            for m in messages:
                role = m["role"]
                content = m["content"]
                if role == "system":
                    text += f"<|system|>\n{content}\n"
                elif role == "user":
                    text += f"<|user|>\n{content}\n"
                elif role == "assistant":
                    text += f"<|assistant|>\n{content}\n"
            records.append({"text": text.strip()})

    return Dataset.from_list(records)


# ── LoRA 설정 ─────────────────────────────────────────────────────────────────

def build_lora_config():
    from peft import LoraConfig, TaskType

    return LoraConfig(
        task_type=TaskType.CAUSAL_LM,
        r=8,
        lora_alpha=16,
        lora_dropout=0.05,
        # 대상 레이어: EXAONE Llama-계열 attention 가중치
        target_modules=["q_proj", "v_proj", "k_proj", "o_proj"],
        bias="none",
    )


# ── 학습 ─────────────────────────────────────────────────────────────────────

def train(args: argparse.Namespace) -> None:
    try:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer, TrainingArguments
        from peft import get_peft_model
        from trl import SFTTrainer
    except ImportError as e:
        log.error("패키지 미설치: %s", e)
        log.error("실행: pip install transformers peft datasets trl accelerate")
        sys.exit(1)

    # 데이터 로드
    data_path = Path(args.data)
    if not data_path.is_absolute():
        data_path = REPO / "scripts/eval/results" / data_path
    if not data_path.exists():
        # 가장 최근 finetune_chatml_*.jsonl 자동 선택
        matches = sorted((REPO / "scripts/eval/results").glob("finetune_chatml_*.jsonl"))
        if not matches:
            log.error("학습 데이터 없음. finetune_prep.py 먼저 실행하세요.")
            sys.exit(1)
        data_path = matches[-1]
        log.info("데이터 자동 선택: %s", data_path.name)

    log.info("데이터 로드: %s", data_path)
    dataset = load_chatml_dataset(data_path)
    log.info("학습 샘플 수: %d", len(dataset))

    # 모델 로드
    device_map = "auto" if args.device == "cuda" else "cpu"
    log.info("모델 로드: %s (device=%s)", MODEL_ID, args.device)
    tokenizer = AutoTokenizer.from_pretrained(MODEL_ID, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    load_kwargs: dict = {"trust_remote_code": True, "device_map": device_map}
    if args.device == "cuda":
        load_kwargs["torch_dtype"] = torch.float16

    model = AutoModelForCausalLM.from_pretrained(MODEL_ID, **load_kwargs)

    # LoRA 적용
    lora_config = build_lora_config()
    model = get_peft_model(model, lora_config)
    model.print_trainable_parameters()

    # 학습 설정
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    training_args = TrainingArguments(
        output_dir=str(output_dir),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        gradient_accumulation_steps=max(1, 8 // args.batch_size),
        learning_rate=2e-4,
        warmup_ratio=0.05,
        lr_scheduler_type="cosine",
        logging_steps=10,
        save_steps=50,
        save_total_limit=2,
        fp16=(args.device == "cuda"),
        dataloader_num_workers=0,
        report_to="none",
        optim="adamw_torch",
    )

    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=dataset,
        args=training_args,
        dataset_text_field="text",
        max_seq_length=512,
    )

    log.info("학습 시작...")
    trainer.train()

    # 어댑터 저장
    model.save_pretrained(str(output_dir))
    tokenizer.save_pretrained(str(output_dir))
    log.info("LoRA 어댑터 저장: %s", output_dir)


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="EXAONE-3.5-2.4B LoRA 파인튜닝")
    parser.add_argument(
        "--data",
        default="",
        help="ChatML JSONL 경로 (생략 시 최근 finetune_chatml_*.jsonl 자동 선택)",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help=f"어댑터 저장 경로 (기본: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--device",
        default="cpu",
        choices=["cpu", "cuda"],
        help="학습 디바이스 (기본: cpu)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=1,
        dest="batch_size",
        help="배치 크기 (CPU=1, GPU=4 권장)",
    )
    parser.add_argument(
        "--epochs",
        type=int,
        default=3,
        help="학습 에폭 수 (기본: 3)",
    )
    args = parser.parse_args()
    train(args)
