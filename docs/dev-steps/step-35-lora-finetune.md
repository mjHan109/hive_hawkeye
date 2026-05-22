# Step 35 — EXAONE LoRA 파인튜닝 준비

## Scope

dataset.jsonl 1,000건 기반 고품질 학습 데이터를 생성하고,
EXAONE-3.5-2.4B-Instruct LoRA 파인튜닝 스크립트를 작성.

---

## 학습 데이터 현황

| 티어 | 건수 | 기준 |
|------|------|------|
| good (즉시 사용) | **400건** | overall ≥ 4.5, 환각 없음 |
| medium (GPT-4o 재작성 후 사용) | **186건** | 3.5 ≤ overall < 4.5, 환각 없음 |
| bad (제외) | 1건 | overall < 3.5 또는 환각 |

### 생성된 파일

```
scripts/eval/results/
  finetune_chatml_20260522_165047.jsonl   # ChatML 포맷 (llama.cpp / HuggingFace)
  finetune_alpaca_20260522_165047.jsonl   # Alpaca 포맷 (선택)
```

### medium 186건 재작성 (OPENAI_API_KEY 필요)

```bash
export OPENAI_API_KEY=sk-...
python scripts/eval/finetune_prep.py --rewrite
# → good 400건 + rewritten ~180건 = ~580건 학습 데이터
```

---

## LoRA 파인튜닝 파이프라인

### 파일

| 파일 | 역할 |
|------|------|
| `scripts/finetune/train_lora.py` | HuggingFace + PEFT LoRA 학습 스크립트 |
| `scripts/finetune/setup.sh` | 패키지 설치 + 데이터 확인 |

### 설치 및 실행

```bash
# 1. 환경 설치
bash scripts/finetune/setup.sh

# 2. CPU 검증 실행 (느림 — 학습 흐름 확인용)
python scripts/finetune/train_lora.py

# 3. GPU 서버 이관 후
python scripts/finetune/train_lora.py --device cuda --batch-size 4 --epochs 3
```

### LoRA 설정

| 파라미터 | 값 | 이유 |
|----------|-----|------|
| `r` | 8 | 소규모 데이터 (400건)에 적합 |
| `lora_alpha` | 16 | r의 2배 관례 |
| `target_modules` | q/k/v/o_proj | attention 레이어 집중 |
| `batch_size` | 1 (CPU) / 4 (GPU) | 메모리 제약 |
| `epochs` | 3 | 과적합 방지 |
| `max_seq_length` | 512 | 번들 + 응답 토큰 수 |

### 출력

```
scripts/finetune/output/
  adapter_model.safetensors   # LoRA 가중치 (수십 MB)
  adapter_config.json
  tokenizer.json, ...
```

### GGUF 변환 (llama.cpp 서빙용)

학습 완료 후 어댑터를 베이스 모델에 병합 → GGUF 변환:

```bash
# 어댑터 병합
python -c "
from transformers import AutoModelForCausalLM, AutoTokenizer
from peft import PeftModel

base = AutoModelForCausalLM.from_pretrained('LGAI-EXAONE/EXAONE-3.5-2.4B-Instruct')
model = PeftModel.from_pretrained(base, 'scripts/finetune/output')
model = model.merge_and_unload()
model.save_pretrained('scripts/finetune/merged')
AutoTokenizer.from_pretrained('LGAI-EXAONE/EXAONE-3.5-2.4B-Instruct').save_pretrained('scripts/finetune/merged')
"

# GGUF 변환 (llama.cpp convert-hf-to-gguf.py 필요)
python llama.cpp/convert_hf_to_gguf.py scripts/finetune/merged \
    --outtype q4_k_m --outfile models/exaone/EXAONE-3.5-2.4B-NMS-FT-Q4_K_M.gguf
```

---

## OpenAI Fine-tuning (`openai_finetune.py`) — ❌ 불가 (2026-05 기준)

> **OpenAI 정책 변경**: 신규 조직의 파인튜닝 학습 완전 종료.
> "Fine-tuning training is no longer available for new organizations."
> 기존 파인튜닝 모델의 추론은 유지되나 신규 학습 불가.

`openai_finetune.py` 스크립트는 보존 — 향후 정책 변경 또는 대체 제공자(Together.ai, Fireworks.ai 등) 사용 시 재활용 가능.

### 대안 파인튜닝 경로

| 방법 | 조건 | 비고 |
|------|------|------|
| **EXAONE LoRA (GPU)** | GPU 서버 | `train_lora.py` 준비됨 |
| **Together.ai fine-tuning** | API 키 | OpenAI와 유사한 API 구조 |
| **Fireworks.ai fine-tuning** | API 키 | 오픈소스 모델 지원 |
| **CPU LoRA** | 현재 환경 | 매우 느림 (~수일) |

---

## 실 DB 연동 (`batch_db_eval.py`)

```bash
export NMS_DATABASE_URL="mysql+pymysql://user:pass@host:3306/NMC_DB"
export OPENAI_API_KEY=sk-...

# 현재 알람 1회 채점
python scripts/eval/batch_db_eval.py

# 3개 시간 윈도우 (1h/6h/24h) 채점
python scripts/eval/batch_db_eval.py --count 3
```

---

## 제약 및 다음 단계

| 항목 | 현황 | 필요 조건 |
|------|------|-----------|
| medium 재작성 | 미완 | `OPENAI_API_KEY` |
| CPU 파인튜닝 | 스크립트 준비됨 | `pip install transformers peft ...` |
| GPU 파인튜닝 | 스크립트 준비됨 | GPU 서버 이관 |
| 실 DB 배치 채점 | 스크립트 준비됨 | `NMS_DATABASE_URL` |
| GGUF 변환 | 방법 문서화 | 학습 완료 후 |

## Next Step → Step 36

1. GPU 서버 또는 OPENAI_API_KEY 확보 후 full fine-tuning 실행
2. 파인튜닝된 모델로 21개 eval 시나리오 재평가 → EXAONE base vs FT 비교
3. GGUF 변환 후 llama.cpp 서버 교체 테스트
