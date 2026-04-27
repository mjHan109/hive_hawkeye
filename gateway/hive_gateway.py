"""NC_NOTI gateway via Hive graph — alarm goes through intake → nat-query → respond.

Unlike stub.py (direct NAT), this gateway runs the full Hive agent graph so you
can see orchestration logs (node transitions, tool calls, judge verdicts) in the
terminal.

Start from hive_proj/hive/:
    cd /path/to/hive_proj/hive
    uv run python ../gateway/hive_gateway.py

Port: GATEWAY_HIVE_PORT (default 8901)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
import uuid
from typing import Any

# ---------------------------------------------------------------------------
# Hive framework path setup (must come before framework imports)
# ---------------------------------------------------------------------------
_hive_dir = os.path.join(os.path.dirname(__file__), "..", "hive")
_hive_core = os.path.join(_hive_dir, "core")
if _hive_core not in sys.path:
    sys.path.insert(0, _hive_core)
if _hive_dir not in sys.path:
    sys.path.insert(0, _hive_dir)

import httpx  # noqa: E402
from fastapi import FastAPI, Header, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

logger = logging.getLogger("gateway.hive")

app = FastAPI(title="NC_NOTI Hive gateway", version="0.2.0")


# ---------------------------------------------------------------------------
# HiveStepCollector — captures node events from Hive framework logs
# ---------------------------------------------------------------------------
import re  # noqa: E402

_NODE_START_RE = re.compile(r"\[([^\]]+)\] (?:iter=0: running LLM|Tools available)")
_NODE_LLM_RE = re.compile(r"\[([^\]]+)\] LLM response \((\d+)ms\).*?tool_calls=\[([^\]]*)\].*?model=(\S+)")
_NODE_TOOL_RE = re.compile(r"\[([^\]]+)\] tool_call: (\w+)\(")
_NODE_DONE_RE = re.compile(r"\[([^\]]+)\] iter=0: LLM done \((\d+)ms\)")
_NODE_JUDGE_RE = re.compile(r"\[([^\]]+)\] iter=0: judge verdict=(\w+)")
_WORKER_DONE_RE = re.compile(r"Worker completed: ([^\s]+)")


class HiveStepCollector(logging.Handler):
    """Temporary log handler that collects per-node execution events."""

    def __init__(self):
        super().__init__(level=logging.INFO)
        self.steps: dict[str, dict] = {}  # node_id → step dict
        self._order = 0

    def emit(self, record):
        msg = record.getMessage()
        # Node start
        m = _NODE_START_RE.search(msg)
        if m:
            nid = m.group(1)
            if nid not in self.steps:
                self._order += 1
                self.steps[nid] = {
                    "node": nid, "order": self._order,
                    "start_ts": time.time(), "elapsed_ms": 0,
                    "tools_called": [], "model": None,
                    "judge": None, "status": "running",
                }
        # Tool call
        m = _NODE_TOOL_RE.search(msg)
        if m:
            nid, tool = m.group(1), m.group(2)
            if nid in self.steps and tool != "set_output" and tool not in self.steps[nid]["tools_called"]:
                self.steps[nid]["tools_called"].append(tool)
        # LLM response with model
        m = _NODE_LLM_RE.search(msg)
        if m:
            nid = m.group(1)
            if nid in self.steps:
                self.steps[nid]["model"] = m.group(4)
        # Node done
        m = _NODE_DONE_RE.search(msg)
        if m:
            nid, ms = m.group(1), int(m.group(2))
            if nid in self.steps:
                self.steps[nid]["elapsed_ms"] = ms
        # Judge verdict
        m = _NODE_JUDGE_RE.search(msg)
        if m:
            nid = m.group(1)
            if nid in self.steps:
                self.steps[nid]["judge"] = m.group(2)
        # Worker completed
        m = _WORKER_DONE_RE.search(msg)
        if m:
            nid = m.group(1)
            if nid in self.steps:
                self.steps[nid]["status"] = "completed"

    def get_steps(self) -> list[dict]:
        result = []
        for s in sorted(self.steps.values(), key=lambda x: x["order"]):
            if s["elapsed_ms"] == 0 and s.get("start_ts"):
                s["elapsed_ms"] = round((time.time() - s["start_ts"]) * 1000)
            step = {
                "node": s["node"],
                "elapsed_ms": s["elapsed_ms"],
                "status": s["status"],
                "tools_called": s["tools_called"],
            }
            if s["model"]:
                step["model"] = s["model"]
            if s["judge"]:
                step["judge"] = s["judge"]
            result.append(step)
        return result

GATEWAY_HIVE_PORT = int(os.getenv("GATEWAY_HIVE_PORT", "8901"))
AUTH_TOKEN: str | None = os.getenv("GATEWAY_AUTH_TOKEN") or None

# ---------------------------------------------------------------------------
# Hive agent — lazy-loaded on first request
# ---------------------------------------------------------------------------
_agent = None
_agent_lock = asyncio.Lock()


async def _get_agent():
    global _agent
    if _agent is not None:
        return _agent
    async with _agent_lock:
        if _agent is not None:
            return _agent
        from exports.nms_alarm_agent.agent import NmsAlarmAgent
        from exports.nms_alarm_agent.config import RuntimeConfig

        logger.info("Initializing Hive NMS Alarm Agent (first request)...")

        from exports.nms_alarm_agent.config import default_config as _default_cfg

        # HIVE_MODEL: explicit override; otherwise fall back to ~/.hive/configuration.json
        hive_model = os.environ.get("HIVE_MODEL") or _default_cfg.model
        # Support both HIVE_API_BASE and HIVE_API_BASE_URL (common typo)
        hive_api_base = os.environ.get("HIVE_API_BASE") or os.environ.get("HIVE_API_BASE_URL") or None

        # API key: for Anthropic models prefer Claude Code token over OPENAI_API_KEY
        # (OPENAI_API_KEY may be set to a local-server dummy like sk-no-key-required)
        is_anthropic = hive_model.startswith("anthropic/") or hive_model.startswith("claude")
        if is_anthropic and not hive_api_base:
            api_key = os.environ.get("ANTHROPIC_API_KEY") or None
            if not api_key:
                try:
                    from framework.runner.runner import get_claude_code_token
                    api_key = get_claude_code_token()
                    logger.info("Using Claude Code subscription token for Hive orchestration")
                except Exception:
                    pass
        else:
            api_key = os.environ.get("HIVE_API_KEY") or os.environ.get("OPENAI_API_KEY") or None

        if not api_key:
            logger.warning("No API key found for Hive orchestration — LLM calls may fail")

        max_tokens = 4096
        logger.info(
            "Hive orchestration model: %s (max_tokens=%d, api_base=%s)",
            hive_model, max_tokens, hive_api_base or "default",
        )
        config = RuntimeConfig(model=hive_model, api_key=api_key, max_tokens=max_tokens, api_base=hive_api_base)
        agent = NmsAlarmAgent(config=config)
        await agent.start()
        logger.info("Hive agent ready — MCP bridge connected, graph loaded")
        _agent = agent
        return _agent


# ---------------------------------------------------------------------------
# Helpers (same auth + response helpers as stub.py)
# ---------------------------------------------------------------------------

def _check_auth(authorization: str | None) -> str | None:
    if AUTH_TOKEN is None:
        return None
    if not authorization:
        return "Authorization header required"
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return "Authorization must be: Bearer <token>"
    if parts[1] != AUTH_TOKEN:
        return "Invalid token"
    return None


def _make_response(body: dict, request_id: str, status_code: int = 200) -> JSONResponse:
    return JSONResponse(content=body, status_code=status_code, headers={"X-Request-Id": request_id})


def _build_query(body: dict[str, Any]) -> str:
    """Turn NC_NOTI fields into a natural-language query for the Hive intake node."""
    parts = []
    if body.get("event_message"):
        parts.append(body["event_message"])
    if body.get("machine_name"):
        parts.append(f"장비: {body['machine_name']}")
    if body.get("event_level"):
        parts.append(f"등급: {body['event_level']}")
    if body.get("occur_time"):
        parts.append(f"발생: {body['occur_time']}")
    if body.get("send_type"):
        parts.append(f"발송: {body['send_type']}")
    limit = body.get("msg_length_limit")
    if limit:
        parts.append(f"{limit}자 이내로 요약해 주세요.")
    return "  ".join(parts) if parts else "알람 요약해 주세요."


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

    auth_err = _check_auth(authorization)
    if auth_err:
        return _make_response({"error": auth_err, "request_id": request_id}, request_id, 401)

    try:
        body = await request.json()
    except Exception:
        return _make_response({"error": "Invalid JSON body", "request_id": request_id}, request_id, 400)

    template_message = body.get("template_message", "")

    if not body.get("event_message") and not body.get("event_id"):
        return _make_response(
            {"error": "event_message or event_id required", "request_id": request_id},
            request_id, 400,
        )

    query = _build_query(body)
    logger.info("[%s] Hive graph start: %s", request_id, query[:120])

    try:
        agent = await _get_agent()
        result = await agent.trigger_and_wait(
            "default",
            {"user_query": query},
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000)

        if result and result.success:
            # Extract the summary from the graph output
            output = result.output or {}
            message = (
                output.get("summary")
                or output.get("nat_response")
                or output.get("final_answer")
                or ""
            )
            if isinstance(message, dict):
                message = json.dumps(message, ensure_ascii=False)

            if not message or not message.strip():
                logger.warning("[%s] Hive graph succeeded but empty output", request_id)
                return _make_response(
                    {"message": template_message, "fallback_used": True,
                     "meta": {"request_id": request_id, "elapsed_ms": elapsed_ms, "reason": "hive_empty_output"}},
                    request_id,
                )

            logger.info("[%s] Hive graph done in %dms", request_id, elapsed_ms)
            return _make_response(
                {"message": message, "fallback_used": False,
                 "meta": {"request_id": request_id, "elapsed_ms": elapsed_ms, "path": "hive_graph"}},
                request_id,
            )
        else:
            error_msg = getattr(result, "error", "unknown") if result else "no result"
            logger.warning("[%s] Hive graph failed: %s", request_id, error_msg)
            return _make_response(
                {"message": template_message, "fallback_used": True,
                 "meta": {"request_id": request_id, "elapsed_ms": elapsed_ms, "reason": "hive_error",
                          "detail": str(error_msg)[:200]}},
                request_id,
            )

    except Exception as e:
        elapsed_ms = round((time.perf_counter() - t0) * 1000)
        logger.exception("[%s] Hive gateway error", request_id)
        return _make_response(
            {"message": template_message, "fallback_used": True,
             "meta": {"request_id": request_id, "elapsed_ms": elapsed_ms, "reason": "gateway_error",
                      "detail": str(e)[:200]}},
            request_id,
        )


def _chat_response(message: str, hive_steps: list | None = None, elapsed_ms: int = 0):
    """Build an OpenAI-compatible chat completion response with optional hive_steps."""
    body: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "object": "chat.completion",
        "model": "hive-nms-alarm-agent",
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": message},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }
    if hive_steps:
        body["hive_steps"] = hive_steps
        nodes = [s["node"] for s in hive_steps]
        body["hive_path"] = " → ".join(nodes)
        body["hive_total_ms"] = elapsed_ms
    return JSONResponse(body)


@app.post("/v1/chat/completions")
async def handle_chat_completions(request: Request):
    """OpenAI-compatible endpoint — web_nat_chat connects here instead of NAT.

    Runs the Hive graph and returns the result in OpenAI chat completion format
    with additional `hive_steps` showing per-node execution detail.
    """
    t0 = time.perf_counter()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON"}, status_code=400)

    messages = body.get("messages", [])
    query = ""
    for m in reversed(messages):
        if m.get("role") == "user" and m.get("content", "").strip():
            query = m["content"].strip()
            break
    if not query:
        return JSONResponse({"error": "No user message found"}, status_code=400)

    logger.info("[chat] Hive graph start: %s", query[:120])

    # Attach step collector to Hive framework loggers
    collector = HiveStepCollector()
    hive_loggers = [
        logging.getLogger("framework.graph.event_loop_node"),
        logging.getLogger("framework.graph.executor"),
        logging.getLogger("framework.graph.worker_agent"),
    ]
    for hl in hive_loggers:
        hl.addHandler(collector)

    try:
        agent = await _get_agent()
        result = await agent.trigger_and_wait("default", {"user_query": query})
        elapsed_ms = round((time.perf_counter() - t0) * 1000)
        steps = collector.get_steps()

        if result and result.success:
            output = result.output or {}
            message = (
                output.get("summary")
                or output.get("nat_response")
                or output.get("final_answer")
                or "(응답 없음)"
            )
            if isinstance(message, dict):
                message = json.dumps(message, ensure_ascii=False)

            logger.info("[chat] Hive graph done in %dms — %d steps", elapsed_ms, len(steps))
            return _chat_response(message, steps, elapsed_ms)
        else:
            error_msg = getattr(result, "error", "unknown") if result else "no result"
            logger.warning("[chat] Hive graph failed: %s", error_msg)
            return _chat_response(f"Hive 처리 실패: {error_msg}", steps, elapsed_ms)

    except Exception as e:
        elapsed_ms = round((time.perf_counter() - t0) * 1000)
        logger.exception("[chat] Hive error")
        return _chat_response(f"게이트웨이 오류: {e}", collector.get_steps(), elapsed_ms)

    finally:
        for hl in hive_loggers:
            hl.removeHandler(collector)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "nc-noti-hive-gateway", "version": "0.2.0",
            "agent_loaded": _agent is not None}


@app.on_event("shutdown")
async def shutdown():
    if _agent:
        await _agent.stop()
        logger.info("Hive agent stopped")


def main():
    import uvicorn

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    auth_status = "enabled" if AUTH_TOKEN else "DISABLED"
    logger.info("Hive gateway v0.1.0 | port %s | auth %s", GATEWAY_HIVE_PORT, auth_status)
    logger.info("Graph: intake → nat-query(nat_chat) → respond")
    logger.info("Hive logs will appear below as requests are processed")
    uvicorn.run(app, host="0.0.0.0", port=GATEWAY_HIVE_PORT, log_level="warning")


if __name__ == "__main__":
    main()
