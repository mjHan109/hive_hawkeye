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

## OpenAI Fine-tuning (`openai_finetune.py`) — EXAONE 비교 기준선

GPU 없이 즉시 실행 가능. **gpt-4o-mini를 NMS 도메인 파인튜닝**하여
base gpt-4o-mini vs FT gpt-4o-mini 비교로 "도메인 특화 효과"를 수치화.

### 비용 추정

| 항목 | 수치 |
|------|------|
| 학습 데이터 | 400건 × ~300 토큰 = ~120K 토큰 |
| gpt-4o-mini 학습 비용 | ~$3/1M 토큰 × 3 epoch ≈ **$1.1** |
| eval 비교 (21건 × 2 모델) | ~$0.01 |

### 실행 흐름

```bash
export OPENAI_API_KEY=sk-...

# 1. 학습 (비동기 — 10분~1시간 소요)
python scripts/finetune/openai_finetune.py train --epochs 3

# 2. 완료 확인
python scripts/finetune/openai_finetune.py status --job-id ftjob-xxxxx

# 3. base vs FT 21개 eval 비교
python scripts/finetune/openai_finetune.py eval --model ft:gpt-4o-mini-2024-07-18:org::xxxxx
```

### 결과 저장 위치

| 파일 | 내용 |
|------|------|
| `scripts/finetune/ft_state.json` | job_id, ft_model_id, 완료 시각 |
| `scripts/eval/results/ft_compare_{ts}.json` | 시나리오별 base vs FT 점수 |
| `scripts/eval/results/dataset.jsonl` | 두 모델 응답 누적 |

### 기대 효과

- NMS 규칙(긴급/미복구/Remediation 인용) 준수율 향상
- 도메인 한국어 품질 개선
- EXAONE 파인튜닝 대비 "API 기반 FT"의 품질 차이 파악 가능

> **주의**: 파인튜닝 모델은 OpenAI 호스팅 — 로컬 EXAONE 대체 불가.
> 비교 실험 및 벤치마크 목적으로만 활용.

### 실행 결과 (TODO — OPENAI_API_KEY 설정 후 채울 것)

```
base gpt-4o-mini overall: ?
FT   gpt-4o-mini overall: ?
차이: ?

항목                   base   FT
clarity                ?      ?
urgency_accuracy       ?      ?
actionability          ?      ?
completeness           ?      ?
korean_quality         ?      ?
```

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
