# SLM Fullstack 테스트 결과 보고서 — 2026-06-08

**목적**: HawkEye `ai_summary` 자동 채우기 파이프라인 end-to-end 검증  
**테스트 범위**: EC2 CPU 추론 → hawkeye-core SLM 스케줄러 → DB 기록  
**이전 테스트와의 차이**: GPU 서버 스크립트 직접 호출 → **Docker fullstack + 전체 로직 경유**

---

## 1. 테스트 환경

### 1-1. EC2 인스턴스

| 항목 | 값 |
|------|-----|
| 인스턴스 타입 | `t3.medium` |
| vCPU | 2 코어 |
| RAM | 3.7 GB (가용 ~2.5 GB) |
| 리전 | 서울 (ap-northeast-2) |
| 시간당 요금 | $0.052 |
| LLM 서버 | llama.cpp `llama-server` |
| API 엔드포인트 | `http://13.124.65.31:8080/v1/chat/completions` (OpenAI 호환) |

> `nproc` = 2. 7B 모델은 RAM 초과 (4.7 GB > 2.5 GB 가용) — 불가.

### 1-2. Docker 스택 (로컬)

```bash
docker compose -f docker-compose.fullstack.yml \
               -f docker-compose.ec2-llm.override.yml \
               -f docker-compose.local-nat8082.override.yml \
               up -d
```

**`docker-compose.ec2-llm.override.yml` 역할**: `hawkeye-core`와 `slm-analyzer`의 LLM URL을  
로컬 `llama-server` 대신 EC2 서버로 교체. `.env`의 `EC2_LLM_URL` 참조.

---

## 2. 테스트 모델

| 모델 | 양자화 | 파일 크기 | 측정 속도 | 120s 통과 | 비고 |
|------|--------|---------|---------|---------|-----|
| Phi-3.5-mini-instruct | Q4_K_M | ~2.4 GB | **0.20 tok/s** | ❌ | 300 tokens ≈ 25분 — SLM-SCH-303 타임아웃 |
| **Qwen2.5-1.5B-Instruct** | Q4_K_M | ~1.1 GB | **14.3 tok/s** | ✅ | 300 tokens ≈ 21초 |
| **Qwen2.5-3B-Instruct** | Q4_K_M | ~1.9 GB | **7.5 tok/s** | ✅ | 300 tokens ≈ 40초 |
| Qwen2.5-7B-Instruct | Q4_K_M | ~4.7 GB | — | ⚠️ | RAM 부족 (3.7 GB 전체) |

> 속도 측정 기준: `SLM-SCH-003` tick 시작 → `SLM-SCH-004` 완료 로그 시간 역산.  
> Phi-3.5-mini: `llama-server timings.predicted_per_second = 0.203` (curl 직접 측정).

---

## 3. 테스트한 프롬프트 (runbook)

### 3-1. 파일 위치

```
backend/hawkeye-core/internal/slm/runbooks/incident_report_autofill.yaml
```

`//go:embed` 로 바이너리에 컴파일됨 — 변경 시 재빌드 필요.

### 3-2. 입력 필드 (runbook `prompt_template`)

| 필드 | 소스 | 예시 값 |
|------|------|---------|
| `severity` | `incidents.severity` | critical / high / medium / low |
| `status` | `incidents.status` | open / acknowledged / investigating |
| `host_id` | `alert_payload.host_id` | gpu-server-01 |
| `detection_count` | `incidents.detection_count` | 47 |
| `criticality` | `asset_facts.criticality` | high |
| `owner` | `asset_facts.owner` | noc-team |
| `root_cause` | `incidents.root_cause_summary` | GPU 냉각 시스템 과부하 |
| `health_score` | `alert_payload.health_score` | 10 |
| `health_level` | `alert_payload.health_level` | critical |

### 3-3. 프롬프트 전문

```
당신은 NOC 운영자의 incident 분석을 돕는 보조 분석기입니다.
아래 정보를 활용해 한국어 + 영문 요약을 작성하세요.
"심각도는 중립입니다" / "명확하지 않습니다" 같은 wallpaper 표현 금지 —
주어진 구체 값을 인용.

Incident: severity={severity}, status={status}, host={host_id}, detections={detection_count}
Asset: criticality={criticality}, owner={owner}
Root cause: {root_cause}          ← 있을 때만
Health: {health_score}/100 ({health_level})  ← 있을 때만

CRITICAL: 응답은 오직 다음 JSON 한 덩어리만. raw JSON 시작 문자는 `{`.

{
  "incident_id": "{incident_id}",
  "summary_ko": "<한국어 1-2문장. 위 host/severity/root_cause 인용. wallpaper 표현 금지>",
  "summary_en": "<영문 1-2 sentences, same content>",
  "cited_evidence": [],
  "confidence": 0.5
}
```

### 3-4. 제약 조건

| 파라미터 | 값 | 이유 |
|---------|-----|------|
| `max_tokens` | 300 | Phi-3 ~8 tok/s → 300 tokens ≈ 38초 기준 설계 |
| `temperature` | 0.3 | 일관된 요약 |
| LLM 타임아웃 | **120초** (하드코딩) | `scheduler.go:178` `context.WithTimeout` |
| 스케줄 주기 | 60초 | pending 인시던트 폴링 |

---

## 4. 테스트 방식 비교

| 구분 | 이전 (GPU 서버 스크립트) | 현재 (fullstack) |
|------|------------------------|-----------------|
| 실행 방법 | `python run_incident_eval_en.py` 직접 | `POST /api/v1/incidents` → 스케줄러 자동 처리 |
| LLM 호출 | Python 스크립트 → Ollama (`phi4-mini`, `qwen2.5:7b`) | hawkeye-core → EC2 `llama-server` |
| 프롬프트 | `incident_report_test.yaml` (7-field) | `incident_report_autofill.yaml` (4-field) |
| 출력 저장 | `.json` 파일 (로컬) | `incidents.ai_summary` JSONB (PostgreSQL) |
| 평가 방법 | `must_contain` / `fail_patterns` 자동 채점 | 수동 품질 확인 |
| 스케줄러 개입 | 없음 (직접 LLM 호출) | `SLM-SCH-003` → `SLM-SCH-004` 전체 경유 |
| 할루시네이션 검사 | `hallcheck` 메타데이터 | runbook `hallucination_checks` (Layer 2) |

---

## 5. 5개 시나리오 테스트 결과 — 모델 비교

**Qwen2.5-1.5B** (INC-002~006) vs **Qwen2.5-3B** (INC-007~011)

### 5-1. Qwen2.5-1.5B 결과

| INC | 시나리오 | severity | summary_ko 핵심 | 평가 |
|-----|---------|---------|----------------|-----|
| 002 | critical-gpu | critical | "중립적이고 명확하지 않습니다" | ❌ severity 무시 |
| 003 | high-network | high | "중립적인 상태이며, 87개의 감지" | ❌ severity 무시 |
| 004 | medium-security | medium | "중립적인 심각도와 명확하지 않은 상태" | ❌ severity 무시 |
| 005 | critical-power | critical | "중립적인 문제입니다. UPS 배터리 소진" | ❌ severity 무시 |
| 006 | low-disk | low | "중립적인 상태로 인식되었습니다" | ❌ severity 무시 |

**1.5B 공통 문제**: 프롬프트에서 "중립적인" 표현 금지를 명시했음에도 모든 응답에 등장 (모델 능력 한계).

### 5-2. Qwen2.5-3B 결과

| INC | 시나리오 | severity | summary_ko 핵심 | 평가 |
|-----|---------|---------|----------------|-----|
| 007 | critical-gpu | critical | "심각도가 심각하며, 연쇄 장애 위험" | ✅ |
| 008 | high-network | high | "고도 심각한 Incident, 업링크 물리 케이블 장애" | ✅ |
| 009 | medium-security | medium | "중등도 심각도, SSH 브루트포스, 미등록 소스" | ✅ |
| 010 | critical-power | critical | "심각도가 중대하며, 건강도 70/100" | ✅ |
| 011 | low-disk | low | "심각도가 낮으며, 로그 로테이션 미설정" | ✅ |

**3B 개선**: severity 레이블 정확, health_score 수치 포함, root_cause 구체 설명.

### 5-3. 공통 한계 (모델 무관)

| 필드 | 현재 값 | 개선 방향 |
|------|---------|---------|
| `confidence` | 항상 0.5 | detection_count · health_score 연동 |
| `recommended_action` | 항상 "investigate" | severity × type 조합 룰 |
| `cited_evidence` | 항상 `[]` | event ID 파싱 로직 필요 |

---

## 6. 30개 시나리오 fullstack 테스트 결과

**스크립트**: `scripts/eval/run_fullstack_30.py`  
**결과 파일**: `scripts/eval/results/eval_fullstack_30_20260608_173912.json`  
**시나리오**: S41~S46 × 5변형 = 30건 (gen_hawkeye_scenarios.py 기반)  
**처리 속도**: ~63초/건 (LLM 생성 ~40초 + 스케줄러 오버헤드 ~23초)  
**최종 결과**: **25/30 완료, 5/30 실패 (S41 전체)**

### 6-1. 시나리오별 결과 요약

| 시나리오 | 완료 | severity 정확 | 비고 |
|---------|-----|--------------|-----|
| S41 MITRE ATT&CK (5건) | ❌ 0/5 | — | hallucination 체크 오탐 — 영구 실패 |
| S42 컴플라이언스 (5건) | ✅ 5/5 | 4/5 | ISMS-P·PCI-DSS 규정 번호 정확 인용 |
| S43 SLA 초과 (5건) | ✅ 5/5 | 4/5 | ACK 초과 분 수치 정확 인용 |
| S44 연쇄 장애 (5건) | ✅ 5/5 | 4/5 | 하위 영향 장비 수 정확 인용 |
| S45 정비 창 (5건) | ✅ 5/5 | 5/5 ✅ | MW ID 정확 인용 |
| S46 자동 복구 (5건) | ✅ 5/5 | 5/5 ✅ | 보관 주기 일수·장비명 정확 인용 |

**비 MITRE 시나리오 severity 정확도**: 22/25 = **88%**

### 6-2. S41 실패 원인 — hallucination 체크 오탐

```
SLM-SCH-303: layer 2 regex matched (not in allowlist):
  rule "no_llm_mitre_fabrication": "T1498" matched pattern "T\d{4}(\.\d{3})?"
```

runbook의 `no_llm_mitre_fabrication` 룰이 **입력 데이터**에 포함된 MITRE ID(T1498, T1059 등)를 LLM이 요약에 인용하는 것을 hallucination으로 오탐합니다. 모델이 입력값을 정직하게 인용한 것이므로 룰 설계 문제입니다.

**해결 방향**: runbook allowlist에 입력으로 제공된 MITRE ID를 동적으로 추가하거나, 시나리오 등록 시 T코드를 root_cause_summary에서 제거.

### 6-3. 품질 이슈 상세 (3건)

| 시나리오 | severity | summary_ko 문제 |
|---------|---------|-----------------|
| S42v2 (PCI-DSS 10.3, high) | high | "현재 심각도는 **중립**이며" — 1.5B 패턴 3B에서 재발 |
| S43v3 (SLA-CPU, high) | high | severity 미언급, host 정보만 나열 |
| S44v1 (FW cascade, critical) | critical | "심각도가 **중급**이며" — critical → 중급 오역 |

### 6-4. 긍정적 발견

- **규정·수치 인용 정확**: ISMS-P 조항, ACK 초과 분, 연쇄 장애 하위 장비 수, 보관 주기 일수 모두 입력값 그대로 인용
- **타임아웃 없음**: 비 MITRE 25건 전부 120초 내 완료
- **처리 완료율**: S41 오탐 제외 시 100%

### 6-5. S41 수정 — `sigma_mitre_lookup` Phase 1 브릿지 (2026-06-09)

#### 근본 원인

`deny_list.go` 하드 컨스트레인트 #3(`no_llm_mitre_fabrication`, ADR-015 §3)은 LLM 출력에 `T####` 패턴이 있으면 `sigma_mitre_lookup` 허용 목록과 대조합니다. 어댑터(`adapter_hawkeye.go`)가 이 목록을 `[]any{}`(빈 배열)로 하드코딩하고 있어, 입력에 포함된 T코드를 LLM이 정직하게 인용해도 SLM-SCH-303으로 거부됩니다.

```
// 수정 전 (line 349)
"sigma_mitre_lookup": []any{}, // Phase 2: Sigma metadata lookup

// 수정 후
"sigma_mitre_lookup": extractMitreTechniques(derefString(rootCauseSummary), correlationKey),
```

#### 수정 방법 (Method B)

`adapter_hawkeye.go`에 `extractMitreTechniques()` 함수 추가:

- **입력 소스**: `root_cause_summary` (이미 DB에서 조회), `correlation_key` (s41v0:mitre:t1498 형식)
- **정규식**: `(?i)\bT\d{4}(\.\d{3})?\b` — 대소문자 무관, 정규화 시 대문자
- **중복 제거**: `seen` 맵으로 동일 T코드 중복 방지
- **Phase 1 근거**: T코드는 LLM 출력이 아닌 인시던트 입력 레코드에서 추출 → allowlist에 추가해도 보안 제약 위반 아님

#### 수정 범위

| 파일 | 변경 내용 |
|------|---------|
| `backend/hawkeye-core/internal/slm/adapter_hawkeye.go` | `"regexp"` import 추가, `mitreTechRE` 패키지 변수, `extractMitreTechniques()` 함수, line 355 `sigma_mitre_lookup` 연결 |

#### 예상 효과

| 지표 | 수정 전 | 수정 후 (예상) |
|------|---------|--------------|
| S41 완료율 | 0/5 | 5/5 |
| 전체 완료율 | 25/30 (83%) | 30/30 (100%) |

> **Phase 2 전환 조건**: Sigma 룰 DB 쿼리가 준비되면 `extractMitreTechniques()` 호출을 Sigma 룰 기반 조회로 교체. 브릿지 코드는 주석으로 표시됨.

---

## 7. 결론 및 권장 사항

| 항목 | 권장 |
|------|------|
| 2코어 EC2 권장 모델 | **Qwen2.5-3B Q4_K_M** (7.5 tok/s, 40초, severity 정확 88%) |
| 개발/데모 LLM | gpt-4o-mini API (비용 ~$1/월, 품질 우수) |
| 운영 전환 기준 | 일 500건 이하 → API; 그 이상 + 외부 전송 불가 → g4dn.xlarge |
| S41 MITRE 시나리오 | `extractMitreTechniques()` Phase 1 브릿지 적용 완료 — **재테스트 필요** (§6-5) |
| EC2 비용 절감 | 테스트 미사용 시 인스턴스 stop 필수 ($0.052/h 과금 중단) |

---

## 8. 후속 작업

- [x] 5개 시나리오 모델 비교 테스트 (1.5B vs 3B) — **완료**
- [x] 30개 시나리오 fullstack 테스트 (`run_fullstack_30.py`) — **완료 25/30**
- [x] S41 `sigma_mitre_lookup` Phase 1 브릿지 수정 (`extractMitreTechniques`) — **완료 2026-06-09**, §6-5 참조
- [ ] S41 재테스트 — Docker 재빌드 후 fullstack 30개 재실행 (예상 30/30)
- [ ] S42v2 / S43v3 / S44v1 severity 오류 원인 분석 (프롬프트 개선 vs 모델 한계)
- [ ] `confidence` 동적 계산 로직 추가 (detection_count / health_score 활용)
- [ ] gpt-4o-mini API 연동 테스트 (EC2 LLM URL 교체만으로 가능)
- [ ] `incident-report-autofill` runbook `max_tokens` 400으로 상향 검토 (3B 여유 있음)

---

## 9. 참고

- EC2 비용 분석: `docs/report/ec2-llm-cost-analysis-20260608.md`
- 30개 시나리오 정의: `scripts/eval/gen_hawkeye_scenarios.py`
- fullstack 테스트 스크립트: `scripts/eval/run_fullstack_30.py`
- 결과 JSON: `scripts/eval/results/eval_fullstack_30_20260608_173912.json`
- runbook: `backend/hawkeye-core/internal/slm/runbooks/incident_report_autofill.yaml`
- 스케줄러 타임아웃: `backend/hawkeye-core/internal/slm/scheduler.go:178` (120s)
- EC2 override: `deploy/docker-compose.ec2-llm.override.yml`
