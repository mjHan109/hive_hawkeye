"""Historical fault analysis agent — daily 30-day chronic fault ranking + MTTR.

Runs as a background asyncio task. Fires once at startup (after delay), then every 24 hours.
No LLM — pure SQL aggregation over EVENT_HIST.
Output: informational daily digest written to judgments.jsonl (verdict always OK).
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone, timedelta

from web_nat_chat.judgment_logger import log_judgment

logger = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))

_STARTUP_DELAY_S = 120
_POLL_INTERVAL_S = 86400  # 24 hours
_WINDOW_DAYS = 30

_SQL_CHRONIC = """
    SELECT MCH_IP, DEST_NM, COUNT(*) AS cnt
    FROM NMS_DB.EVENT_HIST
    WHERE HIST_GB = '1'
      AND OCCUR_DT >= NOW() - INTERVAL 30 DAY
    GROUP BY MCH_IP, DEST_NM
    ORDER BY cnt DESC
    LIMIT 15
"""

_SQL_MTTR = """
    SELECT
        h1.MCH_IP,
        h1.DEST_NM,
        ROUND(AVG(TIMESTAMPDIFF(MINUTE, h1.OCCUR_DT, h2.OCCUR_DT)), 1) AS avg_mttr_min,
        COUNT(*) AS pair_count
    FROM NMS_DB.EVENT_HIST h1
    JOIN NMS_DB.EVENT_HIST h2
      ON h1.EVENT_ID = h2.EVENT_ID
      AND h1.HIST_GB = '1'
      AND h2.RECOV_GB = '1'
      AND h2.OCCUR_DT > h1.OCCUR_DT
    WHERE h1.OCCUR_DT >= NOW() - INTERVAL 30 DAY
    GROUP BY h1.MCH_IP, h1.DEST_NM
    HAVING pair_count >= 3
    ORDER BY avg_mttr_min DESC
    LIMIT 10
"""


def _query_chronic_faults() -> list[dict]:
    try:
        from nms_alarm_query.nms_db.session import run_query
        return run_query(_SQL_CHRONIC, {})
    except Exception:
        logger.exception("hist_analyst: chronic fault query failed")
        return []


def _query_mttr() -> list[dict]:
    try:
        from nms_alarm_query.nms_db.session import run_query
        return run_query(_SQL_MTTR, {})
    except Exception:
        logger.exception("hist_analyst: MTTR query failed")
        return []


def _dev_label(r: dict) -> str:
    return str(r.get("DEST_NM") or r.get("MCH_IP") or "?")


def _build_summary(chronic: list[dict], mttr: list[dict]) -> str:
    if not chronic:
        return f"[이력 분석] {_WINDOW_DAYS}일 기준 — 집계 데이터 없음"
    top3 = ", ".join(f"{_dev_label(r)} ({r['cnt']}건)" for r in chronic[:3])
    mttr_part = ""
    if mttr:
        r0 = mttr[0]
        mttr_part = f" | 복구시간 최장: {_dev_label(r0)} {r0['avg_mttr_min']}분"
    return f"[이력 분석] {_WINDOW_DAYS}일 기준 | 만성장애 상위: {top3}{mttr_part}"


def _build_snapshot(chronic: list[dict], mttr: list[dict]) -> str:
    lines = [f"[Chronic {_WINDOW_DAYS}d top-{len(chronic)}]"]
    for r in chronic[:10]:
        lines.append(f"  {_dev_label(r):35s} {int(r['cnt']):5d}건")
    if mttr:
        lines.append(f"[MTTR top-{len(mttr)}]")
        for r in mttr[:5]:
            lines.append(f"  {_dev_label(r):35s} avg {r['avg_mttr_min']:6.1f}분 (n={r['pair_count']})")
    return "\n".join(lines)


async def _run_once(loop: asyncio.AbstractEventLoop) -> None:
    t0 = time.perf_counter()
    chronic = await loop.run_in_executor(None, _query_chronic_faults)
    mttr = await loop.run_in_executor(None, _query_mttr)
    elapsed_ms = round((time.perf_counter() - t0) * 1000)

    summary = _build_summary(chronic, mttr)
    snapshot = _build_snapshot(chronic, mttr)
    affected = [_dev_label(r) for r in chronic[:5]]
    issues = [
        {"s": "WARN", "t": f"만성 장애 {r['cnt']}건", "d": _dev_label(r)}
        for r in chronic[:3]
    ]
    now_str = datetime.now(KST).isoformat()

    log_judgment(
        agent="hist_analyst",
        verdict="OK",
        summary=summary,
        affected_devices=affected,
        tokens=0,
        inference_ms=elapsed_ms,
        model="rule-based",
        pass_num=1,
        issues=issues,
        data_snapshot=snapshot,
        activity=[
            {
                "step": "query_chronic",
                "timestamp": now_str,
                "detail": f"만성 장애 상위 {len(chronic)}개 장비 집계 ({_WINDOW_DAYS}일)",
                "durationMs": elapsed_ms,
            },
            {
                "step": "query_mttr",
                "timestamp": now_str,
                "detail": f"평균 복구 시간 {len(mttr)}개 장비 집계",
                "durationMs": 0,
            },
            {
                "step": "compile",
                "timestamp": now_str,
                "detail": summary,
                "durationMs": 0,
            },
        ],
    )
    logger.info("hist_analyst: %s (elapsed=%dms)", summary, elapsed_ms)


async def run_hist_analyst() -> None:
    """Background loop: run historical fault analysis once per day."""
    logger.info(
        "hist_analyst: 시작 (startup_delay=%ds, interval=%ds)",
        _STARTUP_DELAY_S,
        _POLL_INTERVAL_S,
    )
    await asyncio.sleep(_STARTUP_DELAY_S)
    loop = asyncio.get_event_loop()
    while True:
        try:
            await _run_once(loop)
        except Exception:
            logger.exception("hist_analyst: analysis error")
        await asyncio.sleep(_POLL_INTERVAL_S)
