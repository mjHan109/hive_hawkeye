# Step 09 — 검증 및 개선 작업 계획

**날짜:** 2026-04-23  
**목적:** 현재 구현 상태에서 미검증·미완료 항목을 정리하고 우선순위별로 작업을 완료한다.

---

## 현황 요약

| 단계 | 상태 |
|------|------|
| Phase 0–1 (NAT 단독 검증, 계약 확정) | 완료 |
| Phase 2 (Hive MCP 브릿지, `hive shell` E2E) | 완료 |
| Phase 3 (webhook stub, `stub.py`) | 완료 |
| Phase 4 (인증·폴백·응답 강화, `stub.py` v0.2.0) | 완료 |
| Phase 5 (실패 시나리오 7종 검증) | 완료 |
| Step 07a (협소 태스크 설정 3종, 토큰 절감 3.4×) | 완료 |
| **Phase 4-B (`hive_gateway.py` E2E 검증)** | **미검증** |
| 프롬프트 파일 `{{}}` 이스케이프 수정 커밋 | 미커밋 |
| log.yml / anomaly.yml 실제 토큰 수 측정 | 미측정 |
| Step 08 Phase A (normalize/label 스크립트 실행) | 미실행 |

---

## 우선순위 항목 (이번 세션에서 완료)

### 항목 1 — 미커밋 프롬프트 파일 정리

**대상 파일:**
- `prompts/nms_query_instructions.md`
- `prompts/nms_log_instructions.md`
- `prompts/nms_anomaly_instructions.md`

**변경 내용:**  
도구 인자 예시의 중괄호를 `{}` → `{{}}` 로 이중 이스케이프.  
이는 Step 07a에서 이미 적용된 LangChain `ChatPromptTemplate` 호환성 수정의 연장이며,  
현재 uncommitted 상태로 남아 있어 다음 실행 시 오류 재발 가능성이 있다.

**추가 파일:**  
`../.claude/settings.local.json` — `python3 -c`, `curl` 실행 권한 추가.

**작업:** 두 파일 그룹을 별도 커밋으로 스테이징 후 커밋 초안 제시.

---

### 항목 2 — `hive_gateway.py` E2E 검증 (Phase 4-B)

**배경:**  
`gateway/hive_gateway.py` 는 NC_NOTI → **Hive 그래프** → NAT 전체 경로를 구현한 파일이다  
(Phase 3의 `stub.py`는 Hive를 거치지 않고 NAT에 직접 POST).  
코드는 커밋되어 있으나 실제 실행 및 E2E 검증 결과 문서가 없다.

**검증 절차:**

```bash
# 터미널 1 — NAT serve (query.yml)
cd workflows/nms_alarm_query
source ../../.env
nat serve --config_file configs/query.yml --host 127.0.0.1 --port 8080

# 터미널 2 — Hive gateway (Hive 그래프 구동)
cd hive_proj/hive
source ../.env
uv run python ../gateway/hive_gateway.py

# 터미널 3 — curl 테스트
curl -s -X POST http://127.0.0.1:8901/v1/hive/alarm \
  -H "Content-Type: application/json" \
  -d '{
    "event_id": "test-001",
    "event_message": "최근 6시간 긴급 알람 요약해 주세요",
    "machine_name": "SW-CORE-01",
    "event_level": "1",
    "template_message": "[긴급] SW-CORE-01 알람",
    "msg_length_limit": 80
  }' | python3 -m json.tool
```

**완료 기준:**
- HTTP 200, `fallback_used: false`
- `meta.path` = `"hive_graph"` 또는 유사 표시
- Hive 터미널에서 `intake → nat-query → respond` 경로 로그 확인
- 결과 문서: `docs/dev-steps/step-09a-hive-gateway-e2e-results.md`

**알려진 전제 조건:**
- `OPENAI_API_KEY` 설정 필요 (Hive 오케스트레이션 LLM)
- `NAT_BASE_URL=http://127.0.0.1:8080` (기본값)
- `hive_gateway.py`는 `hive/` 디렉터리에서 실행해야 `exports/nms_alarm_agent` 경로가 올바름

---

### 항목 3 — log.yml / anomaly.yml 실제 토큰 수 측정

**배경:**  
Step 07a에서 `query.yml`의 토큰 수는 llama-server 로그로 실측(1,266 토큰) 했으나,  
`log.yml`(477 토큰 추정)과 `anomaly.yml`(599 토큰 추정)은 추정값만 기록되어 있다.

**측정 방법 — tiktoken (llama-server 없이):**

```bash
cd workflows/nms_alarm_query
python3 -c "
import tiktoken, pathlib
enc = tiktoken.encoding_for_model('gpt-4o')
for name in ['nms_log_instructions', 'nms_anomaly_instructions']:
    text = pathlib.Path(f'../../prompts/{name}.md').read_text()
    print(name, len(enc.encode(text)), 'tokens')
"
```

> **주의:** `nat-traces.jsonl`의 `token_usage` 필드는 `null`로 기록됨(Step 07a 실측 확인).  
> nat-traces 방법은 사용하지 않는다.

**완료 기준:**
- log.yml, anomaly.yml 각각의 첫 호출 입력 토큰 수 기록
- Step 07a 결과 표(`docs/dev-steps/step-07a-narrow-task-config-results.md`) 업데이트

---

## 다음 단계 (이번 세션 완료 후)

| 단계 | 설명 | 선행 조건 |
|------|------|----------|
| Step 08 Phase A | `normalize_traces.py` 실행 → 정규화 레코드 생성 | Phase 4-B 완료 후 실제 traces 축적 필요 |
| Step 08 Phase B | 라벨링 파이프라인 + 사람 검토 샘플 | Phase A 완료 후 |
| `hive run` MCP 버그 추적 | Phase 2에서 확인된 `hive run`에서 `nat-bridge` 미로드 문제 | Hive 프레임워크 업스트림 확인 필요 |
| GPU 환경 재테스트 | llama-server `-ngl 99` 옵션으로 속도 재측정 | GPU 확보 시 |

---

## 제외 항목 (이번 세션)

- `NMS_DATABASE_URL` 실 DB 연결 테스트: Phase 2 E2E에서 실제 알람 데이터([396453]) 반환이 확인됨 → 추가 검증 불필요
- `hive run` MCP 버그 수정: 프레임워크 내부 이슈, 업스트림 없이 수정 범위 초과
- SLM(Phi-3) 실제 추론 연동: Step 08 Phase C, 데이터 축적 선행 필요
