# 진행 현황 정리 — 2026-05-18

## 프로젝트 전체 구조

```
hive_proj/
├── workflows/web_nat_chat/   ← 주 개발 영역 (NMS 챗봇 + HawkEye API)
├── hawkeye/                  ← Go 기반 관제 플랫폼 (별도 제품, 참조용 연동)
└── docs/dev-steps/           ← Step별 개발 기록 (현재 Step 24까지)
```

---

## 현재 아키텍처 (5티어 라우팅)

사용자 질문이 들어오면 아래 순서대로 처리하고 첫 번째 처리 가능한 티어에서 즉시 반환한다.

| 티어 | 처리 방식 | 응답 시간 |
|------|----------|----------|
| ① Fast Path | 정규식 패턴 → DB 직접 조회 (LLM 없음) | 3~10ms |
| ② Summary Cache | 5분 주기 갱신 캐시 서빙 (요약/상황 류 쿼리) | <1ms |
| ③ phi3 Router | 소형 LLM으로 의도 분류 → DB 직접 반환 또는 ④⑤로 | ~1~2s |
| ④ Interpretation Tier | DB 번들 조합 + EXAONE 1회 호출 | ~78s |
| ⑤ NAT ReAct Agent | Qwen 1.5B가 도구를 스스로 선택하며 멀티스텝 실행 | ~78s+ |

---

## 모델별 사용 현황

### 현재 운영 중인 모델

| 역할 | 모델 | 용도 |
|------|------|------|
| **NAT ReAct Agent** | Qwen2.5-1.5B-Instruct Q4_K_M | ⑤ 복잡 질의 처리 (멀티스텝 DB 쿼리) |
| **phi3 Router** | Phi-3.5-mini-instruct Q4_K_M | ③ 의도 분류 (history/unrecovered/analysis/unknown) |
| **분석 LLM** | EXAONE-3.5-2.4B-Instruct Q4_K_M | ④ 한국어 NMS 해석 (이력·집계·미복구 번들 분석) |

모두 **llama.cpp + SSE4.2 빌드** 기반 CPU 추론 (GPU 없음).  
하드웨어: Dual Xeon L5640 (Westmere 2010, AVX 없음, 실효 메모리 대역폭 ~3.1 GB/s).

### 탈락 모델 기록

| 모델 | 탈락 이유 |
|------|----------|
| Hermes-2-Pro-Llama-3-8B Q4_K_M | CPU에서 타임아웃, Hive 프로토콜 미준수 |
| EXAONE-3.5-2.4B (NAT ReAct 역할) | ReAct Thought/Action 형식 미준수 → 분석 LLM으로 역할 변경 |
| Phi-3.5-mini (NAT ReAct 역할) | 10분 18초로 너무 느림 → 라우터로 역할 축소 |

---

## 최근 구현 내용 (Step 19~24)

### Step 19 — 운영자 승인 워크플로 API
- `GET /api/judgments?status=pending` → 승인 대기 판단 목록
- `POST /api/judgments/{id}/approve|reject|modify` → 운영자 피드백 기록
- judgment_logger.py: JSONL 기반 판단 로그 (INC-XXXX 식별자 체계)

### Step 21 — 신뢰 지표 API + /health /time
- `GET /api/trust` → 에이전트별 정확도·수정율·거부율·신뢰 점수 집계
- `/health`, `/time` 엔드포인트 추가

### Step 22 — 보안 이벤트 API
- `GET /api/security-events` → VPN 접속 실패 / 터널 다운 이벤트 조회
- NMS DB의 보안 관련 이벤트코드 기반 필터링

### Step 23 — trust API 실데이터 기반 개선
- JSONL 판단 로그에서 누적 집계 (운영자 피드백 반영)

### Step 24 — 위협 인텔 API (CISA KEV + EPSS)
- `GET /api/threat-intel` → 최근 90일 네트워크 장비 KEV + EPSS 고위험 CVE 조회
- threat_intel.py: hawkeye/threat-intel/reference/ 데이터 직접 참조 (LLM 없음, 규칙 기반)

---

## Hawkeye 연동 현황

### hawkeye가 뭔가

`hawkeye/`는 Go로 작성된 별도 관제 플랫폼으로, 이미 독립된 제품 구조를 갖추고 있다.  
에이전트 모델 구성은 **Gemini** (PM/Planner), **Codex** (PR review/QA), **Claude** (architect, dba, intel-expert 등 도메인 전문가).

### 현재 연동 방식

```
hawkeye/threat-intel/reference/
    ├── cisa-kev/known_exploited_vulnerabilities.json
    ├── epss/epss_scores.csv
    ├── mitre-attack/
    └── mitre-defend/
           ↓ (파일 직접 참조, 읽기 전용)
web_nat_chat/threat_intel.py
    ↓
agent_watchdog.py (60초 주기 NMS DB 폴링)
```

- agent_watchdog가 CRIT/WARN 판정 시 `enrich_alarm()` 호출
- 다중 장비 동시 L1 장애 → `multi_device_simultaneous` 패턴 + MITRE 전술 태깅
- 최근 90일 네트워크 벤더(Cisco, Juniper, Fortinet 등) KEV 매칭
- EPSS ≥ 0.7 && KEV 등재 CVE → high_epss_kev 목록
- 결과는 judgment 로그의 `threat_context` 필드에 기록

실제 hawkeye Go 서비스 코드(backend/)와의 HTTP 연동은 아직 없음.  
데이터 파일만 공유하는 단방향 참조 구조.

---

## 미커밋 변경 사항 (현재 워킹트리)

| 파일 | 변경 내용 |
|------|----------|
| `agent_watchdog.py` | `enrich_alarm()` 통합, `threat_context` 로깅, activity 스텝 세분화 |
| `app.py` | `handle_agents_results()` dedup 개선: hash 기반 + 에이전트별 균등 배분(per_agent 공정 분배) |
| `threat_intel.py` | 신규 파일 (Step 24 커밋에 포함되어야 했으나 미포함) |

---

## 품질 평가 현황 (Interpretation Tier)

21개 시나리오 eval (`scripts/eval/run_eval.py`) 결과:

| 날짜 | 통과율 | 비고 |
|------|--------|------|
| 2026-04-30 | 47.6% | 초기 |
| 2026-05-06 | **81.0%** | 시스템 프롬프트 분류 규칙 추가 후 확정 |

잔여 실패 2건 (J-1 "악화", J-2 "개선")은 EXAONE 2.4B 모델 한계로 판단, 추가 프롬프트 개선으로는 해소 불가.

---

## 다음 해야 할 것

- [x] 미커밋 파일 3개 커밋 (threat_intel.py 포함) — 2026-05-18 완료 (b1c1d48)
- [ ] web-nat-chat 프로세스 재시작 — threat_intel 연동 코드 반영 필요 (아래 참고)
- [ ] hawkeye Go 백엔드 HTTP API와 실제 연동 설계 (현재는 파일 읽기만)
- [ ] RTX 3090 도입 시 EXAONE 7.8B 재테스트 (현재 CPU 병목 78s → ~10s 예상)
- [ ] NC_NOTI 웹훅 → Hive → NAT 경로 구현 (Step 3~4 로드맵 잔여 과제)
- [ ] 판단 감사 화면 Excel 내보내기
- [ ] trust API 실데이터 전환 (현재 전체 `dataSource: estimated` — 운영자 피드백 누적 필요)

---

## 실행 환경 점검 — 2026-05-18 17:30 기준

### 프로세스 현황

| 프로세스 | PID | 시작 시각 | 상태 |
|---------|-----|----------|------|
| web-nat-chat (포트 8766) | 430946 | 2026-05-18 15:33 | ✅ 정상 |
| nat serve minimal (8080) | 1283558 | 2026-04-26 | ✅ 정상 (장기 실행) |
| nat serve count (8082) | 1283559 | 2026-04-26 | ✅ 정상 |
| nat serve history (8083) | 1288710 | 2026-04-26 | ✅ 정상 |
| llama-server EXAONE 2.4B (8081) | 1691704 | 2026-04-30 | ✅ 정상 (CPU 133%) |
| hawkeye Vite (포트 5173) | 2636587 | 2026-05-06 | ✅ 정상 |

phi3 라우터용 별도 llama-server 없음 — `PHI3_BASE_URL` 미설정 시 EXAONE(8081) 공유.

### API 응답 실측

| 엔드포인트 | 결과 | 비고 |
|-----------|------|------|
| `GET /api/v1/health` | ✅ ok, uptime 6774s, model exaone-2.4b | |
| `GET /api/v1/agents` | ✅ 6개 에이전트 반환 | watchdog·summarizer active, security paused |
| `GET /api/v1/agents/system/health` | ✅ ollama online, active 2/6, load 33% | |
| `GET /api/v1/agents/results` | ✅ 실 판단 로그 반환 | INC-20260518-WAT/HIS 포함 |
| `GET /api/v1/ai-ops/decisions` | ✅ 승인 대기 판단 목록 실데이터 | pending 74건+ |
| `GET /api/v1/ai-ops/trust` | ⚠️ dataSource: estimated | 운영자 피드백 미축적 |
| `GET /api/v1/security/events` | ✅ VPN 실패·Brute Force 실데이터 | |
| `GET /api/v1/security/threat-intel` | ✅ KEV 1569건, 네트워크 장비 90d KEV 9건 | Fortinet/Ivanti/Citrix/F5 |

### 판단 로그 누적 현황

| 날짜 | 건수 |
|------|------|
| 2026-04-23 ~ 05-06 | (초기 구축기) |
| 2026-05-07 | 25건 |
| 2026-05-08 | 62건 |
| 2026-05-14 | 103건 |
| 2026-05-15 | (최다, 240KB) |
| 2026-05-16 | 33건 |
| 2026-05-17 | 33건 |
| 2026-05-18 (오늘) | 33건 (15:35 기준) |
| **합계** | **698건** |

### 주의: threat_context 미반영 상태

오늘 커밋한 `agent_watchdog.py` (enrich_alarm 통합)가 **현재 실행 중인 프로세스에 반영되지 않은 상태**다.

- web-nat-chat PID 430946은 **15:33 시작** — 커밋(b1c1d48) 이전에 뜬 프로세스
- 오늘 judgments.jsonl 33건 전부 `threat_context` 필드 없음으로 확인됨
- **프로세스 재시작 후부터** CRIT/WARN 판정 시 KEV·EPSS 컨텍스트가 로그에 붙기 시작함

재시작 방법 (실행 중인 CLI에서):
```bash
# web-nat-chat 재시작
kill 430946 && uv run web-nat-chat
```

### hawkeye 프론트엔드 연결 구조

```
브라우저 → hawkeye Vite (포트 5173)
                ↓ /api/v1/* 프록시 (vite.config.ts)
         web-nat-chat (포트 8766)
                ↓
         NMS DB / JSONL 로그 / KEV·EPSS 파일
```

hawkeye Vite dev server의 `vite.config.ts`에 `/api/v1` → `http://127.0.0.1:8766` 프록시가 명시되어 있어, 브라우저에서 hawkeye UI를 열면 우리가 만든 API를 그대로 호출한다.

### hawkeye UI 화면별 데이터 연결 상태

| 화면 | 호출 API | 실데이터 여부 |
|------|---------|--------------|
| AI Ops → 에이전트 상황판 (AgentsWall) | `/api/v1/agents`, `/api/v1/agents/system/health`, `/api/v1/agents/recent` | ✅ 실데이터 |
| AI Ops → 판단 타임라인 (AgentTimeline) | `/api/v1/agents/results` | ✅ 실데이터 (698건 누적) |
| AI Ops → 판단 감사 (DecisionAudit) | `/api/v1/ai-ops/decisions` | ✅ 실데이터 |
| AI Ops → AI 신뢰도 (TrustDashboard) | `/api/v1/ai-ops/trust` | ⚠️ 추정값 (피드백 미축적) |
| Security Events | `/api/v1/security/events`, `/api/v1/security/threat-intel` | ✅ 실데이터 |
