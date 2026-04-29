# Step 17 — CPU 성능 분석 및 SSE4.2 재빌드

**날짜:** 2026-04-27  
**목적:** 현재 하드웨어 실측 기반 성능 계산 → SSE4.2 활성화 재빌드

---

## 1. 현재 하드웨어 스펙

| 항목 | 값 |
|------|-----|
| CPU | Intel Xeon L5640 × 2소켓 |
| 코어 | 6코어/소켓 × 2 = 12물리 / 24논리 |
| 클럭 | 2.27 GHz |
| L3 캐시 | 12MB/소켓 (소켓당 독립) |
| 메모리 | 32GB DDR3 3채널/소켓 |
| SIMD | SSE4.1, SSE4.2 지원 (AVX 없음, Westmere 2010) |
| **빌드 상태** | `-march=nocona` (SSE3만 사용), `GGML_SSE42=OFF` |

---

## 2. 근본 원인: SSE4.2 미활성화

```
빌드 당시 conda CMAKE_C_FLAGS: -march=nocona -mtune=haswell ...
GGML_NATIVE=ON 이지만 nocona 기준으로 CPU 감지
→ GGML_SSE42=OFF (SSE4.2 미사용)
→ GGML_AVX=OFF, GGML_AVX2=OFF (L5640에 AVX 없음, 정상)
```

L5640은 SSE4.1 / SSE4.2를 **지원하지만** 현재 빌드가 이를 사용하지 않음.

---

## 3. 퍼포먼스 계산 모델

### Generation 속도 (메모리 대역폭 지배)

```
tok/s = 유효메모리대역폭(GB/s) / 모델크기(GB)
```

| 측정값 | 계산 |
|--------|------|
| 현재 1.95 tok/s × 1.6 GB | = 3.12 GB/s 유효 대역폭 |
| 이론치 ~48 GB/s (DDR3 3ch×2) | 효율 6.5% |

효율이 낮은 이유: **SSE3 전용 행렬곱(DPPS 미사용) + 양자화 디코딩 오버헤드**

### Prefill 속도 (계산량 지배)

```
현재: 342 입력토큰 → ~57s = 6 tok/s
```

SSE4.1 DPPS (Dot Product Single-Precision): 행렬곱 연산 직접 가속  
→ Prefill에서도 15~20% 단축 예상

---

## 4. 현재 하드웨어 최적화 시나리오

| 시나리오 | Generation | Prefill | 총시간(200tok) | 비용 |
|---------|-----------|---------|----------------|------|
| 현재 (SSE3, Q4_K_M) | 1.95 tok/s | ~57s | **~161s** | 기준 |
| **SSE4.2 재빌드** | 2.3~2.5 tok/s | ~45s | **~125s** | 무료 |
| Q2_K 양자화 | ~3.5 tok/s | ~30s | **~87s** | 품질 검증 필요 |
| SSE4.2 + Q2_K | ~4.2 tok/s | ~24s | **~72s** | 품질 위험 |

---

## 5. 대안 CPU 성능 추정

| CPU | SIMD | 메모리 BW | 예상 Generation | 예상 총시간 | 비고 |
|-----|------|-----------|----------------|------------|------|
| L5640 ×2 (현재) | SSE4.2 | DDR3 ~48GB/s | 1.95 tok/s | ~161s | 기준 |
| L5640 ×2 **재빌드** | SSE4.2 활성 | 동일 | ~2.4 tok/s | ~125s | 무료 |
| Ryzen 9 5900X | AVX2 | DDR4-3200 51GB/s | ~7~9 tok/s | ~30~40s | 중고 ~30만원 |
| i7-13700K | AVX2 | DDR5-5600 89GB/s | ~10~14 tok/s | ~20~28s | 중고 ~50만원 |
| Ryzen 9 7950X | AVX2 | DDR5 89GB/s | ~14~18 tok/s | ~15~20s | ~80만원 |
| Cloud API (Claude/GPT) | — | — | — | **2~3s** | 쿼리당 ~0.01~0.05원 |

> 계산 근거: AVX2 = SIMD 2×폭 + 클럭 2× + IPC 3× (Zen3/Raptor Lake vs Westmere) → 종합 5~8× 향상

---

## 6. 아키텍처 관점: CPU 한계의 실제 범위

### CPU로 가능한 것 (현재 구현 완료)

| 기능 | 방법 | 응답시간 |
|------|------|---------|
| Fast Path (이력/미복구/타입집계) | DB 직접 쿼리 | 3~10ms |
| Summary Cache (요약/분석/상황) | 5분마다 백그라운드 갱신 | <1ms |
| HawkEye 에이전트 4개 | 코드 기반 (LLM 불필요) | ~10ms |

### CPU에서 실질적 한계

| 기능 | 한계 | 해결책 |
|------|------|--------|
| 특정 장비 ad-hoc 분석 | ~161s (→재빌드 후 ~125s) | 수용 or Cloud 하이브리드 |
| 동시 LLM 다중 요청 | 직렬 처리만 가능 | 스케줄러 큐잉 |
| 실시간 LLM 스트리밍 TTFB | Prefill=~57s | 캐시로 우회 |

### HawkEye 에이전트별 CPU 가능 여부

| 에이전트 | LLM 필요? | CPU 가능? | 구현 방법 |
|---------|----------|----------|---------|
| 운영 감시 | ❌ | ✅ | Fast Path DB 쿼리 |
| 인시던트 요약 | ✅ | ✅ (캐시) | Summary Cache, 5분 주기 |
| 네트워크 폭풍 | ❌ | ✅ | 패턴 매칭 |
| 용량 계획 | ❌ | ✅ | PERF_R_MCH 추세 쿼리 |
| 에너지 분석 | ❌ | ✅ (데이터 필요) | PDU API 연동 |
| 보안 분석 | ✅ | △ (캐시 활용) | 캐시 주기 갱신 |

---

## 7. SSE4.2 재빌드 실행

### 빌드 명령

```bash
cd /home/bigeye/mjhan/NeMo/hive_proj/llama.cpp
cmake -B build-sse42 \
  -DCMAKE_BUILD_TYPE=Release \
  -DGGML_NATIVE=OFF \
  -DGGML_SSE42=ON \
  -DCMAKE_C_FLAGS="-march=westmere -O3 -ftree-vectorize" \
  -DCMAKE_CXX_FLAGS="-march=westmere -O3 -ftree-vectorize -fvisibility-inlines-hidden"
cmake --build build-sse42 -j 12
```

### 검증 방법

```bash
# 기존 바이너리 vs 새 바이너리 동일 프롬프트 속도 비교
llama-bench -m /path/to/exaone.gguf -p 342 -n 200 -t 20
```

---

## 8. 결과 (재빌드 후 업데이트 예정)

| 지표 | 기존 (SSE3) | 재빌드 (SSE4.2) | 향상률 |
|------|------------|----------------|--------|
| Generation tok/s | 1.95 | TBD | TBD |
| Prefill (342tok) | ~57s | TBD | TBD |
| 총 응답시간 | ~161s | TBD | TBD |

---

## 9. 다음 단계

- [ ] SSE4.2 재빌드 결과 측정 후 이 문서 업데이트
- [ ] Q2_K 모델로 품질/속도 트레이드오프 실험 (선택)
- [ ] Step 18: HawkEye 판단 모델 + 로깅 인프라 구현
