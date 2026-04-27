# Step 09b — CPU E2E 테스트 전체 결과 및 CPU 전용 운영 방안

**날짜:** 2026-04-23 ~ 2026-04-24  
**목적:** CPU 전용 환경(GPU 없음)에서 NMS 알람 파이프라인이 정상 동작하는지 검증,  
          실패 원인 분석, CPU에서 현실적으로 동작 가능한 대안 도출

---

## 1. 테스트 환경

| 항목 | 값 |
|------|-----|
| 하드웨어 | CPU 전용 (GPU 없음, `-ngl 0`) |
| CPU 스레드 | `-t 20` |
| llama-server 모델 | Hermes-2-Pro-Llama-3-8B-Q4_K_M |
| 컨텍스트 크기 | `-c 8192` |
| 추가 옵션 | `--cache-prompt` (KV 캐시 재사용) |
| llama-server 포트 | `:8081` |
| NAT serve 포트 | `:8080` |
| Hive gateway 포트 | `:8901` |

---

## 2. CPU 실측 속도

### 실측 (이번 세션에서 직접 측정)

| 지표 | 측정값 |
|------|--------|
| Prefill 속도 | **~1.45 tok/s** |
| 생성 속도 | **~1.37 tok/s** |

> Step 07a에서 추정한 ~4 tok/s는 llama-server 로그 기준 낙관적 수치.  
> 실제 E2E 테스트에서 시스템 프롬프트 전체 처리 속도는 ~1.45 tok/s로 측정.

### 토큰 수별 예상 처리 시간

| 설정 파일 | 시스템 프롬프트 토큰 | Prefill 예상 시간 | 비고 |
|-----------|---------------------|------------------|------|
| `config.yml` (기준) | 4,364 토큰 | ~3,010초 (50분) | NAT 15툴 전체 |
| `query.yml` | 1,266 토큰 | **~873초 (14.5분)** | NAT 4툴 협소 |
| `log.yml` | ~877 토큰 | ~605초 (10분) | NAT 2툴 |
| `anomaly.yml` | ~1,099 토큰 | ~758초 (12.6분) | NAT 3툴 |
| `minimal.yml` | ~400 토큰 | **~276초 (4.6분)** | NAT 1툴 최소 |
| **Hive 오케스트레이션 노드** | >8,192 토큰 | **컨텍스트 초과** | — |

---

## 3. 테스트 시나리오별 결과

### 테스트 1 — config.yml + CPU llama-server (NAT 단독)

**목적:** NAT serve가 CPU llama-server를 백엔드로 사용할 때 기본 동작 확인

**설정:**
```bash
NAT_OPENAI_BASE_URL=http://127.0.0.1:8081/v1
NAT_OPENAI_MODEL=hermes-pro
nat serve --config_file configs/config.yml --port 8080
```

**결과:** TIMEOUT (600초)

**원인:**
- config.yml 시스템 프롬프트 4,364 토큰
- ~1.45 tok/s → prefill 단계에만 ~3,010초 소요
- 600초 타임아웃 내에 첫 응답 생성 불가

---

### 테스트 2 — query.yml + CPU llama-server + MCP 브릿지 (Hive E2E)

**목적:** 협소 태스크 설정 + Hive 오케스트레이션 E2E 검증

**설정:**
```bash
# NAT serve
NAT_OPENAI_BASE_URL=http://127.0.0.1:8081/v1 nat serve --config_file configs/query.yml --port 8080
# Hive gateway
HIVE_MODEL=openai/hermes-pro HIVE_API_BASE=http://127.0.0.1:8081
source .env && uv run python ../gateway/hive_gateway.py
```

**쿼리:** `"미복구 긴급 알람 몇 건이야?"`  
**소요:** 206,726ms (206초) → fallback_used: true

**실행 경로 (hive_steps):**

| 노드 | 소요 시간 | 결과 | 호출 툴 |
|------|-----------|------|---------|
| `intake` | 6,312ms | completed (ACCEPT) | — |
| `nat-query` | 187,415ms | running | `nat_chat`, `escalate` |

**원인:**
- `nat-query` 노드가 `nat_chat` 호출 → NAT 응답 대기
- MCP 브릿지 타임아웃(120초) → `RuntimeError("NAT request timed out after 120.0s")`
- `nat-query` LLM이 `escalate` 호출 → 실행 취소

**구조적 PASS 항목:**
- Hive 에이전트 초기화, 그래프 로드: ✅
- `intake` 노드 실행 (gpt-4o-mini, 6.3초): ✅
- MCP 브릿지 연결, `nat_chat` 툴 디스커버리: ✅
- `nat_chat` 호출 → NAT HTTP 전달: ✅
- 폴백 경로 (`escalate` → `fallback_used: true`): ✅

---

### 테스트 3 — minimal.yml + CPU llama-server (NAT 단독)

**목적:** 단일 툴 최소 설정으로 CPU 처리 가능 여부 확인

**설정:**
```yaml
# minimal.yml: 1 tool, max_tokens=256, use_native_tool_calling=false
llm_name: agent_llm
tool_names: [list_unrecovered_critical_alarms]
```

**결과:** TIMEOUT (타임아웃 연장 후에도 11분+ 소요)

**원인:**
- minimal.yml 시스템 프롬프트 ~400 토큰
- ~1.45 tok/s → prefill ~276초 + 응답 생성 ~100초+
- ReAct 1사이클에 최소 6–8분 소요; 타임아웃 내 완료 불가

---

### 테스트 4 — HIVE_MODEL=openai/hermes-pro (Hive 오케스트레이션을 CPU로)

**목적:** Hive 오케스트레이션 LLM 자체를 CPU llama-server로 교체

**설정:**
```bash
export HIVE_MODEL=openai/hermes-pro
export HIVE_API_BASE=http://127.0.0.1:8081
```

**결과:** FATAL — 두 가지 근본적 문제 발견

**문제 1 — 컨텍스트 초과:**
```
llama-server: Context size has been exceeded
```
- Hive 노드 시스템 프롬프트(목표 + 제약 + 툴 스키마 + 프로토콜): >8,192 토큰
- llama-server `-c 8192` 컨텍스트 한도 초과

**문제 2 — 에이전트 프로토콜 미준수:**
```
[intake] LLM response (2548838ms=42분) tool_calls=[] model=hermes-pro
→ 응답: "<숫자> 건" (텍스트만 생성, set_output 호출 없음)
→ auto-escalating after text-only streak
```
- Hermes-2-Pro 8B Q4가 Hive 에이전트 프로토콜(`set_output`, `escalate` 툴 호출)을 따르지 않음
- 일반 텍스트 응답만 생성 → Hive가 강제 escalate

**결론:** Hive 오케스트레이션 레이어는 CPU llama-server와 근본적으로 호환 불가

---

## 4. 발견된 오류 및 해결 이력

| 오류 | 원인 | 해결 방법 |
|------|------|-----------|
| `ModuleNotFoundError: No module named 'fastapi'` | hive venv에 fastapi 미포함 | `uv add --dev fastapi` |
| `litellm.AuthenticationError: sk-no-key-required` | `OPENAI_API_KEY`가 로컬 더미값 → 실제 OpenAI에 전달 | `HIVE_API_BASE` 추가로 로컬 서버로 라우팅 |
| `LLM Provider NOT provided: model=hermes-pro` | litellm은 `provider/model` 형식 필요 | `HIVE_MODEL=openai/hermes-pro`로 수정 |
| `NotFoundError: model 'hermes-pro' does not exist` | `HIVE_API_BASE_URL`(오타) + 포트 8001(오류) → 실제 OpenAI로 라우팅 | gateway에 `HIVE_API_BASE_URL` 폴백 추가; `.env` 포트 8001→8081 수정 |
| `Context size has been exceeded` | Hive 노드 프롬프트 >8192 토큰 | 해결 불가 (CPU 모델 제약) |
| `[intake] 2548838ms, tool_calls=[]` | Hermes 8B가 Hive 프로토콜 미준수 | 해결 불가 (모델 능력 제약) |

---

## 5. 핵심 결론

### CPU 전용 환경의 현실적 제약

| 제약 | 내용 |
|------|------|
| **속도** | Hermes-2-Pro 8B Q4: ~1.45 tok/s → 400토큰 prefill에 ~276초 |
| **컨텍스트** | Hive 오케스트레이션 프롬프트 >8,192 토큰 → llama-server 컨텍스트 초과 |
| **프로토콜 준수** | 8B 모델이 Hive의 `set_output`/`escalate` 에이전트 프로토콜 미준수 |
| **결론** | **Hermes-2-Pro 8B Q4 + CPU 조합으로는 NMS 파이프라인 정상 운영 불가** |

### 정상 동작 확인 조건

| 조건 | 결과 |
|------|------|
| NAT + OpenAI API (gpt-4o-mini) | ✅ 정상 (query.yml 검증) |
| Hive + NAT + OpenAI API | ✅ 구조 검증 (intake → nat-query 경로 확인) |
| NAT + GPU llama-server (`-ngl 99`) | GPU 환경 미확보로 미검증 |
| NAT + CPU llama-server | ❌ 타임아웃 |
| Hive + CPU llama-server | ❌ 컨텍스트 초과 + 프로토콜 미준수 |

---

## 6. CPU 전용 운영 가능한 대안 방법

### 옵션 1 — Hive 제거, NAT 단독 + 초소형 모델

**핵심 아이디어:** Hive 오케스트레이션을 제거하면 Hive 노드 프롬프트(>8,192 토큰) 문제가 사라짐.  
NAT의 ReAct 파이프라인만 남으면, `minimal.yml`의 ~400 토큰이 유일한 병목.

**고려 모델 (Q4_K_M 기준, CPU):**

| 모델 | 크기 | 예상 tok/s (20 스레드) | 400토큰 prefill | ReAct 가능성 |
|------|------|----------------------|----------------|-------------|
| Hermes-2-Pro-Llama-3-8B | 4.9GB | ~1.5 tok/s | ~267초 | 가능하나 너무 느림 |
| **Phi-3-mini-4k (3.8B)** | 2.3GB | **~3–4 tok/s** | **~100–133초** | **높음** (instruction tuning 강점) |
| **Phi-3.5-mini (3.8B)** | 2.3GB | **~3–4 tok/s** | **~100–133초** | **높음** (Phi-3 개선판) |
| Qwen2.5-3B-Instruct | 1.9GB | ~4–5 tok/s | ~80–100초 | 중간 (한국어 양호) |
| gemma-2-2b-it | 1.6GB | ~5–6 tok/s | ~67–80초 | 중간 |
| TinyLlama-1.1B | 0.7GB | ~8–12 tok/s | ~33–50초 | 낮음 (ReAct 복잡 쿼리 어려움) |

**추천:** `Phi-3.5-mini-instruct` Q4_K_M — 3.8B임에도 instruction following 강점,  
ReAct 형식 준수 보고 사례 있음. minimal.yml (~400 토큰) 조합 시 ~2–3분으로 단축 가능.

**테스트 명령어:**
```bash
# Phi-3.5-mini 다운로드 (huggingface)
# llama-server 기동
llama-server -m Phi-3.5-mini-instruct-Q4_K_M.gguf \
  -c 4096 -t 20 -ngl 0 \
  --cache-prompt \
  --port 8081

# NAT 기동 (1툴 최소 설정)
cd workflows/nms_alarm_query
NAT_OPENAI_BASE_URL=http://127.0.0.1:8081/v1 \
NAT_OPENAI_MODEL=phi-3.5-mini \
nat run --config_file configs/minimal.yml \
  --input "미복구 긴급 알람이 몇 건이야?"
```

---

### 옵션 2 — NAT 없이 직접 DB 조회 + LLM 요약 (경량 파이프라인)

**핵심 아이디어:** ReAct 루프 완전 제거. SQL 쿼리를 코드로 직접 실행 후,  
LLM에는 "결과 요약"만 요청. LLM 입력 토큰을 최소화.

```
[사전 정의 SQL] → DB 직접 실행 → 결과 텍스트 → LLM 요약 (짧은 프롬프트)
```

**장점:**
- LLM 프롬프트: 100–200 토큰 (지침 없이 요약만)
- 툴 호출 불필요 → ReAct 루프 없음
- CPU에서도 수십 초 내 응답 가능

**단점:**
- 유연한 자연어 질의 불가 (사전 정의 쿼리만)
- "최근 6시간 긴급 알람" 같은 동적 파라미터 처리를 코드로 직접 구현해야 함

**구현 위치 후보:** `integrations/direct_query/` 신규 모듈

---

### 옵션 3 — ollama + 경량 모델 (운영 편의성)

**핵심 아이디어:** llama-server 대신 [ollama](https://ollama.com/)로 모델 관리.  
OpenAI 호환 API 제공 → NAT 설정 변경 없이 교체 가능.

```bash
# ollama 설치 후
ollama pull phi3.5     # 2.2GB
ollama pull qwen2.5:3b # 1.9GB

# ollama serve → http://localhost:11434/v1 (OpenAI 호환)
NAT_OPENAI_BASE_URL=http://localhost:11434/v1 \
NAT_OPENAI_MODEL=phi3.5 \
nat run --config_file configs/minimal.yml --input "미복구 긴급 알람이 몇 건이야?"
```

**장점:**
- 모델 다운로드/교체 간편
- 멀티 모델 동시 운영 가능
- llama-server와 동일한 NAT 설정으로 전환

---

### 옵션 4 — GPU 확보 (권장 경로)

| 조건 | 예상 속도 | 비고 |
|------|-----------|------|
| VRAM 8GB (RTX 3070 등) | 35–50 tok/s | Hermes-2-Pro 8B 전체 레이어 GPU |
| VRAM 4GB (일부 레이어) | 15–25 tok/s | `-ngl 20` 혼합 모드 |

- query.yml 1,266 토큰 → prefill ~25–36초
- 전체 ReAct 사이클: ~2–3분 (허용 가능)
- Hive 오케스트레이션 포함 시에도 컨텍스트 초과 문제 해결 (`-c 16384` 이상 설정)

---

## 7. 추천 다음 단계 (우선순위 순)

| 우선순위 | 조치 | 기대 결과 |
|---------|------|-----------|
| 1 | **Phi-3.5-mini Q4_K_M 다운로드 + minimal.yml 테스트** | CPU ~2–3분 내 ReAct 완료 가능 여부 확인 |
| 2 | NAT OpenAI API 백엔드로 재기동 후 Hive E2E PASS 확인 | `fallback_used: false`, hive_path 완전 확인 |
| 3 | GPU 환경 확보 시 `-ngl 99` 재테스트 | Hermes-2-Pro 8B 전체 파이프라인 검증 |
| 4 | 직접 DB 조회 + LLM 요약 경량 파이프라인 프로토타입 | CPU 환경 확실한 대안 |

---

## 8. 세션 요약

이번 세션에서 검증한 핵심 결론:

1. **NAT + OpenAI API**: 정상 동작 ✅ (query.yml, 4툴, 한국어 응답)
2. **Hive + NAT 구조**: 정상 연결 ✅ (intake → nat-query → MCP → NAT 경로 확인)
3. **CPU Hermes-2-Pro 8B**: 속도 부족(~1.45 tok/s), 컨텍스트 부족, 에이전트 프로토콜 미준수로 **전체 파이프라인 운영 불가**
4. **CPU 대안**: Phi-3.5-mini 3.8B Q4_K_M + NAT 단독(Hive 제거) + minimal.yml 조합이 가장 현실적

> Hive는 orchestration 편의성을 제공하지만, CPU 환경에서 실용적 운영을 위해서는  
> Hive를 우회하고 NAT을 직접 사용하거나 GPU를 확보하는 것이 현실적인 경로.
