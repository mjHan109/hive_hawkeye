"""Summary cache: EXAONE 해석 결과를 백그라운드에서 주기적으로 갱신한다.

- 서버 시작 직후 1회 즉시 갱신 (워밍업)
- 이후 TTL(기본 300초)마다 반복 갱신
- 캐시 미준비·만료 시 None 반환 → 호출자가 live interpret로 fall-through
"""

from __future__ import annotations

import asyncio
import logging
import time

logger = logging.getLogger(__name__)

# 캐시 내용: {"result": str, "ts": float}
_cache: dict[str, object] = {}

# Fixed query sent to analysis LLM during precompute (24h English summary)
_PRECOMPUTE_QUERY = "Summarize the NMS alarm status for the last 24 hours in English."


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
        return True
    except Exception:
        logger.exception("cache: LLM 해석 실패")
        return False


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
