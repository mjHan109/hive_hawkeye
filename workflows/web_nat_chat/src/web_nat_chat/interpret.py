"""Interpretation Tier: NMS keyword detection → DB bundle → analysis LLM (1 call).

Handles NMS queries not caught by Fast Path.
- DB 3-query bundle fetched by code (no parameter hallucination)
- 1 LLM call: short English system prompt + compact bundle + question
- Calls analyze LLM directly (bypasses NAT ReAct)
- Returns None on failure / non-NMS queries → caller falls through to NAT
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

import httpx

from web_nat_chat.config import analyze_llm_base_url, analyze_llm_model_name, nat_chat_temperature

logger = logging.getLogger(__name__)

# EXAONE 서버가 parallel=1이므로 동시 LLM 요청이 500을 유발 — 직렬화
_LLM_LOCK: asyncio.Lock | None = None


def _get_llm_lock() -> asyncio.Lock:
    global _LLM_LOCK
    if _LLM_LOCK is None:
        _LLM_LOCK = asyncio.Lock()
    return _LLM_LOCK


# ── NMS 쿼리 감지 키워드 ─────────────────────────────────────────────────────
# Fast Path의 _HOURS_RE 패턴 미감지 + 이 키워드 포함 → 해석 티어로 진입
# app.py의 _HISTORY_KEYWORDS/_COUNT_KEYWORDS(라우팅용)와 목적이 다름 (진입 감지용)
_NMS_KEYWORDS = frozenset([
    "알람", "이력", "집계", "장비", "미복구", "이상", "현황",
    "긴급", "높음", "레벨", "타입", "포트", "다운", "이벤트",
    "발생", "요약", "분석", "상황", "건수", "장애",
])

# Analysis LLM system prompt — English output only
_SYSTEM_PROMPT = (
    "You are a network operations analyst. "
    "Use the NMS alarm bundle below to answer in English only. "
    "Level 1=Critical, Level 2=High. "
    "For root-cause questions, use the event name and description in [Active] section. "
    "For recommended actions, use the [Remediation] section. "
    "Be concise and actionable. "
    "If unrelated to the provided data, reply: 'Out of scope'."
)

# 컴팩트 번들 상한 (DB 건수) — 프롬프트 토큰 최소화
_BUNDLE_HIST_LIMIT = 2      # 이력 최근 N건
_BUNDLE_COUNT_LIMIT = 3     # 타입별 집계 상위 N타입
_BUNDLE_CTX_LIMIT = 5       # 미복구 + 영문 이벤트코드 컨텍스트


def _is_nms_query(text: str) -> bool:
    return any(k in text for k in _NMS_KEYWORDS)


def _fmt_ts_short(v: Any) -> str:
    """YYYY-MM-DD HH:MM:SS → MM-DD HH:MM (한 칸 압축)."""
    s = str(v or "")
    if len(s) >= 16 and s[4] == "-":
        return s[5:16]
    return s[:11]


def _compact_event_msg(msg: str | None) -> str:
    """이벤트 메시지를 ~20자로 압축."""
    if not msg:
        return ""
    m = str(msg).strip()
    # 이용률 이벤트 압축
    u = re.search(r"이용률.*?현재\[([0-9.]+)%\].*?기준\[([0-9.]+)%\]", m)
    if u:
        return f"이용률{u.group(1)}%(기준{u.group(2)}%초과)"
    # 응답시간 이벤트 압축
    r2 = re.search(r"응답.*?현재\[([0-9.]+ms)\]", m)
    if r2:
        return f"응답시간{r2.group(1)}초과"
    # 포트 다운
    if "포트 다운" in m or "Port Down" in m.lower():
        return "포트다운"
    # 서비스 포트 다운
    if "서비스 포트" in m:
        return "서비스포트다운"
    return m[:25]


def _build_compact_bundle(
    rows_hist: list[dict],
    rows_cnt: list[dict],
    rows_ctx: list[dict],
    hours: int = 24,
) -> str:
    """3종 DB 결과를 컴팩트 텍스트 번들로 조합한다.
    rows_ctx: EVENT_STATE + EVENT_CD_INFO + V_MCH_INFO JOIN 행 (영문 필드 포함).
    """
    parts: list[str] = []

    # 이력
    if rows_hist:
        items = []
        for r in rows_hist:
            lvl = r.get("EVENT_LEVEL", "?")
            mch = r.get("MCH_ID", "?")
            ts = _fmt_ts_short(r.get("OCCUR_DT"))
            msg = _compact_event_msg(r.get("EVENT_MSG"))
            items.append(f"L{lvl} 장{mch} {ts} {msg}")
        parts.append(f"[이력{hours}h {len(rows_hist)}건] " + " | ".join(items))
    else:
        parts.append(f"[이력{hours}h] 없음")

    # 타입별 집계
    if rows_cnt:
        cnt_parts = [
            f"{r.get('equipment_type_cd', '?')}={r.get('alarm_count', 0)}"
            for r in rows_cnt
        ]
        parts.append("[타입집계] " + " ".join(cnt_parts))
    else:
        parts.append("[타입집계] 없음")

    # 미복구 알람 + 영문 이벤트코드 컨텍스트
    if rows_ctx:
        alarm_items = []
        seen_codes: dict[str, tuple[str, str]] = {}  # cd_id → (CD_NM_EN, UACT_MSG_EN)
        for r in rows_ctx:
            lvl = r.get("EVENT_LEVEL", "?")
            mch = r.get("MCH_NM") or r.get("MCH_IP") or r.get("MCH_ID", "?")
            ts = _fmt_ts_short(r.get("LAST_OCCUR_DT"))
            cd = str(r.get("EVENT_CD") or "?")
            en_nm = str(r.get("CD_NM_EN") or _compact_event_msg(r.get("EVENT_MSG")))
            alarm_items.append(f"L{lvl} {mch} {en_nm}({cd}) {ts}")
            if cd not in seen_codes:
                act = str(r.get("UACT_MSG_EN") or "").strip()
                seen_codes[cd] = (en_nm, act)
        parts.append(f"[Active {len(rows_ctx)}] " + " | ".join(alarm_items))
        if seen_codes:
            rem_parts = [
                f"{cd} {nm}: {act[:80]}" if act else f"{cd} {nm}"
                for cd, (nm, act) in seen_codes.items()
            ]
            parts.append("[Remediation] " + " | ".join(rem_parts))
    else:
        parts.append("[Active] none")

    return "\n".join(parts)


def _fetch_bundle_compact() -> tuple[str, int]:
    """동기: 3종 DB 조회 → 컴팩트 번들 문자열, 총 DB 행 수."""
    from nms_alarm_query.nms_db.scope import mch_scope_params
    from nms_alarm_query.nms_db.session import run_query
    from nms_alarm_query.nms_db.sql_templates import (
        pick_count_by_type_sql,
        pick_event_context_sql,
        pick_recent_critical_sql,
    )
    from nms_alarm_query.register import compute_window_start_utc

    scope = mch_scope_params()
    ws = compute_window_start_utc(24)
    event_levels = [1, 2]

    rows_hist = run_query(
        pick_recent_critical_sql(),
        {"_event_levels": event_levels, "window_start": ws,
         "page_offset": 0, "page_limit": _BUNDLE_HIST_LIMIT, **scope},
    )
    rows_cnt = run_query(
        pick_count_by_type_sql(),
        {"_event_levels": event_levels, "max_rows": _BUNDLE_COUNT_LIMIT},
    )
    rows_ctx = run_query(
        pick_event_context_sql(),
        {"_event_levels": event_levels, "max_rows": _BUNDLE_CTX_LIMIT, **scope},
    )

    total_rows = len(rows_hist) + len(rows_cnt) + len(rows_ctx)
    bundle = _build_compact_bundle(rows_hist, rows_cnt, rows_ctx, hours=24)
    return bundle, total_rows


async def _llm_interpret(user_text: str, bundle: str) -> str:
    """POST to analysis LLM directly (bypasses NAT ReAct). English response."""
    base = analyze_llm_base_url()
    model = analyze_llm_model_name()
    url = f"{base}/chat/completions"
    temp = nat_chat_temperature()

    user_msg = f"{bundle}\n\n[Question] {user_text}"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        "temperature": temp,
        "max_tokens": 250,
    }

    async with _get_llm_lock():
        async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            body = resp.json()

    usage = body.get("usage", {})
    logger.info(
        "interpret-tier LLM ok: prompt_tokens=%s completion_tokens=%s",
        usage.get("prompt_tokens"),
        usage.get("completion_tokens"),
    )
    return body["choices"][0]["message"]["content"]


async def try_interpret_tier(text: str) -> str | None:
    """NMS 키워드 감지 시 DB 번들 + LLM 해석 반환. 비NMS·실패 시 None (NAT fall-through)."""
    if not _is_nms_query(text):
        logger.debug("interpret-tier miss (no NMS keyword): %s", text[:60])
        return None

    loop = asyncio.get_event_loop()
    try:
        bundle, total_rows = await loop.run_in_executor(None, _fetch_bundle_compact)
    except Exception:
        logger.exception("interpret-tier DB bundle error — falling through")
        return None

    logger.info("interpret-tier bundle: total_rows=%s text=%s", total_rows, text[:60])

    try:
        reply = await _llm_interpret(text, bundle)
        return reply
    except Exception:
        logger.exception("interpret-tier LLM error — falling through")
        return None
