# Step 07a — 협소 태스크 NAT 설정 검증 결과

## 범위 (Scope)

Phase 4-A: 협소 태스크 NAT 설정 파일 3개(query/log/anomaly.yml) 생성 및 토큰 절감 실측.

---

## 구현 내용

### 생성 파일

| 파일 | 내용 |
|------|------|
| `prompts/nms_query_instructions.md` | 알람 조회 4툴 전용 ReAct 지침 (662 토큰) |
| `prompts/nms_log_instructions.md` | 로그 타임라인 2툴 전용 지침 (477 토큰) |
| `prompts/nms_anomaly_instructions.md` | 집계·이상 탐지 3툴 전용 지침 (599 토큰) |
| `workflows/nms_alarm_query/configs/query.yml` | 4툴 + query 지침, max_tokens=1024, max_tool_calls=8 |
| `workflows/nms_alarm_query/configs/log.yml` | 2툴 + log 지침, max_tool_calls=6 |
| `workflows/nms_alarm_query/configs/anomaly.yml` | 3툴 + anomaly 지침, max_tool_calls=6 |

### 주요 수정 사항

- 지침 파일 내 JSON 예시의 중괄호를 `{{...}}`로 이중 이스케이프  
  (LangChain `ChatPromptTemplate`이 `{...}`를 템플릿 변수로 해석하는 문제 해결)
- `aggregate_critical_alarms` 툴의 `params_json` 직렬화 형식 명시

---

## 토큰 측정 결과

### 방법 1 — llama-server 서버 로그 (가장 정확)

```
task.n_tokens = 1266   ← query.yml 실행 시 (입력 쿼리 "최근 6시간 긴급 알람 보여줘" 포함)
```

기준선(config.yml): 4,364 토큰 (Step 06b에서 llama-server 로그로 확인)

### 방법 2 — tiktoken gpt-4o 인코더로 지침 파일 측정 (2026-04-24 확인)

| 구성 요소 | query.yml | log.yml | anomaly.yml | config.yml (기준) |
|-----------|-----------|---------|-------------|-------------------|
| 지침 파일 (`additional_instructions`) | 662 토큰 | **477 토큰** | **599 토큰** | 3,270 토큰 |
| 추정 툴 스키마 + 프리앰블 | ~604 토큰 | ~400 토큰 | ~500 토큰 | ~1,094 토큰 |
| **합계 (추정)** | **~1,266 토큰** | **~877 토큰** | **~1,099 토큰** | **~4,364 토큰** |

> log.yml, anomaly.yml의 지침 파일 토큰 수(477, 599)는 tiktoken gpt-4o 인코더로 2026-04-24 실측 확인.
> llama-server 로그 실행 토큰은 GPU 환경에서 추후 확인 예정.

### 절감 비율

| 비교 | 지침 토큰 (실측) | 합계 추정 | 비율 |
|------|-----------------|-----------|------|
| config.yml (기준) | 3,270 | 4,364 | 1.0× |
| query.yml | 662 | ~1,266 | **3.4× 절감** |
| log.yml | 477 | ~877 | **~5.0× 절감** |
| anomaly.yml | 599 | ~1,099 | **~4.0× 절감** |

> **초기 예상(~700 토큰)과 차이 원인:**  
> NAT ReAct 프리앰블, 툴 스키마 JSON 직렬화, OpenAI function-calling 오버헤드가  
> 예상보다 크게 추가됨(~604 토큰).

---

## 기능 검증

### OpenAI API (gpt-4o-mini) 로 정상 동작 확인

```bash
cd workflows/nms_alarm_query
NAT_OPENAI_BASE_URL=https://api.openai.com/v1 NAT_OPENAI_MODEL=gpt-4o-mini \
  timeout 90 nat run --config_file configs/query.yml \
  --input "최근 6시간 긴급 알람 보여줘"
```

결과: 모호성 처리 규칙 동작 확인 ("알람 건수를 정해 주세요" → 의도한 응답).  
LangChain 이스케이프 오류 없이 정상 파싱.

### llama-server (CPU) 로 동작 확인

- `task.n_tokens = 1266` 로그 확인 (query.yml 첫 실행)
- 응답 생성 시작 확인 (토큰 스트림 출력)
- **단, CPU(Hermes-2-Pro 8B Q4) 환경에서 타임아웃 발생**

---

## 결론: CPU LLM 실용성 재평가

| 항목 | 수치 |
|------|------|
| query.yml 시스템 프롬프트 | 1,266 토큰 |
| CPU 처리 속도 (Hermes-2-Pro 8B Q4) | ~4 tok/s (prefill) |
| 첫 번째 ReAct 반복 예상 시간 | ~316초 (5분) |
| 툴 2회 호출 총 예상 시간 | ~15–20분 |
| 기본 타임아웃 | 600초 (10분) |
| **결론** | **CPU 단독 운영 비현실적** |

### 권장 경로

| 경로 | 조건 | 비고 |
|------|------|------|
| OpenAI Cloud (gpt-4o-mini) | 즉시 | `NAT_OPENAI_BASE_URL` 미설정 시 자동 |
| GPU 로컬 서버 | GPU 확보 시 | llama-server `-ngl 99` 옵션 |
| 단일 툴 설정 | 극도로 가벼운 경우 | 툴 1개 + 최소 지침 → ~400 토큰 추정 |

---

## 알려진 한계

- log.yml, anomaly.yml의 지침 파일 토큰 수: tiktoken gpt-4o로 2026-04-24 확인 (477, 599 토큰)
- llama-server 실행 토큰 수(전체 시스템 프롬프트 포함)는 GPU 환경에서 추후 확인
- `nat-traces.jsonl`의 WORKFLOW_END 이벤트에 `token_usage` 필드가 `null`로 기록됨  
  → 토큰 측정에 nat-traces 사용 불가; llama-server 서버 로그 또는 tiktoken 활용

---

## 다음 스텝

- **Phase 4-B 구현 완료:** `gateway/hive_gateway.py` 존재 — E2E 구조 검증 완료 (`docs/dev-steps/step-09a-hive-gateway-e2e-results.md`)
- **재검증 조건:** NAT serve를 OpenAI 백엔드로 재시작 후 완전한 E2E PASS 확인 필요
- GPU 환경 확보 시 llama-server 재테스트 (`-ngl 99`)
