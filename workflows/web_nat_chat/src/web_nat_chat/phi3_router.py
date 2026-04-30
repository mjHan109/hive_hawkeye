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

_ROUTER_SYSTEM = (
    "NMS alarm query router. Output JSON only.\n"
    "intents:\n"
    "  history — alarm records over N hours (hours required)\n"
    "  unrecovered — list of open/active alarms\n"
    "  type_count — count alarms by type\n"
    "  analysis — root-cause, why/what/explain event codes, summary, trends, evaluation\n"
    "  unknown — unrelated to NMS alarms\n"
    "levels: 1=critical(긴급) 2=high(높음) default[1,2]. hours default 24.\n"
    'Format: {"intent":"...","hours":N,"levels":[...]}'
)

_PHI3_TIMEOUT = httpx.Timeout(30.0, connect=5.0)

# LLM 없이 키워드만으로 빠르게 intent 분류 (phi3 timeout/오류 시 fallback)
_KW_ANALYSIS = frozenset(["요약", "분석", "원인", "어때", "상황", "평가", "이유", "설명", "추이", "트렌드"])
_KW_UNREC = frozenset(["미복구", "복구 안", "아직", "현재 알람", "활성"])
_KW_TYPE = frozenset(["타입별", "유형별", "종류별", "장비별", "타입 집계", "유형 집계"])
_KW_HISTORY = frozenset(["이력", "최근", "지난", "발생 내역"])


def _keyword_fallback(text: str) -> dict:
    """LLM 없이 keyword만으로 intent 분류 (빠른 경로)."""
    if any(k in text for k in _KW_ANALYSIS):
        return {"intent": "analysis", "hours": 24, "levels": [1, 2]}
    if any(k in text for k in _KW_UNREC):
        return {"intent": "unrecovered", "hours": None, "levels": [1, 2]}
    if any(k in text for k in _KW_TYPE):
        return {"intent": "type_count", "hours": 24, "levels": [1, 2]}
    if any(k in text for k in _KW_HISTORY):
        return {"intent": "history", "hours": 24, "levels": [1, 2]}
    return {"intent": "unknown", "hours": None, "levels": [1, 2]}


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
        "max_tokens": 60,
    }

    try:
        async with httpx.AsyncClient(timeout=_PHI3_TIMEOUT) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            body = resp.json()

        raw = body["choices"][0]["message"]["content"].strip()
        result = json.loads(raw)
    except Exception:
        fb = _keyword_fallback(text)
        logger.warning("phi3-route: call/parse failed — keyword fallback: %s", fb, exc_info=True)
        return fb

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
