"""NC_NOTI gateway — secured webhook that forwards alarm context to NAT.

Phase 4: adds Bearer-token auth, X-Request-Id response header, empty-message
fallback, and response-shape hardening per docs/nc-noti-gateway-integration.md.

Behavior:
  POST /v1/hive/alarm  →  auth check
                        →  build prompt from NC_NOTI fields
                        →  POST to NAT /v1/chat/completions
                        →  return { message, fallback_used, meta }

On NAT failure, timeout, or empty AI response the gateway returns the caller's
`template_message` with `fallback_used: true`.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from typing import Any

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger("gateway")

app = FastAPI(title="NC_NOTI gateway", version="0.2.0")

# ---------------------------------------------------------------------------
# Configuration (all via env — never commit secrets)
# ---------------------------------------------------------------------------
NAT_BASE_URL = os.getenv("NAT_BASE_URL", "http://127.0.0.1:8080")
NAT_TIMEOUT = float(os.getenv("GATEWAY_NAT_TIMEOUT", "30"))
GATEWAY_PORT = int(os.getenv("GATEWAY_PORT", "8900"))
# If set, every /v1/hive/* request must include Authorization: Bearer <token>.
# Leave unset to disable auth (dev/test only).
AUTH_TOKEN: str | None = os.getenv("GATEWAY_AUTH_TOKEN") or None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _check_auth(authorization: str | None) -> str | None:
    """Return an error string if auth fails, or None if OK."""
    if AUTH_TOKEN is None:
        return None  # auth disabled
    if not authorization:
        return "Authorization header required"
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return "Authorization must be: Bearer <token>"
    if parts[1] != AUTH_TOKEN:
        return "Invalid token"
    return None


def _make_response(
    body: dict[str, Any],
    request_id: str,
    status_code: int = 200,
) -> JSONResponse:
    """Build a JSONResponse with X-Request-Id header."""
    return JSONResponse(
        content=body,
        status_code=status_code,
        headers={"X-Request-Id": request_id},
    )


def _fallback_response(
    template_message: str,
    request_id: str,
    elapsed_ms: int,
    reason: str,
    extra_meta: dict[str, Any] | None = None,
) -> JSONResponse:
    """Standard fallback response when AI path fails."""
    meta: dict[str, Any] = {
        "request_id": request_id,
        "elapsed_ms": elapsed_ms,
        "reason": reason,
    }
    if extra_meta:
        meta.update(extra_meta)
    return _make_response(
        {"message": template_message, "fallback_used": True, "meta": meta},
        request_id,
    )


def _build_nat_prompt(body: dict[str, Any]) -> str:
    """Turn NC_NOTI fields into a single NAT query string."""
    parts: list[str] = []

    event_msg = body.get("event_message", "")
    machine = body.get("machine_name", "")
    level = body.get("event_level", "")
    occur = body.get("occur_time", "")
    send_type = body.get("send_type", "")
    limit = body.get("msg_length_limit", 0)

    parts.append("아래 NMS 알람에 대해 한국어로 요약 메시지를 작성해 주세요.")
    if limit:
        parts.append(f"글자 수 제한: {limit}자 이내.")

    detail_lines = []
    if body.get("event_id"):
        detail_lines.append(f"이벤트 ID: {body['event_id']}")
    if occur:
        detail_lines.append(f"발생 시각: {occur}")
    if machine:
        detail_lines.append(f"장비: {machine}")
    if level:
        detail_lines.append(f"등급: {level}")
    if event_msg:
        detail_lines.append(f"내용: {event_msg}")
    if send_type:
        detail_lines.append(f"발송 유형: {send_type}")

    if detail_lines:
        parts.append("\n".join(detail_lines))

    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.post("/v1/hive/alarm")
async def handle_alarm(
    request: Request,
    x_request_id: str | None = Header(None),
    authorization: str | None = Header(None),
):
    request_id = x_request_id or str(uuid.uuid4())
    t0 = time.perf_counter()

    # --- Auth ---
    auth_err = _check_auth(authorization)
    if auth_err:
        return _make_response(
            {"error": auth_err, "request_id": request_id},
            request_id,
            status_code=401,
        )

    # --- Parse body ---
    try:
        body = await request.json()
    except Exception:
        return _make_response(
            {"error": "Invalid JSON body", "request_id": request_id},
            request_id,
            status_code=400,
        )

    template_message = body.get("template_message", "")

    if not body.get("event_message") and not body.get("event_id"):
        return _make_response(
            {"error": "event_message or event_id required", "request_id": request_id},
            request_id,
            status_code=400,
        )

    # --- Build prompt and call NAT ---
    prompt = _build_nat_prompt(body)
    nat_url = f"{NAT_BASE_URL}/v1/chat/completions"
    payload = {
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
    }

    nat_headers = {"X-Request-Id": request_id}

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(NAT_TIMEOUT, connect=5.0)) as client:
            resp = await client.post(nat_url, json=payload, headers=nat_headers)
            elapsed_ms = round((time.perf_counter() - t0) * 1000)

            if resp.status_code >= 400:
                logger.warning("NAT %s: %s", resp.status_code, resp.text[:300])
                return _fallback_response(
                    template_message, request_id, elapsed_ms, "nat_error",
                    {"nat_status": resp.status_code},
                )

            data = resp.json()
            try:
                content = data["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError):
                logger.warning("NAT response missing choices: %s", json.dumps(data)[:300])
                return _fallback_response(
                    template_message, request_id, elapsed_ms, "nat_parse_error",
                )

            # Empty AI message → fallback
            if not content or not content.strip():
                logger.warning("NAT returned empty message")
                return _fallback_response(
                    template_message, request_id, elapsed_ms, "nat_empty_response",
                )

            model = data.get("model", "unknown")
            usage = data.get("usage", {})

            return _make_response(
                {
                    "message": content,
                    "fallback_used": False,
                    "meta": {
                        "request_id": request_id,
                        "elapsed_ms": elapsed_ms,
                        "nat_model": model,
                        "usage": usage,
                    },
                },
                request_id,
            )

    except httpx.TimeoutException:
        elapsed_ms = round((time.perf_counter() - t0) * 1000)
        logger.warning("NAT timeout after %dms (limit=%ss)", elapsed_ms, NAT_TIMEOUT)
        return _fallback_response(template_message, request_id, elapsed_ms, "nat_timeout")

    except httpx.ConnectError:
        elapsed_ms = round((time.perf_counter() - t0) * 1000)
        logger.warning("NAT unreachable at %s", nat_url)
        return _fallback_response(template_message, request_id, elapsed_ms, "nat_unreachable")


@app.get("/health")
async def health():
    return {"status": "ok", "service": "nc-noti-gateway", "version": "0.2.0"}


def main():
    import uvicorn

    logging.basicConfig(level=logging.INFO)
    auth_status = "enabled" if AUTH_TOKEN else "DISABLED (set GATEWAY_AUTH_TOKEN)"
    logger.info(
        "Gateway v0.2.0 | port %s | NAT %s | auth %s",
        GATEWAY_PORT, NAT_BASE_URL, auth_status,
    )
    uvicorn.run(app, host="0.0.0.0", port=GATEWAY_PORT, log_level="info")


if __name__ == "__main__":
    main()
