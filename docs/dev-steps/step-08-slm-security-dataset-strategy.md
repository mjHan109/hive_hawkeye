# Step 08 — SLM 기반 보안 관측 데이터셋 전략 + 프로젝트 Next Steps

## 1. 배경 및 목적

SLM(Small Language Model, 예: Phi-3 mini)을 활용해 NMS 보안 이벤트를  
효율적으로 탐지(관측)하고 요약·전달하는 파이프라인 설계.

현 프로젝트(Hive + NAT)와의 연결점:
- NAT 툴이 반환하는 `summary_ko`·`rows` 데이터가 바로 SLM 학습용 "원시 입력"
- Hive queen의 분류 로직 → SLM 라벨링 기준의 업무 구현체
- 협소 태스크 NAT 설정(Step 07 Phase 4-A) → 태스크별 데이터 수집 단위

---

## 2. 아키텍처 개요

```
[NMS 이벤트 로그]
      ↓
[NAT 툴 호출 → Observation JSON]   ← 현재 구현
      ↓
[정규화 레이어]                     ← Step 08 Phase A: 스키마 확정
      ↓
[라벨링 (Rule + Manual 검증)]       ← Step 08 Phase B: 라벨 파이프라인
      ↓
[SLM (Phi-3 mini)]                 ← Step 08 Phase C: 추론 연동
      ↓
[요약 / 원인 분석 / 대응 가이드]
```

---

## 3. 데이터 단위 스키마 (최소 정의)

### 3-1. 입력 구조

```json
{
  "raw_input": {
    "source": "nms_event | syslog | perf_metric",
    "event_id": "string",
    "occur_dt": "ISO8601",
    "equipment_id": "string",
    "equipment_type": "string",
    "alarm_name": "string",
    "raw_text": "string"
  }
}
```

### 3-2. 출력 구조 (라벨링 대상)

```json
{
  "labels": {
    "severity": "critical | warning | info",
    "event_type": "network | system | security | application",
    "root_cause": "resource_shortage | config_error | external_attack | unknown",
    "impact_scope": "single_device | service | multi_service",
    "action_guide": "string (업무 문장, 100자 이내)"
  }
}
```

### 3-3. Severity 기준 (명확한 규칙 기반)

| Severity | 조건 |
|----------|------|
| critical | EVENT_LEVEL=1 이고 RECOVER_YN='N' (미복구) |
| warning | EVENT_LEVEL=1 이고 RECOVER_YN='Y', 또는 EVENT_LEVEL=2 |
| info | EVENT_LEVEL >= 3 또는 시스템 이벤트 단순 상태 변화 |

### 3-4. Root Cause 기준

| 원인 코드 | 탐지 조건 (Rule 기반) |
|-----------|----------------------|
| resource_shortage | CPU/메모리 연관 알람명 패턴 (`CPU_HIGH`, `MEM_OVER` 등) |
| config_error | 설정 변경 직후 발생 (SYS_EVENT 내 설정 변경 이벤트와 시간 교차) |
| external_attack | 외부 IP 연관 알람, 비정상 트래픽 패턴 |
| unknown | 위 조건 미해당 |

---

## 4. 데이터 확보 전략 (3단계)

### 단계 1 — 내부 로그 + 룰 기반 라벨링 (즉시 가능)

- **소스:** NAT 툴 `nat-traces.jsonl` 의 Observation JSON
- **방법:** 위 3-3, 3-4 규칙으로 자동 라벨링 스크립트 작성
- **목표:** 최소 500 샘플 (초기 검증용)

### 단계 2 — 사람 검증 샘플 축적 (2주 단위 반복)

- NAT 툴 응답 중 `root_cause=unknown` 케이스를 우선 추출
- 담당자가 라벨 검토 → `verified: true` 플래그 추가
- 목표: 검증 샘플 200개 이상 확보 시 Few-shot 구성 가능

### 단계 3 — SLM Few-shot 또는 파인튜닝

- 검증 샘플로 Phi-3 mini에 Few-shot prompting 적용
- 파인튜닝은 검증 샘플 1,000개 이상 시 검토

---

## 5. 현 프로젝트에서 즉시 가능한 Next Steps

### Phase A: 데이터 스키마 확정 및 정규화 스크립트 (1~2일)

| 번호 | 작업 | 파일 |
|------|------|------|
| A-1 | `nat-traces.jsonl` → 위 스키마로 변환하는 Python 스크립트 | `scripts/normalize_traces.py` |
| A-2 | 룰 기반 자동 라벨링 함수 (severity, event_type) | `scripts/label_events.py` |
| A-3 | 결과 저장 포맷: `data/labeled/YYYY-MM-DD.jsonl` | 디렉토리 생성 |

### Phase B: Hive queen에 분류 로직 추가 (2~3일, Step 07 Phase 4-B 이후)

- queen 지침에 `severity`, `event_type` 1차 분류 → NAT 라우팅 기준으로 활용
- 분류 결과를 `meta` 필드에 포함해 gateway 응답에 전달

```json
{
  "message": "...",
  "meta": {
    "severity": "critical",
    "event_type": "network",
    "nat_config_used": "query"
  }
}
```

### Phase C: SLM 추론 연동 (별도 서버, 1주)

- llama.cpp `llama-server` 로 Phi-3 mini 실행 (현재 인프라 재사용)
- NAT anomaly.yml 의 결과를 SLM에 추가 입력 → `action_guide` 생성
- 연동 포인트: `gateway/stub.py` 또는 Hive 별도 worker node

---

## 6. RAG vs 파인튜닝 선택 기준

| 기준 | RAG 선택 | 파인튜닝 선택 |
|------|----------|--------------|
| 데이터 가용성 | 라벨 샘플 < 500 | 라벨 샘플 ≥ 1,000 |
| 응답 일관성 요구 | 낮음 | 높음 (자동화 알림) |
| 도메인 특화 정도 | NMS 표준 용어 | 사내 알람명·장비 코드 특화 필요 시 |

**현 단계 권장:** 라벨 파이프라인(Phase A) → Few-shot RAG → 데이터 축적 후 파인튜닝 검토.

---

## 7. 선행 조건 (Step 07 Phase 4-A 완료 후)

- `nat-traces.jsonl` 에 협소 태스크별 trace 축적 필요 (query / log / anomaly 구분)
- `project` 필드로 trace 분류 이미 설정됨 (`nms-query`, `nms-log`, `nms-anomaly`)
- normalize 스크립트는 `project` 필드 기준으로 `event_type` 1차 추론 가능

---

## 8. 다음 스텝 문서

- **Step 07 Phase 4-A 결과:** `docs/dev-steps/step-07a-narrow-task-config-results.md` (검증 후)
- **Step 07 Phase 4-B 결과:** `docs/dev-steps/step-07b-gateway-hive-wiring-results.md` (Hive 연동 후)
- **Step 08 Phase A 결과:** `docs/dev-steps/step-08a-normalize-label-pipeline-results.md`
