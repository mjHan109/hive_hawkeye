"""Fast Path: 패턴 감지 쿼리를 LLM 없이 직접 DB로 처리한다.

감지에 실패하거나 DB 오류 시 None을 반환 → 호출자가 LLM 경로로 fall-through.
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Pattern matchers ──────────────────────────────────────────────────────────

_HOURS_RE = re.compile(r"(?:지난|최근)\s*(\d+)\s*시간")
_LEVEL_URGENT = re.compile(r"긴급")
_LEVEL_HIGH = re.compile(r"높음")
_LIMIT_RE = re.compile(r"(\d+)\s*건")

_DEFAULT_LIMIT = 10
_MAX_LIMIT = 100

# 집계 의도 (history 패스 스킵용 — 이력 표 대신 타입 집계)
_COUNT_KEYWORDS = frozenset(["집계", "타입별", "장비별", "몇 건씩", "분류", "유형별", "종류별", "건수"])
# 해석 의도 → interpret tier / cache fall-through (raw table 대신 LLM 해석이 적합)
_INTERPRET_KEYWORDS = frozenset(["요약", "분석", "설명", "이유", "원인", "평가", "어때", "상황"])

# 미복구 현황 직접 조회 패턴
_UNREC_RE = re.compile(r"미복구|미처리.*알람|알람.*미처리")
# 타입별 집계 직접 조회 패턴
_TYPE_COUNT_RE = re.compile(r"타입별\s*(집계|건수|현황|알람)|타입\s*집계")


def parse_history_query(text: str) -> dict[str, Any] | None:
    """'지난/최근 N시간 이력' 패턴을 파싱해 파라미터 dict를 반환한다. 미감지 시 None."""
    m = _HOURS_RE.search(text)
    if not m:
        return None
    if any(k in text for k in _COUNT_KEYWORDS):
        logger.debug("fast-path skip (count intent): %s", text[:80])
        return None
    if any(k in text for k in _INTERPRET_KEYWORDS):
        logger.debug("fast-path skip (interpret intent): %s", text[:80])
        return None
    hours = int(m.group(1))
    levels: list[int] = []
    if _LEVEL_URGENT.search(text):
        levels.append(1)
    if _LEVEL_HIGH.search(text):
        levels.append(2)
    if not levels:
        levels = [1, 2]
    limit_m = _LIMIT_RE.search(text)
    limit = int(limit_m.group(1)) if limit_m else _DEFAULT_LIMIT
    return {
        "hours": hours,
        "event_levels": sorted(levels),
        "limit": min(max(1, limit), _MAX_LIMIT),
    }


def fetch_history_markdown(hours: int, event_levels: list[int], limit: int) -> str:
    """DB에서 이력을 직접 조회해 마크다운 문자열을 반환한다."""
    from nms_alarm_query.nms_db.display import build_summary_ko
    from nms_alarm_query.nms_db.scope import mch_scope_params
    from nms_alarm_query.nms_db.session import run_query
    from nms_alarm_query.nms_db.sql_templates import (
        pick_count_recent_critical_sql,
        pick_recent_critical_sql,
    )
    from nms_alarm_query.register import clamp_hours, compute_window_start_utc

    h = clamp_hours(hours)
    ws = compute_window_start_utc(h)
    base_params: dict[str, Any] = {
        "_event_levels": event_levels,
        "window_start": ws,
        **mch_scope_params(),
    }

    count_rows = run_query(pick_count_recent_critical_sql(), base_params)
    if count_rows:
        r = count_rows[0]
        total = int(r.get("total_count") or r.get("TOTAL_COUNT") or next(iter(r.values())))
    else:
        total = 0

    rows = run_query(pick_recent_critical_sql(), {**base_params, "page_offset": 0, "page_limit": limit})

    pagination = {
        "hours": h,
        "total_count": total,
        "offset": 0,
        "limit": limit,
        "has_more": total > limit,
    }
    return build_summary_ko(rows, truncated=False, kind="event_hist", page=pagination)


def fetch_unrecovered_markdown(event_levels: list[int] | None = None) -> str:
    """미복구 알람을 DB에서 직접 조회해 마크다운으로 반환한다."""
    from nms_alarm_query.nms_db.display import build_summary_ko
    from nms_alarm_query.nms_db.scope import mch_scope_params
    from nms_alarm_query.nms_db.session import run_query
    from nms_alarm_query.nms_db.sql_templates import pick_unrecovered_sql

    levels = event_levels if event_levels else [1, 2]
    params: dict[str, Any] = {
        "_event_levels": levels,
        "max_rows": 50,
        **mch_scope_params(),
    }
    rows = run_query(pick_unrecovered_sql(), params)
    return build_summary_ko(rows, truncated=len(rows) >= 50, kind="event_state")


def fetch_type_count_markdown() -> str:
    """미복구 알람 타입별 집계를 DB에서 직접 조회해 마크다운으로 반환한다."""
    from nms_alarm_query.nms_db.display import build_summary_ko
    from nms_alarm_query.nms_db.session import run_query
    from nms_alarm_query.nms_db.sql_templates import pick_count_by_type_sql

    params: dict[str, Any] = {"_event_levels": [1, 2], "max_rows": 30}
    rows = run_query(pick_count_by_type_sql(), params)
    return build_summary_ko(rows, truncated=False, kind="count_by_type")


def try_fast_path(text: str) -> str | None:
    """패턴 감지 시 마크다운 응답 문자열 반환. 미감지·오류 시 None (LLM fall-through)."""
    # 1. 이력 조회 (지난/최근 N시간)
    params = parse_history_query(text)
    if params is not None:
        logger.info(
            "fast-path hit(hist): hours=%s levels=%s limit=%s query=%s",
            params["hours"], params["event_levels"], params["limit"], text[:60],
        )
        try:
            return fetch_history_markdown(**params)
        except Exception:
            logger.exception("fast-path hist DB error — falling through")
            return None

    # 2. 미복구 현황 (해석 의도 없는 경우만)
    if _UNREC_RE.search(text) and not any(k in text for k in _INTERPRET_KEYWORDS):
        levels: list[int] = []
        if _LEVEL_URGENT.search(text):
            levels.append(1)
        if _LEVEL_HIGH.search(text):
            levels.append(2)
        if not levels:
            levels = [1, 2]
        logger.info("fast-path hit(unrec): levels=%s query=%s", levels, text[:60])
        try:
            return fetch_unrecovered_markdown(event_levels=levels)
        except Exception:
            logger.exception("fast-path unrec DB error — falling through")
            return None

    # 3. 타입별 집계 (해석 의도 없는 경우만)
    if _TYPE_COUNT_RE.search(text) and not any(k in text for k in _INTERPRET_KEYWORDS):
        logger.info("fast-path hit(type_count): query=%s", text[:60])
        try:
            return fetch_type_count_markdown()
        except Exception:
            logger.exception("fast-path type_count DB error — falling through")
            return None

    logger.debug("fast-path miss: %s", text[:80])
    return None
