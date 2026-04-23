# NC_NOTI gateway

Secured webhook that accepts NC_NOTI-shaped alarm JSON, forwards to NAT, and returns an AI-generated message with template fallback.

## Behavior: synchronous NAT forward + template fallback

The gateway forwards the alarm **synchronously** to NAT (`POST /v1/chat/completions`) and returns the AI-generated message. On NAT failure, timeout, empty AI response, or unreachable NAT, it returns the caller's `template_message` with `"fallback_used": true`.

This matches the C++ contract in `docs/nc-noti-gateway-integration.md` §4.3.

## Authentication

Set `GATEWAY_AUTH_TOKEN` to enable Bearer-token auth on all `/v1/hive/*` endpoints.

```bash
export GATEWAY_AUTH_TOKEN="your-secret-token"
```

When set, every request must include:
```
Authorization: Bearer your-secret-token
```

Requests without or with a wrong token get `401 Unauthorized`. If `GATEWAY_AUTH_TOKEN` is unset, auth is disabled (dev/test only).

## Endpoint

```
POST /v1/hive/alarm
GET  /health
```

### Request body (NC_NOTI-compatible)

```json
{
  "event_id": "396453",
  "occur_time": "2026-04-15 05:05:58",
  "machine_name": "SW-CORE-01",
  "event_message": "이용률 99.05% (기준 99.00% 초과)",
  "event_level": "1",
  "template_message": "[긴급] SW-CORE-01 이용률 초과 알람",
  "msg_length_limit": 80,
  "send_type": "SMS"
}
```

| Field | Required | Description |
|-------|----------|-------------|
| `event_message` | yes* | Alarm description (main AI input) |
| `event_id` | yes* | Alarm event ID (*at least one of `event_message` or `event_id` required) |
| `template_message` | no | Fallback message used when AI path fails |
| `occur_time` | no | Alarm timestamp |
| `machine_name` | no | Equipment name |
| `event_level` | no | Severity (1=Critical, 2=High, ...) |
| `msg_length_limit` | no | Character limit hint for AI response |
| `send_type` | no | Delivery type (SMS, Mail, Teams, ...) |

### Response headers

| Header | Always | Description |
|--------|--------|-------------|
| `X-Request-Id` | yes | Echoed from request or auto-generated UUID |

### Response body

**Success:**
```json
{
  "message": "SW-CORE-01 이용률 99.05% 초과. 즉시 확인 필요.",
  "fallback_used": false,
  "meta": {
    "request_id": "abc-123",
    "elapsed_ms": 1973,
    "nat_model": "gpt-4o-mini",
    "usage": { "prompt_tokens": 21, "completion_tokens": 13, "total_tokens": 34 }
  }
}
```

**Fallback:**
```json
{
  "message": "[긴급] SW-CORE-01 이용률 초과 알람",
  "fallback_used": true,
  "meta": { "request_id": "abc-123", "elapsed_ms": 50, "reason": "nat_unreachable" }
}
```

| `meta.reason` | Meaning |
|----------------|---------|
| `nat_timeout` | NAT did not respond within `GATEWAY_NAT_TIMEOUT` |
| `nat_unreachable` | TCP connection to NAT refused |
| `nat_error` | NAT returned HTTP 4xx/5xx |
| `nat_parse_error` | NAT response missing expected fields |
| `nat_empty_response` | NAT returned empty message content |

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `GATEWAY_AUTH_TOKEN` | *(unset = auth disabled)* | Bearer token for `/v1/hive/*` |
| `NAT_BASE_URL` | `http://127.0.0.1:8080` | NAT serve endpoint |
| `GATEWAY_NAT_TIMEOUT` | `30` (seconds) | NAT request timeout |
| `GATEWAY_PORT` | `8900` | Gateway listen port |

## Run

```bash
cd /path/to/hive_proj
export GATEWAY_AUTH_TOKEN="your-secret"   # required for prod
python gateway/stub.py
```

---

## Operator runbook (운영 가이드)

### 시작 전 확인

1. **NAT 실행 확인**: `curl -s http://127.0.0.1:8080/health` → `{"status":"healthy"}`
2. **환경 변수 설정**: `GATEWAY_AUTH_TOKEN`, `NAT_BASE_URL` (`.env` 또는 export)
3. **포트 사용 확인**: `ss -tlnp | grep 8900` → 비어 있어야 함

### 시작

```bash
cd /path/to/hive_proj
export GATEWAY_AUTH_TOKEN="..."
python gateway/stub.py
```

정상 시작 로그:
```
gateway INFO Gateway v0.2.0 | port 8900 | NAT http://127.0.0.1:8080 | auth enabled
```

### 정상 동작 확인

```bash
curl -s http://127.0.0.1:8900/health
# → {"status":"ok","service":"nc-noti-gateway","version":"0.2.0"}

curl -s -X POST http://127.0.0.1:8900/v1/hive/alarm \
  -H "Authorization: Bearer $GATEWAY_AUTH_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"event_message":"테스트 알람","template_message":"대체 메시지"}' \
  | python -m json.tool
# → "fallback_used": false 이면 AI 응답 정상
```

### 장애 시 확인 순서

| 증상 | 확인 | 조치 |
|------|------|------|
| `401 Unauthorized` | `Authorization` 헤더 확인 | `Bearer <token>` 형식, 토큰 값 일치 확인 |
| `fallback_used: true` + `reason: nat_unreachable` | `curl http://127.0.0.1:8080/health` | NAT(nat serve) 재시작 |
| `fallback_used: true` + `reason: nat_timeout` | NAT 터미널 로그 확인 | `GATEWAY_NAT_TIMEOUT` 증가 또는 DB 연결 확인 |
| `fallback_used: true` + `reason: nat_error` | NAT HTTP 상태 코드 확인 | `OPENAI_API_KEY` 만료, LLM 할당량 초과 등 확인 |
| 게이트웨이 자체 미응답 | `ss -tlnp | grep 8900` | 프로세스 확인, 재시작 |

### 폴백 동작 (C++ 측 참고)

- 게이트웨이가 AI 메시지를 생성하지 못하면 **항상** `fallback_used: true`를 반환합니다.
- C++ NC_NOTI는 `fallback_used`가 `true`이면 자체 `template_message`를 사용해도 되고, 응답의 `message` (= 요청 시 보낸 `template_message` 그대로)를 사용해도 됩니다.
- HTTP 자체가 실패하면 (네트워크 단절 등) C++ 측에서 기존 템플릿으로 폴백합니다.

### 로그 위치

- 게이트웨이: 표준 출력 (또는 nohup 사용 시 지정한 로그 파일)
- NAT: `workflows/nms_alarm_query/nat-traces.jsonl` (텔레메트리 활성화 시)

### 주의사항

- **프로덕션 배포 전 CAB/sign-off 필수** — 이 게이트웨이는 PoC입니다. NC_NOTI URL 변경, 방화벽 규칙 변경 없이 운영 환경에 배포하지 마세요.
- `GATEWAY_AUTH_TOKEN`을 `.env` 파일에 넣되 **git에 커밋하지 마세요** (`.gitignore`에 `.env` 포함 확인).

## Future

- Async mode (return `202` + callback URL) for sub-2s NC_NOTI requirements
- `X-Idempotency-Key` / `event_id` dedup
- Hive graph integration (webhook → `process-alarm` node instead of direct NAT)
- mTLS as an alternative to Bearer token
