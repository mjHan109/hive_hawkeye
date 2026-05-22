# Step 34 — 실 DB 배치 채점 + AI 신뢰도 동적 산출

## Scope

1. **실 DB 알람 배치 채점** (`batch_db_eval.py`): NMS DB에서 실제 알람 번들을 가져와 EXAONE 분석 → GPT-4o-mini judge → dataset.jsonl 누적.
2. **AI 신뢰도 동적 산출** (`confidence_score.py` + `app.py`): dataset.jsonl 품질 통계 기반 모델별 신뢰도를 계산해 Hawkeye 대시보드에 반영.

---

## Area ④: batch_db_eval.py

### 설계

```
NMS DB (EVENT_STATE + EVENT_HIST)
    ↓ _fetch_bundle_compact_local()
번들 텍스트
    ↓ EXAONE 2.4B (http://127.0.0.1:8081)
한국어 분석 응답
    ↓ GPT-4o-mini judge
gpt4o 채점 (5차원)
    ↓
dataset.jsonl 누적 + batch_db_eval_{ts}.json
```

### 사용법

```bash
python scripts/eval/batch_db_eval.py               # 1번들, 24h 윈도우
python scripts/eval/batch_db_eval.py --count 3     # 3회 (1h/6h/24h 윈도우)
python scripts/eval/batch_db_eval.py --hours 6     # 6h 윈도우 단일 실행
python scripts/eval/batch_db_eval.py --query "현재 L1 알람 요약해줘"
```

### 의존성

- `NMS_DATABASE_URL` 환경변수 필수 (없으면 exit 1)
- `OPENAI_API_KEY` 권장 (없으면 응답만 저장, 채점 생략)
- EXAONE 서버 `http://127.0.0.1:8081` 구동 중이어야 함

### DB 연결 경로

`nms_alarm_query.nms_db.session.run_query` → `pick_recent_critical_sql` / `pick_count_by_type_sql` / `pick_event_context_sql` → `_build_compact_bundle` (interpret.py에서 임포트)

### 출력 레코드 형식

```json
{
  "scenario_id": "DB-20260522_134500-00",
  "type": "realdb",
  "bundle": "...",
  "response": "...",
  "model": "exaone",
  "keyword_pass": null,
  "gpt4o": { "overall": 4.6, "hallucination": false, ... }
}
```

---

## Area ⑤: AI 판단 신뢰도 동적 산출

### 문제

기존 `_judgment_to_audit_record` 에서 `"confidence": 81` 하드코딩 → 모델 품질 개선이 UI에 반영되지 않음.

### 해결

**`confidence_score.py`**: dataset.jsonl에서 모델별 통계 계산 후 `model_confidence.json` 생성.

```
confidence = round(overall_avg / 5.0 × 100 × (1 - hallucination_rate))
```

**Step 33 기준 결과**:

| 모델 | 건수 | overall_avg | 환각률 | 신뢰도 |
|------|------|-------------|--------|--------|
| exaone | 63 | 4.69 | 0.0% | **94%** |
| gpt-4o-mini | 629 | 4.66 | 0.0% | **93%** |
| unknown | 308 | 4.60 | 0.65% | **91%** |
| **default** | — | — | — | **93%** |

**`app.py` 수정**: `_load_model_confidence()` → `_MODEL_CONFIDENCE` 모듈 레벨 로드 → `_judgment_to_audit_record` 동적 적용.

평가 데이터가 쌓일수록 자동으로 Hawkeye 신뢰도 배지가 업데이트됨.

### 사용법

```bash
# 신뢰도 점수 재계산 (weekly cron 권장)
python scripts/eval/confidence_score.py

# 결과 확인
cat scripts/eval/results/model_confidence.json
```

---

## 검증

- `confidence_score.py`: 1,000건 dataset.jsonl 처리, model_confidence.json 정상 생성
- `batch_db_eval.py`: 구문 검증 완료. 실 DB 연결 시 `NMS_DATABASE_URL` 설정 필요
- `app.py`: 구문 검증 완료. `model_confidence.json` 부재 시 default 81로 graceful fallback

---

## Next Step → Step 35

1. `batch_db_eval.py` 실 DB 연동 테스트 (NMS_DATABASE_URL 설정 후 실행)
2. `finetune_prep.py --rewrite` 실행 → medium 186건 GPT-4o 재작성 → fine-tuning 데이터셋 최종 생성
3. EXAONE 파인튜닝 실험 (NeMo Customization 또는 llama.cpp LoRA)
