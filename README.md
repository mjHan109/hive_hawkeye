# NMS Alarm Intelligence

NMS(네트워크 관리 시스템) 알람을 자연어로 조회·분석하는 AI 에이전트 플랫폼.  
**Hive**(오케스트레이션)와 **NeMo Agent Toolkit / NAT**(툴 실행)을 결합하고,  
로컬 LLM(llama.cpp) 또는 OpenAI API를 선택적으로 사용합니다.

---

## 주요 기능

| 기능 | 설명 |
|------|------|
| 자연어 알람 조회 | "지난 24시간 긴급 알람 보여줘" → DB 조회 후 한국어 응답 |
| 협소 태스크 분리 | query / log / anomaly 3개 전용 NAT 설정 (토큰 3.4배 절감, 실측) |
| 로컬 LLM 지원 | llama.cpp `llama-server` 연동 (GPU 권장; CPU는 속도 제한으로 타임아웃 가능) |
| 웹 채팅 UI | `web_nat_chat` — 브라우저에서 NAT에 직접 질의 |
| NC_NOTI 웹훅 | gateway → Hive → NAT 이벤트 알림 경로 |
| SLM 데이터셋 파이프라인 | NAT trace → 정규화 → 자동 라벨링 → SLM 학습용 데이터 생성 |

---

## 아키텍처

```
[사용자 브라우저]          [NC_NOTI 이벤트]
      │                          │
      ▼                          ▼
[web_nat_chat :8082]    [gateway/stub.py :8900]
      │                          │
      │              POST /v1/hive/alarm
      │                          ▼
      └──────────────► [Hive :4200]  (오케스트레이션)
                              │
                 태스크 분류 후 라우팅
                 ┌─────────┬─────────┐
                 ▼         ▼         ▼
          [NAT query] [NAT log] [NAT anomaly]
           :8081       :8082      :8083
                 └────────┬────────┘
                          ▼
                 [llama-server :8090]  (로컬 LLM)
                  또는 OpenAI API
```

---

## 구성 요소

### workflows/nms_alarm_query
NAT 워크플로우 및 협소 태스크 설정.

| 설정 파일 | 담당 툴 | 포트 | 시스템 프롬프트 |
|-----------|---------|------|----------------|
| `configs/config.yml` | 전체 15개 툴 | 8080 | 4,364 토큰 |
| `configs/query.yml` | 알람 조회 4개 | 8081 | **1,266 토큰** (실측) |
| `configs/log.yml` | 로그 타임라인 2개 | 8082 | ~900 토큰 (추정) |
| `configs/anomaly.yml` | 집계·이상 탐지 3개 | 8083 | ~1,050 토큰 (추정) |

### prompts/
NAT 에이전트 지침 파일.

| 파일 | 대상 설정 | 토큰 (tiktoken) |
|------|-----------|------|
| `nms_alarm_react_additional_instructions.md` | config.yml | 3,270 |
| `nms_query_instructions.md` | query.yml | 662 |
| `nms_log_instructions.md` | log.yml | 477 |
| `nms_anomaly_instructions.md` | anomaly.yml | 599 |

### workflows/web_nat_chat
브라우저 기반 채팅 UI. NAT `POST /v1/chat/completions`에 직접 연결.

### gateway/
NC_NOTI 이벤트 수신 → Hive 웹훅 전달. `stub.py`로 로컬 테스트 가능.

### hive/
Hive 오케스트레이션 프레임워크 (서브디렉토리). queen 에이전트가 태스크를 분류하고  
적절한 NAT 인스턴스로 라우팅.

### scripts/ (workflows/nms_alarm_query/scripts/)
SLM 학습용 데이터 파이프라인.

```
nat-traces.jsonl
      │
      ▼ normalize_traces.py
data/normalized/YYYY-MM-DD.jsonl   (run당 1 레코드)
      │
      ▼ label_events.py
data/labeled/YYYY-MM-DD.jsonl      (severity / event_type / root_cause / impact_scope 라벨 포함)
```

---

## 빠른 시작

### 필수 조건

- Python 3.11+, `uv`
- NAT(`nemo-agent-toolkit`) 설치
- DB 접속 정보 (`.env`)

### 1. 환경 변수 설정

```bash
cd workflows/nms_alarm_query
cp .env.example .env
# .env 편집: DB_HOST, DB_USER, DB_PASSWORD, NAT_OPENAI_BASE_URL 등
```

### 2. NAT 서버 기동 (협소 태스크)

```bash
# 알람 조회 전용 (가장 가벼움)
set -a && source .env && set +a
nat serve --config_file configs/query.yml --port 8081

# 로그 분석 전용
nat serve --config_file configs/log.yml --port 8082

# 집계·이상 탐지 전용
nat serve --config_file configs/anomaly.yml --port 8083
```

### 3. 로컬 LLM 사용 (선택)

```bash
# llama-server 실행 (CPU 모드, 포트 8090)
./llama.cpp/build/bin/llama-server \
  -m /경로/모델.gguf \
  --host 0.0.0.0 --port 8090 \
  -ngl 0 -t 8 -c 4096 -a nms-agent

# NAT에 로컬 LLM 연결
export NAT_OPENAI_BASE_URL=http://127.0.0.1:8090/v1
export NAT_OPENAI_MODEL=nms-agent
```

### 4. 웹 채팅 UI

```bash
cd workflows/web_nat_chat
uv run python -m web_nat_chat
# → http://localhost:8082
```

### 5. SLM 데이터 파이프라인

```bash
cd workflows/nms_alarm_query
uv run python scripts/normalize_traces.py   # nat-traces.jsonl → data/normalized/
uv run python scripts/label_events.py       # → data/labeled/  (verified=false)
```

---

## 개발 단계 (Steps)

| Step | 내용 | 문서 |
|------|------|------|
| 01 | 리포지터리 레이아웃·Claude 설정 | `docs/dev-steps/step-01-*` |
| 02 | NAT 워크플로우 임포트 | `docs/dev-steps/step-02-*` |
| 03 | NMS 알람 조회 단일 설정 | `docs/dev-steps/step-03-*` |
| 04 | Hive 통합 포인트 | `docs/dev-steps/step-04-*` |
| 05 | NC_NOTI 게이트웨이 설계 | `docs/dev-steps/step-05-*` |
| 06 | 로컬 LLM (llama.cpp) 연동 | `docs/dev-steps/step-06-*` |
| 07 | 협소 태스크 NAT 설정 + Hive 완전 연동 설계 | `docs/dev-steps/step-07-*` |
| 08 | SLM 보안 관측 데이터셋 전략 | `docs/dev-steps/step-08-*` |

---

## 환경 변수 (주요)

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `NAT_OPENAI_BASE_URL` | `https://api.openai.com/v1` | LLM 엔드포인트 |
| `NAT_OPENAI_MODEL` | `gpt-4o-mini` | 모델 이름 |
| `DB_HOST` | — | NMS DB 호스트 |
| `HIVE_BASE_URL` | `http://127.0.0.1:4200` | Hive 웹훅 서버 |
| `NMS_SCOPE_MCH_ID` | — | 조회 대상 장비 ID 제한 (콤마 구분) |

---

## 라이선스

내부 프로젝트. 외부 배포 시 별도 협의.
