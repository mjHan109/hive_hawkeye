"""HawkEye judgment logger — writes VerdictResult-shaped JSONL for the AI Ops timeline.

Each entry matches the VerdictResult TypeScript interface in AgentTimelinePage.tsx:
  {id, timestamp, agent, verdict, summary, affectedDevices, tokens, inferenceMs,
   hash, model, pass, issues, dataSnapshot, activity}

Called by:
  - interpret_cache.py  (summarizer agent, 5-min cycle, uses EXAONE)
  - agent_watchdog.py   (watchdog agent, 60s cycle, rule-based — no LLM)
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone, timedelta

from web_nat_chat.config import error_log_root

logger = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))

# Per-agent counters reset at module load (server restart).
# Monotonically increasing → no ID collisions within a day.
_cycle_counters: dict[str, int] = {}


def _make_id(agent: str) -> str:
    today = datetime.now(KST).strftime("%Y%m%d")
    _cycle_counters[agent] = _cycle_counters.get(agent, 0) + 1
    n = _cycle_counters[agent]
    return f"INC-{today}-{n:04d}-{agent[:3].upper()}"


def classify_verdict_from_text(text: str) -> str:
    """Heuristic verdict from LLM response text.

    Returns 'CRIT', 'WARN', or 'OK'.
    Relies on the EXAONE system-prompt rules that force '긴급' for L1 alarms.
    """
    if "긴급" in text:
        return "CRIT"
    if any(k in text for k in ("경보", "장애", "이상", "주의", "오류", "다운")):
        return "WARN"
    return "OK"


def extract_devices_from_bundle(bundle: str) -> list[str]:
    """Extract device names/IPs from [Active N] lines in the compact bundle text."""
    devices: list[str] = []
    # [Active N] ... | L{lvl} {device_name} ...
    active_match = re.search(r"\[Active \d+\](.*?)(?:\n|$)", bundle)
    if not active_match or active_match.group(1).strip() == "none":
        return []
    # Each alarm: "L{n} {device} ..."
    for seg in active_match.group(1).split("|"):
        seg = seg.strip()
        m = re.match(r"L\d+\s+(\S+)", seg)
        if m:
            devices.append(m.group(1))
    return list(dict.fromkeys(devices))  # deduplicate, preserve order


def log_judgment(
    *,
    agent: str,
    verdict: str,          # 'OK' | 'WARN' | 'CRIT'
    summary: str,
    affected_devices: list[str],
    tokens: int,
    inference_ms: int,
    model: str,
    pass_num: int,         # 1 or 2
    issues: list[dict],    # [{s, t, d}]
    data_snapshot: str,
    activity: list[dict],  # [{step, timestamp, detail, durationMs?, tokensUsed?, tokPerSec?}]
) -> None:
    """Write one VerdictResult entry to today's judgments.jsonl."""
    now = datetime.now(KST)
    entry = {
        "id": _make_id(agent),
        "timestamp": now.isoformat(),
        "agent": agent,
        "verdict": verdict,
        "summary": summary,
        "affectedDevices": affected_devices,
        "tokens": tokens,
        "inferenceMs": inference_ms,
        "hash": hashlib.sha1(data_snapshot.encode()).hexdigest()[:16],
        "model": model,
        "pass": pass_num,
        "issues": issues,
        "dataSnapshot": data_snapshot,
        "activity": activity,
    }
    try:
        day_dir = error_log_root() / now.strftime("%Y-%m-%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        jf = day_dir / "judgments.jsonl"
        with jf.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        logger.debug("judgment logged: id=%s agent=%s verdict=%s", entry["id"], agent, verdict)
    except Exception:
        logger.exception("judgment_logger: write failed for agent=%s", agent)
