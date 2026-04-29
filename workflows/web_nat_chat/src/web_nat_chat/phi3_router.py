"""phi3 Query Router: Korean NMS query → intent + params (JSON).

phi3 (small, fast) classifies user intent so the correct DB fetch path
is chosen before calling the heavier analysis LLM.

Fallback: returns None on timeout or error → caller uses regex patterns.
"""

from __future__ import annotations

import json
import logging

import httpx

from web_nat_chat.config import phi3_base_url, phi3_model_name

logger = logging.getLogger(__name__)

_ROUTER_SYSTEM = """You are a query router for an NMS (Network Management System) alarm monitoring system.
The user query may be in Korean. Identify the intent and extract parameters.

Available intents:
  history      – user wants recent alarm history records
  unrecovered  – user wants currently open / unrecovered alarms
  type_count   – user wants alarm count grouped by equipment type
  analysis     – user wants summary, root-cause analysis, or situation overview
  unknown      – query is unrelated to NMS alarms

Rules:
- Alarm severity levels: 1=critical(긴급), 2=high(높음). Default [1,2] if unspecified.
- Time window hours: integer. Default 24 if unspecified.
- "history" requires a time window (hours). "unrecovered" and "type_count" do not.
- If query contains analysis words (요약,분석,원인,어때,상황,평가,이유,설명) → analysis.

Respond ONLY with a single JSON object, no explanation:
{"intent": "<intent>", "hours": <integer_or_null>, "levels": <array_or_null>}"""

_PHI3_TIMEOUT = httpx.Timeout(15.0, connect=5.0)


async def phi3_route(text: str) -> dict | None:
    """Classify NMS query intent via phi3.

    Returns a dict with keys: intent, hours, levels.
    Returns None if phi3 is unavailable or response cannot be parsed.
    """
    base = phi3_base_url()
    model = phi3_model_name()
    url = f"{base}/chat/completions"

    payload: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": _ROUTER_SYSTEM},
            {"role": "user", "content": text},
        ],
        "temperature": 0,
        "max_tokens": 80,
    }
    # json_object mode if server supports it (llama.cpp does via grammar)
    payload["response_format"] = {"type": "json_object"}

    try:
        async with httpx.AsyncClient(timeout=_PHI3_TIMEOUT) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            body = resp.json()

        raw = body["choices"][0]["message"]["content"].strip()
        result = json.loads(raw)
    except Exception:
        logger.warning("phi3-route: call/parse failed — falling back to regex", exc_info=True)
        return None

    intent = str(result.get("intent", "unknown")).lower()
    if intent not in ("history", "unrecovered", "type_count", "analysis", "unknown"):
        intent = "unknown"

    hours_raw = result.get("hours")
    try:
        hours = max(1, min(int(hours_raw), 168)) if hours_raw is not None else 24
    except (ValueError, TypeError):
        hours = 24

    levels_raw = result.get("levels")
    try:
        levels = sorted({int(lv) for lv in levels_raw if int(lv) in (1, 2)}) if levels_raw else [1, 2]
    except (ValueError, TypeError):
        levels = [1, 2]
    if not levels:
        levels = [1, 2]

    out = {"intent": intent, "hours": hours, "levels": levels}
    logger.info("phi3-route ok: %s | query=%s", out, text[:60])
    return out
