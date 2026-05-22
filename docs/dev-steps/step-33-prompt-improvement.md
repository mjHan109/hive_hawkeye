# Step 33 — 시스템 프롬프트 개선 루프

## Scope

Step 32 eval 데이터(338건) 분석 결과를 근거로 `_SYSTEM_PROMPT`를 개선.  
actionability 약점 및 normal_no_event 환각 두 가지를 대상으로 함.

---

## 문제 분석 (dataset.jsonl 338건 기반)

### 1. actionability 약점

| 유형 | actionability 평균 |
|------|--------------------|
| normal_no_event | 2.69 |
| complex_fault | 3.92 |
| root_cause | 4.00 |
| 전체 평균 | ~4.2 |

**원인**: 시스템 프롬프트에 `[Remediation]` 섹션 참조 규칙이 없어  
모델이 번들에 담긴 조치 가이드를 무시하고 상황만 설명함.  
21개 시나리오 전부 judge suggestion = "조치 방향 명시 필요".

### 2. normal_no_event 환각 (2건)

**원인**: "장비명·IP·이벤트코드를 **반드시** 인용" 규칙이 `[Active] none` 케이스에도 적용되어  
번들에 장비 정보가 없어도 `[장비명 명시 필요]` 같은 placeholder를 생성함.

---

## 프롬프트 변경 내용

### Rule 변경: 인용 조건부화

```diff
- "장비명·IP·이벤트코드를 반드시 인용하세요."
+ "알람이 있으면 장비명·IP·이벤트코드를 반드시 인용하세요."
```

### Rule 7 강화: normal 케이스 환각 방지

```diff
- "7. [Active] none이면 '현재 이상 없음'으로 답변. 번들 범위 밖 추정은 금지."
+ "7. [Active] none이면 '현재 이상 없음'으로만 답변. 장비명·조치·예측 추가는 절대 금지."
```

### Rule 8 신규: Remediation 참조 의무화

```
"8. [Remediation] 섹션이 있으면 해당 이벤트 코드의 조치 방법을 반드시 언급하세요.
   없으면 '담당자 확인 요망'으로 조치 방향을 명시하세요."
```

---

## 코드 변경

| 파일 | 변경 내용 |
|------|-----------|
| `workflows/web_nat_chat/src/web_nat_chat/interpret.py` | `_SYSTEM_PROMPT` 개선 (Rule 7 강화 + Rule 8 신규) |
| `scripts/eval/compare.py` | 동일 프롬프트 동기화 |
| `scripts/eval/expand.py` | 동일 프롬프트 동기화 + `max_tokens` 4000→8000 |

> **동기화 원칙**: eval 스크립트의 `_SYSTEM_PROMPT`는 `interpret.py`와 항상 동일해야 함.  
> 향후 변경 시 세 파일 모두 수정 필요.

### expand.py max_tokens 버그 수정

GPT-4o 시나리오 생성 시 `max_tokens: 4000`이 응답을 잘라 30개 요청에 9개만 생성됨.  
`max_tokens: 8000`으로 증가하여 30개 정상 생성 가능.

---

## 검증 (2026-05-22)

### 개선 전 → 개선 후: EXAONE vs GPT-4o-mini 비교

**비교 조건**: 21개 시나리오, EXAONE 응답(기존 eval) vs GPT-4o-mini 새 응답, GPT-4o-mini judge

| 항목 | EXAONE (기준) | GPT-4o-mini Step 32 | GPT-4o-mini Step 33 | 변화 |
|------|---------------|---------------------|---------------------|------|
| clarity | 4.6 | 4.4 | **4.7** | +0.3 ↑ |
| urgency_accuracy | 4.6 | 4.7 | **4.8** | +0.1 ↑ |
| actionability | 4.4 | 4.5 | **4.5** | = |
| completeness | 4.9 | 4.7 | **4.8** | +0.1 ↑ |
| korean_quality | 5.0 | 5.0 | **5.0** | = |
| **overall** | **4.7** | 4.5 | **4.8** | **+0.3 역전** |

**핵심 성과**:
- GPT-4o-mini가 EXAONE 대비 overall **4.5 → 4.8**로 개선, EXAONE(4.7)을 역전
- GPT-4o-mini 우세 시나리오: A-1, B-2, C-2, H-2, I-2, J-2, K-1, K-2 (8개)
- EXAONE 우세 시나리오: B-1, C-1, F-1, F-2, G-1 (5개)

### C-1 Rule 7 회귀 및 수정

**문제**: Rule 7 초안 "none이면 '현재 이상 없음'만 답변" 적용 시 C-1(utilization_exceed + `[Active] none`)에서 GPT-4o-mini 2.2 → 4.8 급락.

**원인**: `[Active] none`이지만 이력 3건 있는 경우 (복구 완료 상태), "이상 없음만 답변" 강제 시 이력 요약 생략.

**수정**: Rule 7을 "이력 있으면 이력 요약 + 복구/해소 명시, 이력도 없으면 이상 없음만"으로 정밀화 → C-1 2.2 → **4.0** 회복.

### EXAONE 2.4B 재평가 (Step 33 개선 프롬프트 적용)

**조건**: 21개 시나리오, EXAONE 2.4B, GPT-4o-mini judge

| 항목 | Step 32 (기존) | Step 33 (개선) | 변화 |
|------|---------------|----------------|------|
| PASS (키워드) | 18/21 (86%) | **19/21 (90%)** | +1 ↑ |
| clarity | 4.7 | **4.7** | = |
| urgency_accuracy | 4.7 | **4.7** | = |
| actionability | 4.4 | **4.5** | +0.1 ↑ |
| completeness | 4.9 | **4.9** | = |
| korean_quality | 5.0 | **5.0** | = |
| **overall** | 4.7 | **4.7** | = |
| 환각 | 0 | **0** | = |

**실패 케이스**:
- C-2 (`긴급` 누락): L1 active alarm인데 Rule 1 미적용 → EXAONE 특성상 bullet-list 형식 우선
- I-2 (`독립` 누락): 시나리오 키워드 특이성, 두 장비를 독립 장애로 표현 못함

**EXAONE 응답 특성**: 모든 응답이 `**장비명:**`, `* **항목**:` 형식의 markdown bullet-list로 출력 → SMS 평가에서는 이 패턴이 감점 요인이 될 것.

### dataset.jsonl 누적 현황 (2026-05-22 기준)

- 시작: 338건 (Step 32)
- 신규 추가: ~670건 (expand.py 50+회 + compare.py + EXAONE eval)
- 현재 누적: **1,000건** (마일스톤 달성)

### fine-tuning 데이터셋 현황 (finetune_prep.py)

dedup 버그 수정 후 결과:
- 고품질 (overall ≥ 4.5, 환각 없음): **400건** → ChatML/Alpaca 포맷 출력
- 중간 품질 (3.5–4.4, 환각 없음): **186건** → `--rewrite`로 GPT-4o 재작성 가능

---

## Next Step → Step 34

1. 개선 프롬프트 기반 실 DB 알람 배치 채점 스크립트 (`batch_db_eval.py`)
2. Hawkeye AI 판단 신뢰도 점수 (`hawkeye/` 디렉토리)
3. `finetune_prep.py --rewrite` 실행 → 186건 GPT-4o 재작성 → 최종 fine-tuning 데이터셋 생성
