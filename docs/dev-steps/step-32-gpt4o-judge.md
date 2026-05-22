# Step 32 — GPT-4o eval judge

## Scope

기존 eval(키워드 매칭)에 GPT-4o-mini 기반 품질 채점을 추가.
실제 제품에는 미투입 — 오프라인 분석·데이터 누적 전용.

---

## Design

```
기존 eval 결과 JSON
        ↓
  judge.py (GPT-4o-mini)
        ├─ clarity / urgency_accuracy / actionability
        ├─ completeness / korean_quality
        ├─ hallucination (bool)
        └─ suggestion (개선 방향)
        ↓
  *_judged.json  — 개별 실행 결과 (gpt4o 필드 추가)
  dataset.jsonl  — 누적 데이터셋 (append)
```

---

## Code Changes

| File | Description |
|------|-------------|
| `scripts/eval/judge.py` | GPT-4o judge 스크립트 (신규) |
| `scripts/eval/run_eval.py` | `--judge`, `--judge-model` 플래그 추가 |

### 사용법

```bash
# 가장 최근 eval 결과를 GPT-4o-mini로 채점
python scripts/eval/judge.py

# 특정 파일 + 상세 출력
python scripts/eval/judge.py results/eval_20260522.json --verbose

# eval 실행 후 자동 채점 (전체 파이프라인)
python scripts/eval/run_eval.py --judge

# 정밀 채점 (gpt-4o)
python scripts/eval/judge.py --model gpt-4o
```

---

## 채점 항목

| 항목 | 설명 |
|------|------|
| `clarity` | 운영자가 즉시 이해할 수 있는 명확성 |
| `urgency_accuracy` | 실제 심각도와 긴급도 표현 일치 |
| `actionability` | 담당자가 조치 방향을 알 수 있는가 |
| `completeness` | 번들 핵심 정보 반영 완전성 |
| `korean_quality` | 한국어 자연스러움·전문성 |
| `hallucination` | 번들에 없는 사실 지어냄 여부 |
| `overall` | 5개 항목 평균 |

---

## 데이터 누적 구조

`results/dataset.jsonl` — append-only, 실행마다 누적:

```jsonl
{"scenario_id":"A-1","type":"single_device_down","bundle":"...","response":"...","keyword_pass":true,"gpt4o":{"clarity":4,"urgency_accuracy":5,...,"overall":4.4}}
```

장기적으로 이 데이터를 활용해:
- 약한 시나리오 유형 패턴 분석
- 시스템 프롬프트 개선 근거
- 향후 fine-tuning 재료

---

## Verification (2026-05-22)

eval_20260520_141612.json (21개 시나리오) 채점 결과:

| 항목 | 평균 |
|------|------|
| clarity | 4.6 |
| urgency_accuracy | 4.6 |
| actionability | **4.4** (최저) |
| completeness | 4.9 |
| korean_quality | **5.0** (최고) |
| overall | **4.7** |
| 환각 | 0건 |

**핵심 발견: actionability 일관적으로 낮음**
21개 시나리오 전부 "조치 방향을 구체적으로 제시할 필요" 제안 →
시스템 프롬프트에 remediation 명시 강화 필요 (Step 33 과제)

**키워드 PASS vs GPT-4o 4.0+: 21/21 vs 21/21**
현재 eval 두 방법이 일치 — 하지만 GPT-4o가 세부 품질 격차를 드러냄
(F-2: actionability 3, completeness 3 — 키워드 기준엔 통과했지만 실제 품질 낮음)

---

## Next Step → Step 33: 프롬프트 개선 루프

1. actionability 약점 분석 → 시스템 프롬프트에 remediation 패턴 강화
2. F-2 케이스 집중 개선
3. 실 DB 알람 데이터 배치 채점 스크립트 추가
