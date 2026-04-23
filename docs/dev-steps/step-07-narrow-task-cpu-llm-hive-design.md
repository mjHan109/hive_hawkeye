# Step 07 — CPU 협소 태스크 LLM 설계 + Hive 완전 연동

## 개요

Step 06/06b에서 확인한 병목 (4,364 토큰 시스템 프롬프트 → CPU 타임아웃)을 해결하고,  
미완성인 **NC_NOTI → Hive → NAT** 이벤트 알림 경로를 완성하기 위한 구체 설계.

---

## 1. As-Is 구조 (현재 문제점)

```
[사용자 브라우저]
    ↓ HTTP
[web_nat_chat :8082]
    ↓ POST /v1/chat/completions (직접)
[NAT nat serve :8080]  ← 15 툴 + 4364 토큰 system prompt
    ↓ OpenAI API
[LLM (로컬 llama-server :8081 or OpenAI Cloud)]

[NC_NOTI 이벤트]
    ↓ HTTP
[gateway/stub.py :8900]
    ↓ POST /v1/chat/completions (NAT 직접 — Hive 우회!)
[NAT nat serve :8080]

[Hive :4200]
    - hive shell에서만 nat-bridge MCP 동작
    - hive run에서는 agent-level MCP 미로드 (알려진 버그)
    - gateway → Hive 연결 없음
```

### 현재 구조의 핵심 문제

| 문제 | 원인 |
|------|------|
| CPU에서 타임아웃 (600s 초과) | 시스템 프롬프트 4,364 토큰 / 배치 처리 ~3–5 tok/s → 18분 소요 |
| NC_NOTI 알림이 Hive를 거치지 않음 | `stub.py`가 NAT HTTP에 직접 POST |
| `hive run` 자동화 불가 | agent-level MCP (`nat-bridge`) 미로드 버그 |

---

## 2. To-Be 구조 (협소 태스크 분리)

### 핵심 아이디어

하나의 15-툴 ReAct 에이전트 대신 **각 역할에 특화된 소형 NAT 설정**을 여러 개 운영.  
각 설정은 3–5개 툴 + 최소 지침 파일 → 시스템 프롬프트 **1,200–1,300 토큰** (실측치).

```
[NC_NOTI 이벤트 / 사용자 채팅]
        ↓
[gateway/stub.py :8900]      [web_nat_chat :8082]
        ↓ POST /v1/hive/alarm      ↓ (기존 유지, 직접 NAT도 허용)
[Hive :4200]  ←──────────────────────────────────
        │  WebhookServer (aiohttp)
        │  graph 실행 → queen이 태스크 분류
        │
        ├─ [Query NAT  :8081]  ← nat serve query.yml     (알람 조회 담당)
        ├─ [Log NAT    :8082]  ← nat serve log.yml       (로그 해석 담당)
        └─ [Anomaly NAT:8083]  ← nat serve anomaly.yml   (이상 탐지 담당)
              ↓ OpenAI API
        [로컬 llama-server :8090]  (또는 OpenAI Cloud)
```

---

## 3. NAT 설정 분리 설계

### 3-1. 토큰 예산표

| 설정 파일 | 담당 툴 (수) | additional_instructions | 툴 정의+프리앰블 | 합계 (실측) |
|-----------|-------------|------------------------|---------|------|
| `query.yml` | 알람 조회 (4개) | 662 토큰 | ~604 토큰 | **1,266 토큰** ✓ |
| `log.yml` | 로그 해석 (2개) | 477 토큰 | ~400 토큰 | **~900 토큰** (추정) |
| `anomaly.yml` | 집계·이상 탐지 (3개) | 599 토큰 | ~450 토큰 | **~1,050 토큰** (추정) |

(기준: 15툴 + 3270토큰 지침 = **4,364 토큰** → query.yml 1,266 토큰으로 **3.4배 절감**)

> **주의:** 예상(~700 토큰)보다 실제 측정값이 크게 나왔다(1,266 토큰).  
> 원인: NAT ReAct 프리앰블 + 툴 스키마 직렬화 + OpenAI function-calling 오버헤드.  
> CPU(Hermes-2-Pro 8B Q4) 기준 1,266 ÷ 4 tok/s = **5분**이므로 툴 2–3회 호출 시 타임아웃 불가피.

### 3-2. 역할 배분

**query.yml** — 실시간 알람 조회
```
툴: get_recent_critical_alarms
    get_recent_critical_alarms_per_mch
    get_recent_critical_alarms_keyset
    list_unrecovered_critical_alarms
```

**log.yml** — 로그 타임라인 해석
```
툴: get_nms_log_pseudo_trace
    get_sys_events_recent
```

**anomaly.yml** — 집계·이상 탐지·상관관계
```
툴: aggregate_critical_alarms
    count_critical_alarms_by_equipment_type
    get_corr_if_perf
```

나머지 툴 (`get_event_uact_history`, `get_notifications_for_event`, `get_mch_snapshot`,  
`get_availa_fault_recent`, `get_perf_mch_recent`, `get_mail_send_history`)은  
**별도 `ops.yml`** 로 묶거나 필요 시 해당 설정에 추가.

### 3-3. 지침 파일 분리

현재 `prompts/nms_alarm_react_additional_instructions.md` (2,785 토큰)를 세 파일로 분리:

```
prompts/
  nms_alarm_react_additional_instructions.md   ← 현행 (보존)
  nms_query_instructions.md                    ← 새로 작성 (~250 토큰)
  nms_log_instructions.md                      ← 새로 작성 (~180 토큰)
  nms_anomaly_instructions.md                  ← 새로 작성 (~200 토큰)
```

각 파일에 포함할 내용:
- **공통 (모든 파일):** 응답 언어 규칙 (한국어), ReAct 기계 파싱 레이블, 내부 구현 용어 비노출
- **query 전용:** 조회 툴 인자 형식 (`hours`, `limit`, `event_levels` 등), 모호성 처리
- **log 전용:** 타임스탬프 해석, 로그 타임라인 요약 형식
- **anomaly 전용:** `aggregate_critical_alarms`의 `params_json` 포맷, 이상 판단 기준

---

## 4. 협소 태스크 시스템 구동 방법

### 4-1. NAT 서버 3개 병렬 기동

```bash
# 터미널 1: 알람 조회
cd workflows/nms_alarm_query
set -a && source .env && set +a
export NAT_OPENAI_BASE_URL=http://127.0.0.1:8090/v1
nat serve --config_file configs/query.yml --port 8081

# 터미널 2: 로그 해석
nat serve --config_file configs/log.yml --port 8082

# 터미널 3: 집계·이상
nat serve --config_file configs/anomaly.yml --port 8083
```

### 4-2. llama-server (공유 추론 서버)

세 NAT 인스턴스가 동일한 `llama-server`를 공유 사용. 포트 8090으로 분리:

```bash
./llama.cpp/build/bin/llama-server \
  -m /경로/모델.gguf \
  --host 0.0.0.0 --port 8090 \
  -ngl 0 -t 8 -c 4096 \
  -a nms-agent
```

- 시스템 프롬프트 실측 1,266 토큰 → `-c 4096`으로 충분
- 3–5 tok/s 기준 프롬프트 처리: 1,266 ÷ 4 ≈ **316초 (5분)** + 툴 2회 = 15분 예상 → **CPU 타임아웃 해결 안 됨**
- 실용 경로: GPU 확보 or OpenAI Cloud 사용 (NAT_OPENAI_BASE_URL 미설정 시 자동 회귀)

---

## 5. Hive 연동 설계 (Phase 4 완성)

### 5-1. Hive 웹훅 구조 확인

Hive는 `hive/core/framework/runtime/webhook_server.py`에 aiohttp 기반 내장 웹훅 서버를 가짐.  
`agent_runtime.py`에서 entry point spec에 webhook 타입이 있으면 자동 시작.  
수신된 요청 → `EventBus` → queen 실행 그래프 트리거.

### 5-2. As-Is Phase 3 갭 (stub.py)

```python
# gateway/stub.py 현재 (Phase 3)
NAT_BASE_URL = os.getenv("NAT_BASE_URL", "http://127.0.0.1:8080")
# ... NAT에 직접 POST /v1/chat/completions
# Hive를 전혀 거치지 않음 → 오케스트레이션 없음
```

### 5-3. To-Be Phase 4: gateway → Hive 웹훅

```
[NC_NOTI 이벤트]
    ↓ POST /v1/hive/alarm
[gateway/stub.py]
    ↓ 1) 알람 페이로드 → Hive 웹훅 URL로 전달
[Hive WebhookServer :8085]
    ↓ 2) EventBus → queen 트리거
[Hive queen]
    ↓ 3) 알람 유형 분류 → 적절한 NAT 설정 선택
    ↓ 4) nat_chat MCP 도구 호출 (nat-bridge)
[NAT nat serve (query/log/anomaly.yml)]
    ↓ 5) LLM 추론 + 툴 호출
[llama-server or OpenAI]
    ↓ 6) 결과 반환
[Hive queen]
    ↓ 7) 결과 정형화 → gateway 응답
[gateway/stub.py]
    ↓ 8) { message, fallback_used, meta } 반환
[NC_NOTI]
```

### 5-4. gateway/stub.py 변경 핵심

```python
# Phase 4 변경점
HIVE_BASE_URL = os.getenv("HIVE_BASE_URL", "http://127.0.0.1:4200")
HIVE_WEBHOOK_PATH = os.getenv("HIVE_WEBHOOK_PATH", "/webhook/nms-alarm")

# NAT에 직접 POST 대신 Hive 웹훅으로 전달
response = await client.post(
    f"{HIVE_BASE_URL}{HIVE_WEBHOOK_PATH}",
    json={
        "alarm_text": prompt,
        "template_message": template_message,
        "severity": severity,
        "equipment_id": equipment_id,
        # ... NC_NOTI 필드
    },
    timeout=GATEWAY_HIVE_TIMEOUT,
)
```

### 5-5. Hive 그래프 설정 (nms_alarm_graph)

Hive agent의 `triggers.json`에 웹훅 entry point 추가:
```json
{
  "nms-alarm-trigger": {
    "trigger_type": "webhook",
    "path": "/webhook/nms-alarm",
    "methods": ["POST"]
  }
}
```

queen 지침에 추가할 라우팅 로직:
- `"알람 조회"` / `"최근 N시간"` / `"미복구"` → NAT query.yml (:8081)  
- `"로그"` / `"타임라인"` / `"이벤트 추적"` → NAT log.yml (:8082)  
- `"집계"` / `"이상"` / `"비교"` / `"성능 상관"` → NAT anomaly.yml (:8083)

---

## 6. `hive run` MCP 버그 우회 방안

**현상:** `hive run`에서 agent-level `nat-bridge` MCP가 미로드 → NAT 도구 호출 불가  
**정상 동작:** `hive shell`에서만 작동 (Phase 2 검증 완료)

**우회 옵션 (우선순위 순):**

| 옵션 | 방법 | 비고 |
|------|------|------|
| A) `hive shell` 유지 | 운영 아니고 개발/검증에만 | 즉시 가능 |
| B) HTTP 직접 호출 | nat_chat MCP 대신 queen이 `httpx`로 NAT `/v1/chat/completions` 직접 POST | MCP 우회, NAT HTTP 호환 유지 |
| C) 세션 API 경유 | Hive REST API (`POST /api/sessions`) + `initial_prompt`로 queen 실행 | Hive 프레임워크 유지 |
| D) 버그 픽스 대기 | Hive 개발팀이 agent-level MCP 로드 수정 | |

**단기 권장:** 옵션 B — gateway가 NAT HTTP를 직접 쓰되 Hive는 `web_nat_chat` 내 분기 라우팅으로 태스크를 선택. Hive를 오케스트레이션 레이어로 완전 활용하는 것은 옵션 C 또는 D 이후.

---

## 7. 구현 파일 목록 및 순서

### Phase 4-A: 협소 태스크 NAT 설정 (Hive 없이 CPU 성능 개선)

| 순서 | 파일 | 작업 |
|------|------|------|
| 1 | `prompts/nms_query_instructions.md` | 신규 작성 (250 토큰 이하) |
| 2 | `prompts/nms_log_instructions.md` | 신규 작성 (180 토큰 이하) |
| 3 | `prompts/nms_anomaly_instructions.md` | 신규 작성 (200 토큰 이하) |
| 4 | `workflows/nms_alarm_query/configs/query.yml` | 신규 (4 툴 + query instructions) |
| 5 | `workflows/nms_alarm_query/configs/log.yml` | 신규 (2 툴 + log instructions) |
| 6 | `workflows/nms_alarm_query/configs/anomaly.yml` | 신규 (3 툴 + anomaly instructions) |
| 7 | `docs/dev-steps/step-07a-narrow-task-config-results.md` | 검증 결과 기록 |

### Phase 4-B: gateway → Hive 웹훅 연동

| 순서 | 파일 | 작업 |
|------|------|------|
| 1 | Hive agent `triggers.json` | webhook entry point 추가 |
| 2 | Hive queen 지침 | NMS 알람 분류·라우팅 로직 추가 |
| 3 | `gateway/stub.py` | Hive 웹훅으로 POST 변경 (옵션 B는 NAT HTTP 직접) |
| 4 | `gateway/.env` | `HIVE_BASE_URL`, `HIVE_WEBHOOK_PATH` 추가 |
| 5 | `docs/dev-steps/step-07b-gateway-hive-wiring-results.md` | 검증 결과 기록 |

---

## 8. 검증 기준

### Phase 4-A 완료 조건

```bash
# 1. llama-server 시작 (모델 로드 확인)
curl -s http://127.0.0.1:8090/v1/models

# 2. query.yml로 NAT 실행 (≤ 3분 응답)
cd workflows/nms_alarm_query
nat run --config_file configs/query.yml \
  --input "최근 6시간 긴급 알람 보여줘" | head -20

# 3. 토큰 사용 확인 (nat-traces.jsonl)
tail -1 nat-traces.jsonl | python3 -c \
  "import json,sys; t=json.load(sys.stdin); print(t.get('token_usage',{}))"
# → prompt_tokens < 1500 이면 3.4배 절감 성공 (실측 1266)
```

### Phase 4-B 완료 조건

```bash
# 1. Hive 웹훅 수신 확인
curl -X POST http://127.0.0.1:4200/webhook/nms-alarm \
  -H "Content-Type: application/json" \
  -d '{"alarm_text":"장비 A 긴급 알람 발생"}'
# → Hive queen이 질의 분류 후 NAT 호출 → 응답 반환

# 2. gateway E2E 확인
curl -X POST http://127.0.0.1:8900/v1/hive/alarm \
  -H "Content-Type: application/json" \
  -d '{"alarm_name":"LINK_DOWN","equipment_id":"EQ001","template_message":"링크 다운"}'
# → {"message":"...", "fallback_used":false, "meta":{...}}
```

---

## 9. 알려진 한계 및 전제 조건

- **llama-server 공유 병렬 처리:** 세 NAT 인스턴스가 동일 llama-server를 공유하면 동시 요청 시 직렬화됨. 운영 환경에서는 NAT 인스턴스별 전용 포트 분리 또는 큐 필요.
- **`hive run` MCP 버그:** Phase 4-B의 Hive 완전 연동을 위해서는 `hive shell` 또는 HTTP 직접 호출 방식 사용. 버그 픽스 전까지 자동화 제한.
- **`nms_alarm_react_additional_instructions.md` 분리:** 분리 전 내용 검토 필요 — ReAct 파싱 규칙·언어 규칙이 복잡하게 얽혀 있어 단순 삭제 시 기능 저하 가능.
- **OpenAI 클라우드 회귀:** `NAT_OPENAI_BASE_URL` 미설정 시 기존 OpenAI 경로로 자동 복귀 (config.yml 기본값).
- **Hive 웹훅 포트 충돌:** `nat serve` 기본 포트 8080과 Hive 웹훅 서버 포트가 겹치지 않게 확인 필요 (Hive :4200, 웹훅 내장 서버 :8085 권장).

---

## 10. 다음 스텝 문서

- **Phase 4-A 결과:** `docs/dev-steps/step-07a-narrow-task-config-results.md`
- **Phase 4-B 결과:** `docs/dev-steps/step-07b-gateway-hive-wiring-results.md`
