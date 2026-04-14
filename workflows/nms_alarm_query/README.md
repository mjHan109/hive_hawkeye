# `nms_alarm_query` — NMS alarm query (NeMo NAT workflow)

## Hive vs this workflow

- **Hive** (상위 레이어): 워크플로 오케스트레이션, 실패 시 재시도·복구·비용·멀티 엔트리 등 **운영 정책**을 담당할 수 있다. “에러가 나면 원인을 찾아 스스로 고친다”에 가까운 동작은 **Hive 쪽 설정·그래프**에서 정의하는 것이지, 이 폴더의 YAML만으로 자동 치유되지는 않는다.
- **이 패키지 (NAT)**: `@register_function` 도구 + `react_agent`로 **NMS 조회·로그 툴**을 노출하고, `nat serve`로 OpenAI 호환 API를 제공한다. **도구 루프 안에서 쓰는 LLM**은 아래 `configs/config.yml`의 `llms.agent_llm`이다. Hive가 붙으면 “Hive가 NAT HTTP를 호출하는” 식으로 **역할이 분리**된다.

즉, **모델 선택(NAT 내부 LLM)** 과 **장애 시 오케스트레이션(Hive)** 은 별개 축이다.

## Config (single file)

모든 설정은 **`configs/config.yml` 한 파일**에 있다 (구 `common_config.yml` + 모델별 `models/*.yml` 병합).

- `llms.agent_llm`: NeMo NAT에서 쓰는 `_type: openai` 블록은 **OpenAI 호환 API**를 가리킨다 (반드시 OpenAI 사이트일 필요 없음). 엔드포인트·키는 환경 변수로 맞춘다.
- `functions` / `workflow` / `general`: 도구 정의, `react_agent`, 텔레메트리.

`nat validate --config_file configs/config.yml` 로 검증한다.

## 디렉터리 구조

| 경로 | 역할 |
|------|------|
| `src/nms_alarm_query/register.py` | NAT `@register_function` 등록 |
| `src/nms_alarm_query/nms_db/session.py` | `NMS_DATABASE_URL` 로 DB 연결, `run_query` |
| `src/nms_alarm_query/nms_db/sql_templates.py` | Oracle/MySQL 고정 SQL |
| `configs/config.yml` | 단일 설정 (LLM + 함수 + react_agent + telemetry) |
| (저장소 루트) `prompts/nms_alarm_react_additional_instructions.md` | `additional_instructions` (`file://../../../prompts/...`) |

## EVENT_LEVEL (긴급·높음)

- 기본 가정: `EVENT_LEVEL` **긴급 = 1**, **높음 = 2** (`critical_event_level` 기본값 1).
- 여러 등급을 한 번에 보려면 툴 인자에 **`event_levels`** 배열 사용. 예: `{"hours":24,"event_levels":[1,2]}`.

## 툴 요약

1. `get_recent_critical_alarms` — 최근 N시간 긴급 이벤트 (`EVENT_HIST`), 페이지네이션.
2. `get_recent_critical_alarms_per_mch` — MCH_ID별 최신 긴급 이력.
3. `list_unrecovered_critical_alarms` — 미복구 긴급 (`EVENT_STATE`).
4. `count_critical_alarms_by_equipment_type` — 장비 타입별 건수.

그 외 집계·스냅샷·로그 pseudo-trace 등은 `config.yml` 의 `tool_names` 참고.

## 설치

`hive_proj` 저장소 **루트**에서:

```bash
cd /path/to/hive_proj
pip install -e ./workflows/nms_alarm_query
```

(`nvidia-nat` 가 설치된 동일 환경에서 실행.)

### `react_agent` (필수)

```bash
pip install "nvidia-nat[langchain]"
```

`pip` 가 `resolution-too-deep` 이면 [uv](https://github.com/astral-sh/uv) 사용을 권장.

```bash
pip install uv
uv pip install "nvidia-nat[langchain]"
uv pip install -e ./workflows/nms_alarm_query
```

## 환경변수

| 변수 | 필수 | 설명 |
|------|------|------|
| `NMS_DATABASE_URL` | 예 | SQLAlchemy URL (비밀은 커밋 금지) |
| `NMS_SQL_DIALECT` | 아니오 | `oracle`(기본) 또는 `mysql` |
| `OPENAI_API_KEY` 등 | LLM에 따라 | `agent_llm` 이 OpenAI 호환 엔드포인트를 쓸 때 제공자 문서에 따름 |

### NC_WriteLog (pseudo-trace 툴)

| 변수 | 설명 |
|------|------|
| `NMS_LOG_ROOT` | 로그 루트 디렉터리 |
| `NMS_LOG_FILE_GLOBS` | glob (쉼표 구분) |
| `NMS_LOG_MAX_LINES` | 파일당 최대 라인 |
| `NMS_LOG_READ_TIMEOUT_S` | 스캔 타임아웃(초) |

## PoC SQL이 기대하는 테이블·컬럼

현장 DDL이 다르면 `sql_templates.py` 또는 환경 변수로 맞춘다. 자세한 컬럼 목록은 이전 버전과 동일하며 `EVENT_HIST` / `EVENT_STATE` / `MCH_INFO` 조인 규칙을 README 상단 ENV 표와 맞출 것.

### 모델 파싱 오류

- **`422` / 빈 LLM 응답**: `use_native_tool_calling` 과 실제 엔드포인트 동작이 맞지 않으면 발생할 수 있다. 엔드포인트에 맞게 `config.yml` 의 `use_native_tool_calling` 을 조정한다.

## 실행

```bash
cd /path/to/hive_proj/workflows/nms_alarm_query
export NMS_DATABASE_URL="oracle+oracledb://..."   # 또는 .env
nat validate --config_file configs/config.yml
nat run --config_file configs/config.yml --input "최근 6시간 긴급 알람 보여줘"
nat serve --config_file configs/config.yml --host 0.0.0.0 --port 8080
```

또는:

```bash
./scripts/start_nat.sh
```

(`NAT_HOST` / `NAT_PORT` 로 바인딩 조정 가능.)

## DB 드라이버

| URL 예 | 설치 |
|--------|------|
| `mysql+pymysql://...` | 패키지 의존성에 포함 |
| `oracle+oracledb://...` | `pip install -e "./workflows/nms_alarm_query[oracle]"` 등 |

## NAT 툴 시그니처

`nat` 는 툴 함수에 타입 어노테이션이 있어야 스키마를 만든다. 여러 값은 JSON 필드 또는 개별 인자로 맞춘다.
