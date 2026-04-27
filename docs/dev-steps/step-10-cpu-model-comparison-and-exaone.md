# Step 10 — CPU 전용 모델 비교 및 EXAONE 3.5 검토

**날짜:** 2026-04-25 ~ 2026-04-26
**목적:** GPU 없는 CPU 전용 환경에서 NMS 알람 파이프라인에 적합한 로컬 모델 선택을 위한 비교 분석

---

## 1. 이번 세션에서 직접 측정한 CPU 성능

### 테스트 환경
- CPU 전용 (`-ngl 0`), 20 스레드 (`-t 20`)
- llama-server (llama.cpp), `--cache-prompt` 옵션
- NAT ReAct 에이전트, minimal.yml (1 도구, ~400 토큰 시스템 프롬프트)

### 실측 결과 비교

| 모델 | 파라미터 | 파일 크기 | Prefill (tok/s) | 생성 (tok/s) | 전체 소요 | ReAct 동작 |
|------|---------|---------|----------------|------------|---------|-----------|
| Hermes-2-Pro-Llama-3 Q4_K_M | 8B | 4.9GB | 1.45 | 1.37 | 타임아웃 | ❌ 프로토콜 미준수 |
| Phi-3.5-mini-instruct Q4_K_M | 3.8B | 2.3GB | 2.82 | 1.81 | **10분 18초** | ✅ 정확 |
| **Qwen2.5-1.5B-Instruct Q4_K_M** | 1.5B | 941MB | **8.12** | **5.23** | **1분 52초** | ✅ 정확 |

> **Qwen2.5-1.5B**가 현재 테스트 환경에서 CPU 실용성 기준을 충족하는 유일한 모델.
> 한국어 능력은 제한적이나 단순 알람 조회/요약은 정상 동작 확인.

---

## 2. 발견된 문제 및 해결 이력

### 문제 1 — Native Tool Calling 미동작

| 항목 | 내용 |
|------|------|
| 원인 | `use_native_tool_calling: true` 설정 시 Qwen2.5-1.5B가 JSON 함수 호출 대신 텍스트 ReAct 형식으로 응답 |
| 증상 | HTTP 422, `ReActAgentParsingFailedError` |
| 해결 | 전체 config `use_native_tool_calling: false` 유지, 텍스트 ReAct 방식 사용 |

### 문제 2 — LangGraph Recursion Limit 초과

| 항목 | 내용 |
|------|------|
| 원인 | NAT 내부 공식: `recursion_limit = (max_tool_calls + 1) * 2`. `max_tool_calls: 2` → limit=6. 모델이 "Final Answer:" 없이 추가 Action을 생성하면 초과 |
| 증상 | `Recursion limit of 6 reached without hitting a stop condition` |
| 해결 | `max_tool_calls: 4` (limit=10) + 프롬프트에 `Final Answer:` 필수 출력 명시 |

### 문제 3 — 모델 라벨 YAML 변수 미치환

| 항목 | 내용 |
|------|------|
| 원인 | `config.py`의 `_model_name_from_nat_workflow_yaml()`이 YAML 값 `${NAT_OPENAI_MODEL:-gpt-4o-mini}`를 그대로 반환. `os.path.expandvars()`는 bash `${VAR:-default}` 문법 미지원 |
| 해결 | `_expand_shell_var()` 헬퍼 추가 (`re.sub`으로 `${VAR:-default}` 패턴 직접 처리) |

---

## 3. Semantic Router 구현

### 구조

```
web-nat-chat (8765)
  ├─ 키워드 "집계/타입별/장비별/몇 건씩" → NAT count (8082)
  ├─ 키워드 "이력/지난/최근/시간 이내"  → NAT history (8083)
  └─ 기본                              → NAT minimal (8080)
```

### 구현 파일

| 파일 | 변경 내용 |
|------|---------|
| `workflows/web_nat_chat/src/web_nat_chat/app.py` | `_route_nat_url()` 함수 추가, `handle_chat`에서 URL 결정 |
| `workflows/nms_alarm_query/configs/count.yml` | 신규: 집계 전용 (1 도구: `count_critical_alarms_by_equipment_type`) |
| `workflows/nms_alarm_query/configs/history.yml` | 신규: 이력 전용 (1 도구: `get_recent_critical_alarms`) |
| `prompts/nms_count_instructions.md` | 신규: 집계 전용 ReAct 지침 |
| `prompts/nms_history_instructions.md` | 신규: 이력 전용 ReAct 지침 |

### 기동 명령

```bash
# llama-server (Qwen2.5-1.5B)
llama-server -m /home/bigeye/models/qwen/Qwen2.5-1.5B-Instruct-Q4_K_M.gguf \
  --host 0.0.0.0 --port 8081 -ngl 0 -t 20 -c 4096 -a qwen2.5-1.5b --cache-prompt

# NAT 3개
cd workflows/nms_alarm_query
nat serve --config_file configs/minimal.yml --port 8080  # 현황
nat serve --config_file configs/count.yml   --port 8082  # 집계
nat serve --config_file configs/history.yml --port 8083  # 이력

# web-nat-chat
NAT_BASE_URL=http://127.0.0.1:8080 NAT_COUNT_URL=http://127.0.0.1:8082 \
NAT_HISTORY_URL=http://127.0.0.1:8083 NAT_OPENAI_MODEL=qwen2.5-1.5b \
WEB_PORT=8765 web-nat-chat
```

---

## 4. EXAONE 3.5 모델 분석

### 라인업

| 모델 | 파라미터 | GGUF | Q4_K_M 크기 | 컨텍스트 |
|------|---------|------|-----------|---------|
| EXAONE-3.5-2.4B-Instruct | 2.14B | ✅ 공식 + bartowski | **1.64GB** | 32K |
| EXAONE-3.5-7.8B-Instruct | 6.98B | ✅ 공식 + bartowski | **4.77GB** | 32K |
| EXAONE-3.5-32B-Instruct | 30.95B | ✅ | ~20GB+ | 32K |
| EXAONE-Deep-2.4B/7.8B/32B | — | ✅ | — | 32K | 추론 특화 |

> EXAONE 3.0-7.8B도 bartowski 변환본 존재하나, 3.5가 컨텍스트(4K→32K)·성능 모두 개선됨.

### CPU 속도 예상 (20 스레드, 실측값 보간)

| 모델 | 예상 Prefill (tok/s) | 400토큰 prefill | 총 쿼리 예상 |
|------|---------------------|----------------|------------|
| EXAONE-3.5-2.4B Q4_K_M | **4~5** | ~80~100초 | **2~4분** |
| EXAONE-3.5-7.8B Q4_K_M | **1.4~1.6** | ~250~290초 | **8~12분** |

> 실측값 기반 보간 (±30% 오차 가능). 7.8B는 Hermes 8B와 유사한 속도로 예상되어 CPU 실용성 낮음.

### 한국어 성능 (LogicKor 기준)

| 모델 | LogicKor | 비고 |
|------|---------|------|
| EXAONE-3.5-7.8B | **9.08** | 최고 수준 |
| EXAONE-3.5-2.4B | **8.51** | Qwen2.5-7B(6.38)보다 높음 |
| Qwen2.5-7B | 6.38 | — |
| Qwen2.5-1.5B (현재 사용) | ~4 이하 추정 | 단순 조회는 가능 |
| Phi-3.5-mini 3.8B | 낮음 (영어 특화) | — |

**EXAONE-3.5-2.4B가 Qwen2.5-7B보다 한국어 능력이 높음** — 크기 대비 한국어 특화 수준이 탁월.

### 라이선스 ⚠️

```
EXAONE AI Model License Agreement 1.1 - NC (비상업적 사용 전용)
```

**상업적 서비스 및 사내 업무 시스템 배포는 별도 라이선스 필요.**
→ LG AI Research에 상업 라이선스 문의 필요.

### llama-server 기동 시 주의사항

```bash
# stop token 명시 필수 (EXAONE 채팅 템플릿 종료 토큰)
llama-server -m EXAONE-3.5-2.4B-Instruct-Q4_K_M.gguf \
  --host 0.0.0.0 --port 8081 \
  -ngl 0 -t 20 -c 4096 \
  -a exaone-3.5-2.4b \
  --cache-prompt
  # chat template은 모델에 내장됨 ([|endofturn|] 자동 처리)
```

### ReAct 에이전트 호환성 (사전 분석)

| 항목 | 평가 |
|------|------|
| 텍스트 ReAct 형식 준수 | 가능으로 추정 (IFEval 78.9점) |
| 한국어 ReAct 프롬프트 | Qwen2.5 대비 유리 |
| native tool calling | 미검증 |
| Final Answer 출력 | 프롬프트 명시 시 준수 가능성 높음으로 추정 |

### 실제 E2E 검증 결과 (2026-04-26) ❌ 실패

**테스트 쿼리:** "지난 24시간 이내 긴급과 높음 등급 알람 이력을 표로 보여줘"

**설정:** history.yml (NAT 이력 전용, `use_native_tool_calling: false`, `max_tool_calls: 4`)

| 항목 | 실측값 | 비고 |
|------|--------|------|
| LLM Thought+Action 생성까지 | **336초 (5.6분)** | 400토큰 프롬프트 기준 |
| 실제 prefill 속도 추정 | **1.5~2 tok/s** | 예상 4~5보다 훨씬 느림 |
| 도구 호출 여부 | ✅ 호출됨 | `get_recent_critical_alarms` |
| 도구 파라미터 정확도 | ❌ 오류 | `event_levels=[2,3]` (정상: `[1,2]`) |
| Final Answer 품질 | ❌ 실패 | DB 결과 무시, JSON 스키마 설명 생성 |
| 전체 소요 시간 | **~537초 (9분)** | 웹 UI 실측 |

**실패 원인:**
- 레벨 오해석: 긴급(1)/높음(2)를 [2,3]으로 잘못 매핑
- Final Answer에서 DB 결과를 표로 정리하지 않고 "데이터 제공 불가" 환각 응답 생성
- 실제 CPU 추론 속도가 예상(4~5 tok/s)보다 훨씬 느려 Qwen2.5-1.5B(8.12 tok/s) 대비 역전

**결론:** EXAONE-3.5-2.4B는 현 ReAct 설정에서 사용 불가. Qwen2.5-1.5B로 롤백.

---

## 5. 모델 선택 권장 기준 (검증 결과 반영)

| 우선순위 | 모델 | 조건 | 검증 상태 | 예상 결과 |
|---------|------|------|---------|---------|
| **현재 운영** | **Qwen2.5-1.5B Q4_K_M** | CPU 환경 | ✅ 검증 완료 | 단순 조회 가능, ~2분 |
| 보류 | EXAONE-3.5-2.4B Q4_K_M | CPU 환경 | ❌ ReAct 실패 | 프롬프트 개선 후 재시도 필요 |
| GPU 확보 시 | EXAONE-3.5-7.8B Q4_K_M | VRAM 8GB | 미검증 | 최고 한국어 품질, 1~2분 |
| 클라우드 API | gpt-4o-mini / Claude | 즉시 | ✅ 정상 | 10~30초, 가장 정확 |

---

## 6. 다음 단계

| 우선순위 | 작업 |
|---------|------|
| 1 | **속도 개선**: Qwen2.5-1.5B 기준 ~2분은 실용성 한계 — 구조적 개선 방안 검토 (Fast Path 레이어) |
| 2 | **라이선스 확인**: EXAONE 비상업 조건이 사내 사용에 해당하는지 LG AI Research 확인 |
| 3 | EXAONE ReAct 재시도 시: 레벨 매핑 명시 프롬프트 + Final Answer 형식 강화 필요 |
| 4 | GPU 확보 시 EXAONE-3.5-7.8B 재테스트 |
