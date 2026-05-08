"""Summary cache: EXAONE 해석 결과를 백그라운드에서 주기적으로 갱신한다.

- 서버 시작 직후 1회 즉시 갱신 (워밍업)
- 이후 TTL(기본 300초)마다 반복 갱신
- 캐시 미준비·만료 시 None 반환 → 호출자가 live interpret로 fall-through
"""

from __future__ import annotations

import asyncio
import logging
import time

from web_nat_chat.judgment_logger import (
    classify_verdict_from_text,
    extract_devices_from_bundle,
    log_judgment,
)

logger = logging.getLogger(__name__)

# 캐시 내용: {"result": str, "ts": float}
_cache: dict[str, object] = {}

# 캐시 사전 연산용 쿼리 — 24시간 한국어 요약
_PRECOMPUTE_QUERY = "지난 24시간 NMS 알람 현황을 요약해줘."


def get_cached_summary() -> tuple[str, int] | None:
    """캐시된 요약과 경과 시간(초)을 반환. 캐시 없음·미준비면 None."""
    result = _cache.get("result")
    ts = _cache.get("ts")
    if not isinstance(result, str) or not isinstance(ts, float):
        return None
    age = int(time.time() - ts)
    return result, age


async def _refresh_once() -> bool:
    """DB 번들 조회 + LLM 해석 1회 → 캐시 갱신. 성공 True, 실패 False."""
    from web_nat_chat.interpret import _fetch_bundle_compact, _llm_interpret

    loop = asyncio.get_event_loop()
    t0 = time.perf_counter()
    try:
        bundle, total_rows = await loop.run_in_executor(None, _fetch_bundle_compact)
    except Exception:
        logger.exception("cache: DB bundle 조회 실패")
        return False

    try:
        result = await _llm_interpret(_PRECOMPUTE_QUERY, bundle)
        _cache["result"] = result
        _cache["ts"] = time.time()
        elapsed = round((time.perf_counter() - t0) * 1000)
        logger.info("cache: 갱신 완료 (total_rows=%s, elapsed_ms=%s)", total_rows, elapsed)
        _log_summarizer_judgment(bundle, result, elapsed)
        return True
    except Exception:
        logger.exception("cache: LLM 해석 실패")
        return False


def _log_summarizer_judgment(bundle: str, result: str, elapsed_ms: int) -> None:
    """EXAONE 5분 요약 결과를 판단 로그에 기록한다."""
    from web_nat_chat.config import analyze_llm_model_name

    verdict = classify_verdict_from_text(result)
    devices = extract_devices_from_bundle(bundle)

    # 이슈 목록: CRIT/WARN일 때만 간략히 요약
    issues = []
    if verdict == "CRIT":
        issues = [{"s": "CRIT", "t": "L1 경보", "d": ", ".join(devices[:3]) or "알 수 없음"}]
    elif verdict == "WARN":
        issues = [{"s": "WARN", "t": "경보 감지", "d": ", ".join(devices[:3]) or "알 수 없음"}]

    summary_first_line = result.split("\n")[0][:120] if result else "(응답 없음)"

    log_judgment(
        agent="summarizer",
        verdict=verdict,
        summary=summary_first_line,
        affected_devices=devices,
        tokens=0,   # usage not surfaced by _llm_interpret; 0 = unknown
        inference_ms=elapsed_ms,
        model=analyze_llm_model_name(),
        pass_num=2,
        issues=issues,
        data_snapshot=bundle,
        activity=[
            {
                "step": "collect",
                "detail": f"DB 번들 조회 ({len(bundle)} chars)",
                "durationMs": 0,
            },
            {
                "step": "pass2",
                "detail": "EXAONE 24h NMS 요약",
                "durationMs": elapsed_ms,
            },
            {
                "step": "store",
                "detail": "캐시 + 판단 기록 저장",
                "durationMs": 0,
            },
        ],
    )


async def run_cache_scheduler(ttl_seconds: int, startup_delay_s: int = 60) -> None:
    """백그라운드 루프: startup_delay_s 후 1회 갱신, 이후 ttl_seconds마다 반복.

    startup_delay_s: 서버 시작 직후 LLM이 바쁠 수 있으므로 첫 갱신 지연.
    """
    logger.info("cache: 스케줄러 시작 (ttl=%ds, startup_delay=%ds)", ttl_seconds, startup_delay_s)
    await asyncio.sleep(startup_delay_s)
    await _refresh_once()
    while True:
        await asyncio.sleep(ttl_seconds)
        await _refresh_once()
