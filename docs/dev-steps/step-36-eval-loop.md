# Step 36 — 자율 평가 루프

## Scope

cron 기반 자율 평가 루프 구현:
- 매시간 NMS DB 알람 1건 채점 → `dataset.jsonl` 누적
- `confidence_score.py`로 `model_confidence.json` 자동 갱신
- 신뢰도 임계치 이하 시 경고 파일 생성 (`eval_loop_alert.txt`)
- `/api/v1/ai-ops/trust` 응답에 `evalConfidence` / `evalAlert` 필드 추가
- `_MODEL_CONFIDENCE` 정적 로드 → 요청마다 파일 재읽기로 개선

---

## 변경된 파일

| 파일 | 변경 내용 |
|------|-----------|
| `scripts/eval/eval_loop.sh` | 신규 — 채점 → 신뢰도 산출 → 임계치 체크 |
| `scripts/eval/install_cron.sh` | 신규 — cron 등록/제거 스크립트 |
| `workflows/web_nat_chat/src/web_nat_chat/app.py` | `_MODEL_CONFIDENCE` 정적 변수 제거 → `_load_model_confidence()` 호출로 교체; trust 응답에 `evalConfidence`, `evalAlert` 추가 |

---

## 실행 방법

### 1. 환경 파일 생성

```bash
cat > /home/bigeye/mjhan/NeMo/hive_proj/.env.eval <<'EOF'
NMS_DATABASE_URL=mysql+pymysql://user:pass@host:3306/NMC_DB
OPENAI_API_KEY=sk-...
EOF
chmod 600 /home/bigeye/mjhan/NeMo/hive_proj/.env.eval
```

### 2. cron 등록

```bash
bash scripts/eval/install_cron.sh
# 확인
crontab -l | grep eval-loop
```

### 3. 수동 테스트 (DB 없이 신뢰도 재산출만)

```bash
bash scripts/eval/eval_loop.sh --dry
cat scripts/eval/results/eval_loop.log | tail -10
```

---

## 임계치

| 상태 | 조건 | 파일 |
|------|------|------|
| OK | confidence > 75% | alert 파일 없음 |
| WARN | 61% ≤ confidence ≤ 75% | `eval_loop_alert.txt` = `WARN 72` |
| CRIT | confidence ≤ 60% | `eval_loop_alert.txt` = `CRIT 55` |

---

## API 변경

`GET /api/v1/ai-ops/trust` 응답에 추가 필드:

```json
{
  "data": [...],
  "overall": 87,
  "evalConfidence": 91,
  "evalAlert": null
}
```

- `evalConfidence`: `model_confidence.json`의 `default_confidence` (null = 파일 없음)
- `evalAlert`: `"WARN"` / `"CRIT"` / `null`

---

## 제약 및 다음 단계

| 항목 | 상태 |
|------|------|
| NMS_DATABASE_URL 없으면 채점 건너뜀 | 정상 동작 |
| 알림 확장 (Slack/SMS) | `eval_loop.sh` CRIT 분기에 훅 포인트 있음 |
| UI에서 evalAlert 배지 표시 | Step 37 이후 진행 가능 |

## Next → Step 37 — 액션 추천
