"""HawkEye Ops Watchdog agent — 60s NMS DB poll, rule-based verdict, no LLM.

Runs as a background asyncio task alongside the interpret_cache scheduler.
Logs only on genuine state change: new alarm appeared or existing alarm resolved.
State key = frozenset of active EVENT_IDs (falls back to (MCH_IP, EVENT_CD) if no ID).
Server restarts do NOT produce duplicate entries — same alarms → same key → suppressed.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone, timedelta

from web_nat_chat.judgment_logger import log_judgment
from web_nat_chat.threat_intel import enrich_alarm

logger = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))

_POLL_INTERVAL_S = 60
_STARTUP_DELAY_S = 90

# Stable key set of currently active alarms — suppresses re-logging the same alarms
_last_event_keys: frozenset[tuple] = frozenset()


def _event_key(r: dict) -> tuple:
    """Stable identity for one EVENT_STATE row. Prefers EVENT_ID; falls back to (MCH_IP, EVENT_CD)."""
    eid = r.get("EVENT_ID")
    if eid is not None:
        return (int(eid),)
    return (str(r.get("MCH_IP") or r.get("MCH_NM") or "?"), str(r.get("EVENT_CD") or ""))


def _query_active_alarms() -> list[dict]:
    """Synchronous NMS DB query — runs in executor thread."""
    try:
        from nms_alarm_query.nms_db.session import run_query
        from nms_alarm_query.nms_db.sql_templates import pick_event_context_sql
        from nms_alarm_query.nms_db.scope import mch_scope_params

        scope = mch_scope_params()
        return run_query(
            pick_event_context_sql(),
            {"_event_levels": [1, 2], "max_rows": 30, **scope},
        )
    except Exception:
        logger.exception("watchdog: DB query failed")
        return []


def _classify(rows: list[dict]) -> tuple[str, list[str], list[dict]]:
    """Rule-based verdict. Returns (verdict, devices, issues)."""
    l1 = [r for r in rows if r.get("EVENT_LEVEL") == 1]
    l2 = [r for r in rows if r.get("EVENT_LEVEL") == 2]

    def _device(r: dict) -> str:
        return str(r.get("MCH_NM") or r.get("MCH_IP") or r.get("MCH_ID", "?"))

    if l1:
        devices = list(dict.fromkeys(_device(r) for r in l1))
        issues = [{"s": "CRIT", "t": "L1 경보", "d": _device(r)} for r in l1[:5]]
        return "CRIT", devices, issues
    if l2:
        devices = list(dict.fromkeys(_device(r) for r in l2))
        issues = [{"s": "WARN", "t": "L2 경보", "d": _device(r)} for r in l2[:5]]
        return "WARN", devices, issues
    return "OK", [], []


def _build_snapshot(rows: list[dict]) -> str:
    if not rows:
        return "[Active] none"
    lines = []
    for r in rows[:10]:
        lvl = r.get("EVENT_LEVEL", "?")
        dev = r.get("MCH_NM") or r.get("MCH_IP") or str(r.get("MCH_ID", "?"))
        cd = r.get("EVENT_CD", "")
        ts = str(r.get("LAST_OCCUR_DT") or "")[:16]
        lines.append(f"L{lvl} {dev} {cd} {ts}")
    return f"[Active {len(rows)}]\n" + "\n".join(lines)


async def _poll_once(loop: asyncio.AbstractEventLoop) -> None:
    global _last_event_keys

    t0 = time.perf_counter()
    rows = await loop.run_in_executor(None, _query_active_alarms)
    poll_ms = round((time.perf_counter() - t0) * 1000)

    current_keys = frozenset(_event_key(r) for r in rows)

    # Suppress if the exact same set of active alarms — no new occurrence, no recovery
    if current_keys == _last_event_keys:
        logger.debug("watchdog: suppressed (active alarm set unchanged, %d alarms)", len(rows))
        return

    new_keys = current_keys - _last_event_keys
    resolved_keys = _last_event_keys - current_keys
    _last_event_keys = current_keys

    verdict, devices, issues = _classify(rows)
    now_str = datetime.now(KST).isoformat()

    if verdict == "CRIT":
        summary = f"긴급: L1 경보 {len([r for r in rows if r.get('EVENT_LEVEL')==1])}건 활성 — {', '.join(devices[:3])}"
    elif verdict == "WARN":
        summary = f"주의: L2 경보 {len(rows)}건 활성 — {', '.join(devices[:3])}"
    else:
        summary = "정상: 활성 경보 없음"

    change_detail = f"신규 {len(new_keys)}건 추가, {len(resolved_keys)}건 복구 (active {len(current_keys)}건)"
    threat_ctx = enrich_alarm(verdict, rows, issues)

    activity: list[dict] = [
        {
            "step": "collect",
            "timestamp": now_str,
            "detail": f"NMS DB 조회: active alarms {len(rows)}건",
            "durationMs": poll_ms,
        },
        {
            "step": "pass1",
            "timestamp": now_str,
            "detail": f"규칙 판정: {verdict} — {change_detail}",
            "durationMs": 0,
        },
    ]
    if threat_ctx:
        pattern = threat_ctx.get("pattern") or "background"
        kev_cnt = threat_ctx.get("relevant_kev_count", 0)
        activity.append({
            "step": "threat_enrich",
            "timestamp": now_str,
            "detail": f"위협 컨텍스트: pattern={pattern}, KEV {kev_cnt}건",
            "durationMs": 0,
        })

    log_judgment(
        agent="watchdog",
        verdict=verdict,
        summary=summary,
        affected_devices=devices,
        tokens=0,
        inference_ms=poll_ms,
        model="rule-based",
        pass_num=1,
        issues=issues,
        data_snapshot=_build_snapshot(rows),
        activity=activity,
        threat_context=threat_ctx,
    )
    logger.info("watchdog: verdict=%s %s", verdict, change_detail)


async def run_watchdog(poll_interval_s: int = _POLL_INTERVAL_S) -> None:
    """Background loop: poll NMS DB every poll_interval_s seconds."""
    logger.info(
        "watchdog: 시작 (startup_delay=%ds, interval=%ds)",
        _STARTUP_DELAY_S,
        poll_interval_s,
    )
    await asyncio.sleep(_STARTUP_DELAY_S)
    loop = asyncio.get_event_loop()
    while True:
        try:
            await _poll_once(loop)
        except Exception:
            logger.exception("watchdog: poll error")
        await asyncio.sleep(poll_interval_s)
