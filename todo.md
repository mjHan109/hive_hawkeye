현재 상태 정리
구분	상태
NC_NOTI 파이프라인	C++/ACE 기반으로 운영 중. EventHistReader → EventChecker → CreateMsg::MakeMessage() → SMS/Mail/DB/TCP 발송. [&TAG] 치환 기반 템플릿
NeMo Smart Notification Agent	아직 미구현. training_data/nat_tool_questions/에 15개 도구 정의(한국어 질문 매핑)만 존재. workflows/, Docker 구성, NAT config 없음
Hive AI Agent Framework	프로덕션급 멀티에이전트 하네스. 자연어로 목표 정의 → 에이전트 그래프 자동 생성 → 실패 시 자가 진화
Hive vs NeMo Agent Toolkit — 핵심 차이
관점	Hive (adenhq)	NeMo Agent Toolkit (NVIDIA)
철학	목표 기술 → 에이전트 그래프 자동 생성 + 실패 시 자가 진화	기존 프레임워크에 관측·최적화 레이어를 추가
에이전트 구성	코딩 에이전트(Queen)가 노드·연결 코드를 생성	개발자가 @register_function으로 도구를 직접 정의
LLM 지원	LiteLLM 통해 100+ 프로바이더 (OpenAI, Claude, Ollama 등)	NIM, OpenAI 호환, Ollama 등 YAML 설정
프로덕션 기능	비용 제어, 체크포인트 복구, WebSocket 실시간 모니터링, Human-in-the-loop	안전·보안 미들웨어, Red Teaming, 프레임워크 간 계측
트리거	Webhook, 타이머, 외부 이벤트 → 멀티 엔트리포인트	nat serve로 HTTP 엔드포인트 제공
자가 개선	실패 캡처 → 그래프 진화 → 자동 재배포	수동 튜닝 + 학습 데이터 기반
방안 1: Hive로 NeMo Smart Notification Agent를 대체 구성
NeMo NAT 대신 Hive를 에이전트 런타임으로 사용하는 구조입니다.


┌─────────────────────────────────────────────────────┐
│  NC_NOTI (기존 C++ 파이프라인)                        │
│  EventHist → EventChecker → CreateMsg → Send_Data   │
│       │                                              │
│       │ ① 새 이벤트 발생 시 Webhook 트리거            │
│       ▼                                              │
│  ┌─────────────────────────────────────┐             │
│  │  Hive Agent Graph                   │             │
│  │                                     │             │
│  │  [Entry: Webhook]                   │             │
│  │       │                             │             │
│  │       ▼                             │             │
│  │  [알람 분석 노드]                     │             │
│  │   - NMS DB 조회 (Tool)              │             │
│  │   - 장비 상태 컨텍스트 수집           │             │
│  │       │                             │             │
│  │       ▼                             │             │
│  │  [메시지 생성 노드]                   │             │
│  │   - 수신자·채널별 맞춤 메시지          │             │
│  │   - 한국어 자연어 요약               │             │
│  │       │                             │             │
│  │       ▼                             │             │
│  │  [발송 라우팅 노드]                   │             │
│  │   - SMS / Email / Teams / Web       │             │
│  │       │                             │             │
│  │       ▼                             │             │
│  │  [Human-in-the-loop] (선택)          │             │
│  │   - 긴급 알람은 담당자 승인 후 발송    │             │
│  └─────────────────────────────────────┘             │
│                                                      │
│  [Teams/Web Gateway]  ←→  Hive Multi-Entry (Chat)    │
└─────────────────────────────────────────────────────┘
Hive가 NeMo NAT 대비 유리한 점:

자가 진화: 메시지 생성 실패(예: 템플릿 불일치, LLM 할루시네이션) 시 자동으로 그래프를 수정·재배포
비용 제어: 에이전트/워크플로 단위 LLM 비용 한도 설정 — NMS처럼 대량 알람이 쏟아지는 환경에서 필수
멀티 엔트리포인트: 같은 에이전트 그래프에 Webhook(알람 트리거) + Chat(Teams/Web 대화) 두 진입점을 선언 가능
체크포인트 복구: 에이전트 실행 중 장애 시 마지막 체크포인트에서 재개
NeMo NAT가 유리한 점:

이미 training_data/nat_tool_questions/에 15개 도구 정의가 준비됨
NVIDIA NIM 생태계와 직접 통합 (GPU 추론 최적화)
@register_function 방식이 단순해서 PoC 속도가 빠름
방안 2: Hive + NeMo NAT 병행 (추천)
두 프레임워크의 장점을 결합하는 구조입니다.


┌──────────────────────────────────────────────────┐
│            Hive (오케스트레이션 레이어)              │
│                                                   │
│  [Entry: Webhook - 알람]  [Entry: Chat - Teams]   │
│       │                        │                  │
│       ▼                        ▼                  │
│  ┌──────────┐           ┌──────────────┐          │
│  │ 알람 분류  │           │ 대화 라우팅    │          │
│  │ & 우선순위 │           │ & 의도 파악    │          │
│  └────┬─────┘           └──────┬───────┘          │
│       │                        │                  │
│       ▼                        ▼                  │
│  ┌─────────────────────────────────────┐          │
│  │     NAT (도구 실행 레이어)            │          │
│  │  get_recent_critical_alarms         │          │
│  │  get_alarm_detail                   │          │
│  │  get_mch_snapshot                   │          │
│  │  search_alarms                      │          │
│  │  get_notification_history           │          │
│  │  ... (15개 도구)                     │          │
│  └─────────────────────────────────────┘          │
│       │                                           │
│       ▼                                           │
│  [Hive: 결과 종합 → 메시지 생성 → 발송/응답]        │
│  [Hive: 실패 시 자가 진화 + 비용 모니터링]           │
└──────────────────────────────────────────────────┘
역할 분담:

레이어	담당	기술
오케스트레이션	워크플로 흐름, 실패 복구, 비용 제어, 모니터링	Hive
도구 실행	NMS DB 조회, 알람 데이터 추출, 장비 상태 확인	NAT (@register_function)
메시지 생성	수신자·채널 맞춤 한국어 메시지	Hive 노드 내 LLM 호출
대화 인터페이스	Teams/Web 채팅	Hive 멀티 엔트리포인트
방안 3: Hive 단독으로 NMS 솔루션에 접목할 수 있는 기능들
Smart Notification 외에도 Hive의 특성을 활용할 수 있는 NMS 영역:

3-1. 장애 자동 분석 에이전트 (RCA Agent)

[알람 수신] → [관련 장비·토폴로지 조회] → [과거 유사 장애 검색]
          → [근본 원인 추론] → [조치 권고 생성] → [담당자에게 전달]
이전 세션에서 분석한 NC_RTT_CLI segfault 같은 복잡한 장애를 자동 트리아지
Hive의 자가 진화가 장애 패턴이 바뀔 때 자동 적응
3-2. 운영 ChatOps 에이전트

운영자: "지금 172.17.161.251 상태 어때?"
에이전트: [장비 조회] → [최근 알람] → [성능 메트릭] → 종합 답변
Hive 멀티 엔트리포인트로 Teams/Slack/Web 동시 지원
Human-in-the-loop으로 위험 명령(장비 재시작 등)은 승인 후 실행
3-3. 성능 예측 + 자동 리포트

[타이머 트리거: 매일 09:00] → [NeuralProphet 예측 실행]
  → [임계값 초과 장비 식별] → [보고서 생성] → [관리자 발송]
기존 Python AI 모듈(NeuralProphet)을 Hive Tool로 래핑
타이머 엔트리포인트로 정기 실행
3-4. 알람 노이즈 필터링

[대량 알람 유입] → [중복·연관 알람 그룹핑] → [우선순위 재분류]
              → [노이즈 억제] → [핵심 알람만 통보]
NC_NOTI의 EventChecker 전단에 Hive 에이전트를 배치
알람 폭풍(alarm storm) 시 지능적 필터링
실행 로드맵 제안
단계	내용	기간
Phase 1	Hive 로컬 설치 + NMS DB 조회 Tool 1개 연결 → "최근 장애 알람 요약" PoC	1-2주
Phase 2	NAT 기존 15개 도구를 Hive MCP Tool로 등록, 알람 조회 에이전트 완성	2-3주
Phase 3	NC_NOTI에 Webhook 트리거 추가 (ProcessSender 또는 새 HTTP Send_Rule)	1-2주
Phase 4	Teams/Web 게이트웨이 연결 (Hive 멀티 엔트리포인트)	2-3주
Phase 5	장애 자동 분석(RCA), 노이즈 필터링 등 고급 에이전트 추가	지속적
요약하면: Hive는 NeMo NAT와 경쟁이라기보다 상위 오케스트레이션 레이어로 활용하는 것이 가장 효과적입니다. NAT의 도구 정의(이미 15개 준비됨)는 그대로 쓰면서, Hive가 워크플로 관리·실패 복구·비용 제어·멀티채널 진입을 담당하는 방안 2가 현실적이고 확장성도 좋습니다.

Sources:
    Hive AI Agent Framework (GitHub)
    Aden Hive 공식 문서
    Aden 공식 사이트
    NeMo Agent Toolkit (NVIDIA)
    NeMo Agent Toolkit (GitHub)
    AI Agent Framework 비교 (Langfuse)