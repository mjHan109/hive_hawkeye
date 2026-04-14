# Hive × NAT — NMS 알람 조회·요약 에이전트 (상세)

이 문서는 발표용 요약(PPTX·HTML)보다 **한 단계 깊게**, `hive_proj`에서의 **Option 2**(Hive 오케스트레이션 + NAT 도구 실행)와 **NMS 알람 에이전트** 구성을 정리한 것이다. 구현·운영·온보딩 시 참고용이다.

---

## 1. 목적과 범위

| 항목 | 설명 |
|------|------|
| **목적** | 사용자의 한국어 질문(예: 미복구 알람, 최근 긴급 알람)에 대해 **Hive**가 흐름을 제어하고, **NAT**(`nat serve`)가 NMS 관련 도구·DB 조회를 수행한 뒤, 사용자에게 **한국어**로 결과를 돌려준다. |
| **범위** | 그래프 구조, MCP 브리지, NAT HTTP 경계, 로컬 실행 절차, 실패·재시도 관점. **프로덕션 DB 쓰기·NC_NOTI 라우팅 변경**은 별도 설계 문서를 따른다. |

관련 상위 문서:

- 아키텍처 개요: `docs/hive-nat-option2-analysis-and-claude-setup.md`
- 통합 로드맵(Phase 0–4): `docs/hive-nat-integration-roadmap.md`
- 저장소 규칙: `CLAUDE.md`

---

## 2. Option 2에서의 역할 분리

### 2.1 한 줄 정의

- **Hive**: 워크플로 **오케스트레이션** — 노드 그래프, 진입점(채팅·웹훅 등), 노드별 LLM·도구 호출, **재시도·타임아웃·실패 분기**, 채널별 메시지 정책.
- **NAT (NeMo Agent Toolkit)**: **도구 실행** — `@register_function`으로 NMS DB/API 등을 도구로 노출하고, `nat serve`로 **OpenAI 호환 HTTP API**를 제공.
- **연결**: Hive 쪽 노드가 **MCP 도구** `nat_chat`으로 질의하면, 중간의 **MCP 브리지**가 NAT에 HTTP POST한다.

### 2.2 왜 나누는가

- 알람 폭주·다중 진입점에서는 **언제 재시도·에스컬레이션할지**가 운영 이슈이고, **SQL/API 스키마**는 도메인 이슈다. 전자는 Hive, 후자는 NAT에 두면 변경 축이 분리된다.
- Hive의 LLM은 **노드별 프롬프트·정책**(한국어 요약, 사용자에게 보여줄 문구)에 쓰이고, NAT 쪽 LLM·ReAct는 **도구 선택·실행**에 쓰이는 구조가 문서상 권장과 맞는다.

### 2.3 Hive가 담당하는 일 (프레임워크 관점)

Hive는 “NMS에 직접 붙는 애플리케이션”이 아니라 **에이전트 런타임·오케스트레이션 층**이다. NMS 알람 유스케이스에서 Hive가 하는 일을 아래처럼 나누어 볼 수 있다.

**그래프 정의와 실행**

- 에이전트 동작은 **유향 그래프**(노드 + 엣지)로 기술된다. Hive의 `GraphExecutor`가 엣지 조건·성공/실패에 따라 **다음 노드로 진행**을 결정하고, 노드 간에는 **공유 상태·버퍼**를 통해 입력·출력 키(`query`, `nat_response`, `final_answer` 등)가 전달된다.
- 비선형 흐름(재시도 루프, 분기, 나중에 확장할 때의 웹훅 전용 경로)을 **그래프로** 표현할 수 있다—실제 업무가 “항상 한 번에 끝나는 직선”이 아니라는 전제에 맞춘다.

**노드(`event_loop`) 안에서의 일**

- Hive에서 실질적인 “작업 단위”는 **`event_loop` 노드**이다. 노드마다 시스템 프롬프트·도구 목록·입출력 키가 정해지고, 그 안에서 LLM이 **여러 턴**에 걸쳐 추론하고, 등록된 도구를 호출하고, `set_output`으로 결과를 쓴다.
- NMS 시나리오에서는 **intake**에서 “무엇을 NAT에 물을지”를 문장으로 정리하고, **NAT 호출 노드**에서 MCP 도구 `nat_chat`만 호출하며, **respond**에서 NAT가 준 텍스트를 사용자에게 맞는 **한국어**로 다듬는 식으로 **역할이 노드 단위로 쪼개진다**.

**도구·MCP 디스패치**

- 노드의 `tools`에 `nat_chat`이 올라가 있으면, Hive 런타임이 **MCP 서버 프로세스**(예: `nat_mcp_server.py --stdio`)와 통신해 도구를 실행한다. Hive 노드는 **NAT의 HTTP URL이나 DB 연결**을 직접 들고 있을 필요가 없고, “도구 이름 + 인자”만 알면 된다. NAT 주소·타임아웃은 MCP 브리지 쪽 환경 변수로 둔다.

**진입점(entry points)**

- `agent.json`의 `entry_points`로 **같은 그래프**에 대해 채팅 시작, 웹훅 등 **서로 다른 진입**을 둘 수 있다. 알람은 채팅과 다른 경로로 들어오는 경우를 나중에 붙일 때 Hive 측에서 “어느 노드부터 돌릴지”를 그래프로만 조정하면 된다.

**재시도·방문 제한·노드 내부 보정**

- 노드별 **`max_retries`**, **`max_node_visits`** 등으로 한 노드에서의 반복·무한 루프를 제한한다. NAT 호출이 일시적으로 실패하면 이 층에서 **재시도**를 소진한 뒤, 그래프 상의 **오류 안내 노드**나 메시지로 넘길 수 있다.
- `event_loop` 안에서는 출력이 기대에 맞지 않을 때 **스스로 다시 시도하는(reflexion)** 패턴이 쓰일 수 있다—이는 **NAT 서버 안의 ReAct**와는 별개로, “Hive 노드가 자기 출력을 검토하고 다시 쓰기”에 가깝다.

**클라이언트 대면(`client_facing`)**

- 사용자와 직접 대화·확인하는 노드에 `client_facing` 등을 둘 수 있다. intake·respond처럼 **질문을 받거나 최종 답을 내는** 노드에 쓰는 설정으로 이해하면 된다.

**런타임 스택(요약)**

- 에이전트는 `AgentRunner` → `AgentRuntime` → 진입점별 **`GraphExecutor`** 로 이어진다. 세션·이벤트·툴 레지스트리(MCP 포함)는 Hive가 **한 번에** 묶어서 관리한다. 즉 “한 번 로드한 에이전트 정의 + MCP 설정” 아래에서 여러 실행이 돌아가도록 하는 것이 Hive의 책임이다.

그래프·노드·런타임의 **원문 개념**은 Hive 쪽 문서 `hive/docs/key_concepts/graph.md`, `hive/docs/agent_runtime.md`를 참고하면 된다.

### 2.4 Hive가 담당하지 않는 일 (NAT 경계)

아래는 **의도적으로 NAT(및 `nat serve` 워크플로)** 에 두는 것이 맞다.

- NMS DB 스키마에 맞는 **쿼리·스냅샷·API 호출**을 `@register_function` 도구로 구현하고 테스트하는 일.
- **`nat serve`**의 `config.yml`, ReAct 에이전트, LLM이 도구를 고르고 파싱하는 동작—HTTP 422·파싱 오류 등은 이 층에서 먼저 다룬다.
- Hive는 NAT 내부 구현을 몰라도 되고, **MCP 도구가 돌려준 문자열**을 다음 노드에서 가공·요약하는 데 집중하면 된다.

---

## 3. 구성 요소와 경로

### 3.1 Hive 에이전트 템플릿

예시 경로: `hive/examples/templates/nms_alarm_agent/`

- `agent.json`: 에이전트 메타데이터, **그래프**(노드·엣지), 진입점 등.
- `mcp_servers.json`: MCP 서버 등록(예: `nat_mcp_server.py` stdio).

### 3.2 그래프(요약)

템플릿의 의도는 다음과 같다(노드 이름은 빌드·커스터마이징에 따라 `intake` / `process-alarm` / `nat-query` 등으로 다를 수 있다).

| 노드 | 역할 |
|------|------|
| **intake** | 사용자 입력 수신, NMS 알람 관련 질의인지 판단, NAT에 넘길 문장 정리. |
| **NAT 호출 노드** (예: `process-alarm`, `nat-query`) | MCP 도구 **`nat_chat`** 로 NAT에 질의, 응답을 `nat_response` 등에 저장. **max_retries** 등으로 재시도. |
| **respond** | NAT 결과를 사용자에게 보여줄 **한국어** 최종 답으로 정리. 도구 이름·내부 식별자는 노출하지 않는 프롬프트가 권장된다. |

엣지는 성공 시 `intake → NAT 호출 → respond`로 이어지고, 실패·조건 분기는 그래프 정의에 따른다.

### 3.3 MCP 브리지 (`integrations/nat_mcp/nat_mcp_server.py`)

- **역할**: Hive(MCP 클라이언트) ↔ **stdio** ↔ 이 스크립트 ↔ **HTTP** ↔ NAT.
- **도구**: `nat_chat(message, session_id="")` — `session_id`는 멀티턴·추적용 예약.
- **HTTP**: `POST {NAT_BASE_URL}/v1/chat/completions` (OpenAI 호환 채팅 완성).
- **환경 변수** (대표):
  - `NAT_BASE_URL` — 기본 `http://127.0.0.1:8080`
  - `NAT_TIMEOUT` — 기본 `120`(초). NAT·DB 응답이 길면 여기와 Hive 노드 타임아웃을 함께 봐야 한다.

### 3.4 NAT 워크플로

- 경로 예: `workflows/nms_alarm_query/`
- 설정: `configs/config.yml` — `nat serve`·ReAct 에이전트·도구 등록은 이 쪽에서 관리한다.
- 로드맵의 **Phase 0**는 NAT 단독 기동·`curl` 검증까지를 의미한다.

---

## 4. 데이터 흐름 (논리 시퀀스)

1. **사용자** (한국어) → Hive **intake** 노드: 질의가 NMS 알람 범위인지 판단·정제.
2. **NAT 호출 노드**: `nat_chat` MCP 호출 — 메시지 문자열로 NAT 질의 전달.
3. **MCP 서버**: stdio로 요청 수신 후 `NAT_BASE_URL`에 HTTP POST.
4. **NAT**: ReAct 등으로 **도구 실행**(DB 조회 등), 응답 본문 생성.
5. **respond** 노드: NAT 응답을 기반으로 **한국어** 최종 답 생성.

민감 정보(연결 문자열, 개인 식별자 등)는 **로그에 남기지 않는** 정책을 프롬프트·운영 규칙에 맞춘다.

---

## 5. 통합 옵션과 로드맵 상의 위치

`docs/hive-nat-integration-roadmap.md` 요지:

| 경로 | 설명 |
|------|------|
| **A. HTTP** | Hive 노드가 직접 `POST /v1/chat/completions` 호출. |
| **B. MCP 브리지** | 현재 `nat_mcp_server.py` 같은 **stdio MCP**로 NAT 노출. Hive의 MCP 모델과 잘 맞는다. |
| **C. 커스텀 SDK** | 장기적으로 Hive/Aden SDK에 맞춘 통합. |

첫 마일스톤으로 **B** 또는 **A**가 권장된다. 본 저장소의 예시는 **B**를 전제로 한 구성이 많다.

---

## 6. 실행 절차 (로컬 개발)

아래는 문서·관행에 맞춘 **순서**이며, 환경(conda 경로 등)은 로컬에 맞게 조정한다.

1. **의존성·NAT 워크플로**  
   - `workflows/nms_alarm_query` 등에서 README·`nvidia-nat` 설치 안내에 따른다.  
   - `nat validate --config_file configs/config.yml` (로드맵 Phase 0).

2. **환경 변수**  
   - `hive_proj` 루트의 `.env` 등에 **비밀·URL**을 두고, 커밋하지 않는다.  
   - NAT 기동 전에 `OPENAI_API_KEY`, `NMS_DATABASE_URL`(read-only 권장) 등이 요구되는지 `config.yml`과 맞춘다.

3. **NAT 서버**  
   - 예: `nat serve --config_file configs/config.yml --host 0.0.0.0 --port 8080`

4. **MCP**  
   - `NAT_BASE_URL`이 실제 `nat serve` 주소를 가리키게 설정.  
   - Hive 에이전트의 `mcp_servers.json`에서 `python nat_mcp_server.py --stdio` 경로가 **실제 파일 위치**와 일치하는지 확인.

5. **Hive**  
   - `hive/quickstart.sh` 등 문서 권장 절차로 Hive 쪽 환경을 맞춘다.  
   - Hive 루트에서 무분별한 `pip install -e .`는 문서에서 지양한다고 한 경우가 있으니 `CLAUDE.md`·Hive README를 따른다.

6. **에이전트 로드**  
   - 템플릿의 `agent.json`·`mcp_servers.json`이 현재 사용 중인 MCP·모델 설정과 일치하는지 검증.

---

## 7. 실패·재시도·진단

### 7.1 재시도

- NAT 호출 노드에 **`max_retries`**(예: 3)를 두면, 일시적 네트워크·NAT 오류에 대해 Hive 층에서 재시도할 수 있다.
- **재시도와 타임아웃**은 함께 설계한다. NAT 응답이 수 초~수십 초 걸리면 `NAT_TIMEOUT`, MCP/Hive 타임아웃이 먼저 날 수 있다.

### 7.2 HTTP 422 / ReAct 파싱 오류

- NAT 내부 ReAct 에이전트가 **LLM 출력 파싱에 실패**하면 422 등이 날 수 있다(빈 출력, 형식 불일치 등).
- 대응: NAT 쪽(모델·프롬프트·도구)·Hive 쪽 재시도·사용자에게 “일시적 오류” 메시지.

### 7.3 연결 실패

- `ConnectError`: `nat serve` 미기동, `NAT_BASE_URL` 오설정, 방화벽.
- MCP **콜드 스타트**로 첫 호출만 지연·실패하는 경우도 있어, 재시도·타임아웃 완화가 도움이 된다.

---

## 8. 보안·운영 주의

- **DB 계정**: read-only·최소 권한을 전제로 한다(프로젝트 규칙).
- **시크릿**: 코드/저장소에 커밋하지 않고, 환경 변수 또는 비밀 관리 사용.
- **로그**: 알람 상세·토큰·연결 문자열 등 **민감 정보는 로그에 넣지 않는다**는 제약을 에이전트 프롬프트·모니터링 정책에 반영한다.

---

## 9. 발표 자료와 이 문서의 관계

| 산출물 | 역할 |
|--------|------|
| `docs/presentations/hive-nat-nms-agent-overview.html` | 브라우저 전체 화면·슬라이드 스크롤용 데크. |
| `docs/presentations/build_hive_nat_pptx.py` → `hive-nat-nms-agent-overview.pptx` | PowerPoint용 **재생성 스크립트**. 기본 레이아웃에서 본문 플레이스홀더 타입이 `OBJECT`인 경우가 있어, 글자 색·크기는 스크립트에서 **단락·런 모두**에 맞춰 준다. |
| **이 문서** | 슬라이드에 넣지 않은 **배경·Hive 역할·경로·실패·보안**을 서술한다. |

계약 JSON·요청/응답 예시를 고정할 때는 `docs/contracts/` 등에 두고, 본 문서 §4·§6과 맞춰 두면 된다.
