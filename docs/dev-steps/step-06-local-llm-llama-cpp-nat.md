# Step 06 — 로컬 LLM (llama.cpp) + NAT 연동 정리

## 범위

CPU에서 **Phi 미니급 GGUF**를 **`llama-server`(llama.cpp)** 로 띄우고, **NeMo NAT** (`nms_alarm_query`)가 **OpenAI 호환 API**로 붙는 흐름까지의 진행 상황과 남은 작업을 한 파일에 모은다. Hive 오케스트레이션과는 별개 축이다.

---

## 지금까지 한 내용

### 1) 개념 정리

- **NAT**는 워크플로·`react_agent`·툴 호출을 담당하고, LLM은 **`llms.agent_llm`이 가리키는 OpenAI 호환 HTTP 엔드포인트**를 호출한다.
- **추론 서버**는 GPU 전용이 아니며, **`llama-server`** 가 GGUF를 로드해 CPU 추론을 수행한다.
- NAT `config.yml`의 **`model_name`** 은 클라우드 모델 카탈로그가 아니라, **해당 엔드포인트가 받는 `model` 문자열**과 맞추면 된다. `llama-server`는 **`--alias`(또는 `-a`)** 로 고정하거나, 기동 후 **`GET /v1/models`** 로 `id`를 확인한다.

### 2) 빌드 환경 (이 머신 기준)

- 시스템 **GCC 8**만 쓸 경우 `std::filesystem` 관련 **`undefined reference`** 로 링크가 실패할 수 있다.
- **조치:** Miniconda `base`에 **`conda-forge::cmake`**, **`conda-forge::cxx-compiler`(GCC 14)** 를 설치하고, **`conda activate base`** 한 뒤 `cmake` / 빌드를 수행한다.
- **`cmake` 미설치** 오류는 위 conda `cmake`로 해소한다.

### 3) llama.cpp / `llama-server` 빌드

- 저장소 예시 경로: `hive_proj/llama.cpp` (clone 위치는 환경마다 다를 수 있음).
- 권장 빌드 순서 (conda base 활성화 후):

  ```bash
  cd /path/to/llama.cpp
  rm -rf build
  cmake -B build -DCMAKE_BUILD_TYPE=Release
  cmake --build build -j"$(nproc)" --target llama-server
  ```

- 산출물: `build/bin/llama-server`
- 터미널 로그에서 **`[100%] Built target llama-server`** 까지 나오면 빌드 완료.

### 4) NAT 설정 변경 (`hive_proj`)

- **`workflows/nms_alarm_query/configs/config.yml`**
  - `llms.agent_llm`에 다음을 반영했다.
    - **`base_url`**: `NAT_OPENAI_BASE_URL` 환경 변수 (기본값: `https://api.openai.com/v1`)
    - **`model_name`**: `NAT_OPENAI_MODEL` 환경 변수 (기본값: `gpt-4o-mini`)
  - **환경 변수를 설정하지 않으면** 이전과 같이 **OpenAI 클라우드**를 가정한다.
- **`workflows/nms_alarm_query/.env.example`**
  - 로컬 `llama-server` 사용 시 넣을 **`NAT_OPENAI_BASE_URL`**, **`NAT_OPENAI_MODEL`**, **`OPENAI_API_KEY`** 예시 주석을 추가했다.

### 5) 겪은 오류와 원인 (참고)

- **`/path/to/your.gguf`**: 문서/예시의 **플레이스홀더 경로**이다. 그대로 쓰면 **`No such file or directory`** 로 모델 로드가 실패한다. **실제 GGUF 절대 경로** 또는 **`-hf` 다운로드**로 바꿔야 한다.
- **`Running without SSL`**, **`no usable GPU`**: 로컬 CPU 빌드/실행에서는 흔한 경고 수준으로 이해하면 된다 (GPU 미사용 시 `--gpu-layers` 무시 등).

---

## 앞으로 해야 할 일 (순서 권장)

### A. GGUF 확보

다음 중 하나로 **실제 파일**을 준비한다.

1. **Hugging Face에서 수동 다운로드**  
   - 예: [microsoft/Phi-3-mini-4k-instruct-gguf](https://huggingface.co/microsoft/Phi-3-mini-4k-instruct-gguf) 의 `Phi-3-mini-4k-instruct-q4.gguf` 등.
2. **`huggingface-cli download`** (CLI 사용 시)
3. **`llama-server`의 `-hf` / `--hf-repo`** 로 받기 (버전·네트워크에 따라 사용법은 공식 `docs/build.md`, `tools/server/README.md` 확인)

### B. `llama-server` 기동

- **NAT `nat serve` 기본 포트(8080)와 겹치지 않게** LLM 전용 포트를 쓴다 (예: **8081**).
- 예시 (모델 파일이 로컬에 있을 때):

  ```bash
  ./build/bin/llama-server \
    -m /절대/경로/모델.gguf \
    --host 0.0.0.0 --port 8081 \
    -ngl 0 -t 8 -c 4096 \
    -a phi-3-mini \
    --chat-template phi3
  ```

- 기동 확인:

  ```bash
  curl -s http://127.0.0.1:8081/v1/models
  ```

### C. NAT 환경 변수 (`workflows/nms_alarm_query/.env`)

실제 `.env`에 예시:

```bash
NAT_OPENAI_BASE_URL=http://127.0.0.1:8081/v1
NAT_OPENAI_MODEL=phi-3-mini
OPENAI_API_KEY=sk-no-key-required
```

`nat serve`는 **항상 `.env`를 자동 로드하지 않을 수 있으므로**, 실행 전 같은 셸에서:

```bash
set -a && source .env && set +a
```

### D. NAT 검증 및 기동

```bash
cd /path/to/hive_proj/workflows/nms_alarm_query
pip install -e .    # 미설치 시
nat validate --config_file configs/config.yml
nat run --config_file configs/config.yml --input "최근 6시간 긴급 알람 보여줘"
nat serve --config_file configs/config.yml --host 0.0.0.0 --port 8080
```

- **`use_native_tool_calling: false`** 유지가 로컬 SLM·ReAct에 유리한 경우가 많다 (현재 `config.yml` 기준).
- CPU 추론은 느릴 수 있으므로 **클라이언트·게이트웨이 타임아웃**도 함께 점검한다.

### E. (선택) UI·상위 경로

- **`web_nat_chat`**: `NAT_BASE_URL`이 위 `nat serve`를 가리키면 브라우저에서 동일 스택을 검증할 수 있다.
- **Hive**: 별도 LLM 키/모델 정책이 있으면 `gateway`·`hive/.env`와 역할이 겹치지 않게 문서화한다.

---

## 검증·마무리

| 항목 | 방법 |
|------|------|
| llama-server | `curl /v1/models`, 간단 chat completion |
| NAT | `nat validate`, `nat run` 한 쿼리 |
| 회귀 | `NAT_OPENAI_*` 제거 시 기존 OpenAI 클라우드 경로로 복귀하는지 |

---

## 알려진 한계

- **GCC 8만 있는 셸**에서 llama.cpp를 다시 빌드하면 동일 링크 오류가 재발할 수 있다 → **conda `cxx-compiler`로 빌드**하거나 **`gcc-toolset`** 등으로 컴파일러를 올릴 것.
- 로컬 Phi는 **도구 호출 JSON·ReAct 파싱**이 클라우드보다 불안정할 수 있어, 실패 시 **`use_native_tool_calling`**, **`max_tokens`**, 프롬프트, 타임아웃을 조정하는 단계가 필요할 수 있다.

---

## 다음 스텝 문서

운영·게이트웨이 쪽은 기존 **`docs/dev-steps/step-05-nc-noti-gateway-design.md`** 및 `docs/hive-nat-integration-roadmap.md` 와 연계한다.
