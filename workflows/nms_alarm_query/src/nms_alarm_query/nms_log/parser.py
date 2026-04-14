"""
NC_WriteLog pseudo-trace scanner (read-only, no DB access).

Public API
----------
scan_log_trace(event_id, window_start, window_end, *, log_root, file_globs, max_lines, timeout_s)
    -> dict   (matches docs/nms-pseudo-trace-json-schema.md)

Reads plain .log files or streams from .tar.gz archives found under log_root
(glob patterns from *file_globs*, ``NMS_LOG_FILE_GLOBS``, or default ``*NC_NOTI*.log``),
filters lines by EventID and time window, and returns a structured pseudo-trace.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import re
import tarfile
import time
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "1.0"

# ---------------------------------------------------------------------------
# Compiled patterns
# ---------------------------------------------------------------------------

# Header: [YYYY-MM-DD HH:MM:SS.mmm] [L][COMPONENT     ][LINENO] body
# Handles both 15-char (NC_WriteLog) and 30-char (NC_WriteLogC) component fields.
_HEADER_RE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\] "
    r"\[([IWE])\]\[([^\]]+)\]\[(\d{5})\]\s*(.*)"
)

# EventID in body: EventID[12345]
_EVENT_ID_RE = re.compile(r"EventID\[(\d+)\]")

# Date + hour from filename: YYYY-MM-DD prefix and [HH] suffix
_FNAME_DT_RE = re.compile(r"(\d{4}-\d{2}-\d{2})[^\[]*\[(\d{2})\]")

# ---------------------------------------------------------------------------
# Environment defaults
# ---------------------------------------------------------------------------


def _env_log_root() -> str | None:
    return os.environ.get("NMS_LOG_ROOT") or None


def _env_max_lines() -> int:
    try:
        return max(1000, int(os.environ.get("NMS_LOG_MAX_LINES", "200000")))
    except ValueError:
        return 200000


def _env_timeout_s() -> float:
    try:
        return max(1.0, float(os.environ.get("NMS_LOG_READ_TIMEOUT_S", "10.0")))
    except ValueError:
        return 10.0


def _default_file_globs() -> list[str]:
    return ["*NC_NOTI*.log"]


def _parse_env_file_globs() -> list[str]:
    raw = (os.environ.get("NMS_LOG_FILE_GLOBS") or "").strip()
    if not raw:
        return []
    return [p.strip() for p in raw.split(",") if p.strip()]


def resolve_file_globs(explicit: list[str] | None) -> list[str]:
    """Prefer non-empty *explicit* (config); else ``NMS_LOG_FILE_GLOBS``; else NOTI-only default."""
    if explicit:
        out = [g.strip() for g in explicit if g and str(g).strip()]
        if out:
            return out
    env_globs = _parse_env_file_globs()
    if env_globs:
        return env_globs
    return _default_file_globs()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _fmt_ts(dt: datetime) -> str:
    """Format datetime as 'YYYY-MM-DD HH:MM:SS.mmm' (millisecond precision)."""
    return dt.strftime("%Y-%m-%d %H:%M:%S.") + f"{dt.microsecond // 1000:03d}"


def _parse_dt(ts: str) -> datetime | None:
    """Parse 'YYYY-MM-DD HH:MM:SS.mmm' or ISO variants to naive datetime."""
    for fmt in (
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            return datetime.strptime(ts.strip(), fmt)
        except ValueError:
            continue
    return None


def _file_hour_dt(name: str) -> datetime | None:
    """Extract the date+hour datetime from a log filename like 2026-04-01-NC_NOTI[14].log."""
    m = _FNAME_DT_RE.search(name)
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H")
    except ValueError:
        return None


def _overlaps_window(file_hour: datetime, window_start: datetime, window_end: datetime) -> bool:
    """True if the one-hour file slot [file_hour, file_hour+1h) overlaps the window."""
    file_end = file_hour + timedelta(hours=1)
    return file_hour <= window_end and file_end >= window_start


def _parse_line(raw: str) -> dict[str, Any] | None:
    """Parse a single NC_WriteLog line. Returns None if the header does not match."""
    m = _HEADER_RE.match(raw.rstrip("\n"))
    if not m:
        return None
    ts_str, level, component, line_no, body = m.groups()
    eid_m = _EVENT_ID_RE.search(body)
    return {
        "ts": ts_str,
        "level": level,
        "component": component.strip(),
        "line_no": line_no,
        "body": body,
        "event_id": eid_m.group(1) if eid_m else None,
    }


# ---------------------------------------------------------------------------
# File discovery
# ---------------------------------------------------------------------------


def _plain_candidates(
    root: Path,
    window_start: datetime,
    window_end: datetime,
    file_globs: list[str],
) -> list[Path]:
    """Return plain .log files matching any *file_globs*, date/hour overlaps window, sorted by path."""
    result: list[Path] = []
    seen: set[str] = set()
    try:
        for pattern in file_globs:
            for p in root.rglob(pattern):
                key = str(p.resolve())
                if key in seen:
                    continue
                seen.add(key)
                if not p.is_file():
                    continue
                fdt = _file_hour_dt(p.name)
                if fdt is None or _overlaps_window(fdt, window_start, window_end):
                    result.append(p)
        return sorted(result, key=lambda x: str(x))
    except OSError as e:
        logger.warning("Log root scan error: %s", e)
        return result


def _tarball_candidates(root: Path, window_start: datetime, window_end: datetime) -> list[Path]:
    """Return .tar.gz / .tgz archives that may contain log files for the window."""
    result: list[Path] = []
    try:
        for p in sorted(root.rglob("*.tar.gz")) + sorted(root.rglob("*.tgz")):
            fdt = _file_hour_dt(p.name)
            if fdt is None:
                # No recognisable date in the archive name — include as fallback.
                result.append(p)
            elif _overlaps_window(fdt, window_start, window_end):
                result.append(p)
    except OSError as e:
        logger.warning("Tarball scan error: %s", e)
    return result


# ---------------------------------------------------------------------------
# Line reading
# ---------------------------------------------------------------------------


def _read_plain(
    path: Path,
    event_id_str: str,
    window_start: datetime,
    window_end: datetime,
    max_lines: int,
    deadline: float,
) -> list[dict[str, Any]]:
    """Read and filter matching lines from a plain text log file."""
    matched: list[dict[str, Any]] = []
    count = 0
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                if time.monotonic() > deadline:
                    break
                count += 1
                if count > max_lines:
                    break
                parsed = _parse_line(raw)
                if parsed is None or parsed["event_id"] != event_id_str:
                    continue
                ldt = _parse_dt(parsed["ts"])
                if ldt is not None and (ldt < window_start or ldt > window_end):
                    continue
                matched.append(parsed)
    except OSError as e:
        logger.warning("Cannot read %s: %s", path, e)
    return matched


def _read_tarball(
    path: Path,
    event_id_str: str,
    window_start: datetime,
    window_end: datetime,
    max_lines: int,
    deadline: float,
    file_globs: list[str],
) -> list[dict[str, Any]]:
    """Stream-read matching lines from .tar.gz members."""
    matched: list[dict[str, Any]] = []
    try:
        with tarfile.open(path, "r:gz") as tf:
            for member in tf.getmembers():
                if not member.name.endswith(".log"):
                    continue
                base = Path(member.name).name
                if not any(fnmatch.fnmatch(base, g) for g in file_globs):
                    continue
                # Skip members whose filename places them outside the window.
                fdt = _file_hour_dt(Path(member.name).name)
                if fdt is not None and not _overlaps_window(fdt, window_start, window_end):
                    continue
                fobj = tf.extractfile(member)
                if fobj is None:
                    continue
                count = 0
                for raw_bytes in fobj:
                    if time.monotonic() > deadline:
                        break
                    count += 1
                    if count > max_lines:
                        break
                    raw = raw_bytes.decode("utf-8", errors="replace")
                    parsed = _parse_line(raw)
                    if parsed is None or parsed["event_id"] != event_id_str:
                        continue
                    ldt = _parse_dt(parsed["ts"])
                    if ldt is not None and (ldt < window_start or ldt > window_end):
                        continue
                    matched.append(parsed)
    except (tarfile.TarError, OSError) as e:
        logger.warning("Cannot read tarball %s: %s", path, e)
    return matched


# ---------------------------------------------------------------------------
# Step derivation
# ---------------------------------------------------------------------------


def _derive_steps(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert sorted LogLine dicts into Step dicts with delta_ms."""
    steps: list[dict[str, Any]] = []
    prev_dt: datetime | None = None
    for i, ln in enumerate(lines, start=1):
        cur_dt = _parse_dt(ln["ts"])
        delta_ms: int | None = None
        if prev_dt is not None and cur_dt is not None:
            delta_ms = round((cur_dt - prev_dt).total_seconds() * 1000.0)
        steps.append(
            {
                "order": i,
                "ts": ln["ts"],
                "component": ln["component"],
                "summary": (ln["body"] or "")[:120],
                "delta_ms": delta_ms,
            }
        )
        if cur_dt is not None:
            prev_dt = cur_dt
    return steps


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def scan_log_trace(
    event_id: str,
    window_start: datetime,
    window_end: datetime,
    *,
    log_root: str | None = None,
    file_globs: list[str] | None = None,
    max_lines: int | None = None,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """Scan NC_WriteLog files for *event_id* within [window_start, window_end].

    Parameters
    ----------
    event_id:
        The numeric EventID string to search for (e.g. ``"18"``).
    window_start / window_end:
        Naive datetime objects defining the search window (local server time).
    log_root:
        Root directory containing log files/archives. Defaults to the
        ``NMS_LOG_ROOT`` environment variable.
    file_globs:
        Glob patterns for plain ``.log`` files (pathlib ``rglob``), e.g.
        ``*NC_NOTI*.log``. Empty or ``None`` uses ``NMS_LOG_FILE_GLOBS`` env
        (comma-separated) or the default ``*NC_NOTI*.log``.
    max_lines:
        Per-file line read limit (safety cap). Defaults to ``NMS_LOG_MAX_LINES``
        or 200 000.
    timeout_s:
        Wall-clock timeout for the entire scan. Defaults to
        ``NMS_LOG_READ_TIMEOUT_S`` or 10.0 s.

    Returns
    -------
    dict
        Matches the pseudo-trace JSON schema (nms-pseudo-trace-json-schema.md).
        ``ok`` is ``True`` on a completed scan (even if no matching lines were
        found); ``False`` only on fatal setup/IO errors.
    """
    root_str = log_root or _env_log_root()
    lim = max_lines if max_lines is not None else _env_max_lines()
    tmo = timeout_s if timeout_s is not None else _env_timeout_s()
    deadline = time.monotonic() + tmo

    tw: dict[str, str] = {
        "start": _fmt_ts(window_start),
        "end": _fmt_ts(window_end),
    }

    base: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "event_id": event_id,
        "time_window": tw,
        "lines": [],
        "steps": [],
        "total_span_ms": None,
        "source_files": [],
        "ok": False,
        "error_code": None,
        "error_message": None,
        "caveats": [],
    }

    if not root_str:
        base["error_code"] = "LOG_ROOT_NOT_CONFIGURED"
        base["error_message"] = "NMS_LOG_ROOT 환경변수가 설정되지 않았습니다."
        return base

    root = Path(root_str)
    if not root.exists():
        base["error_code"] = "LOG_ROOT_NOT_FOUND"
        base["error_message"] = f"로그 루트 디렉터리를 찾을 수 없습니다: {root_str}"
        return base

    globs = resolve_file_globs(file_globs)
    plain = _plain_candidates(root, window_start, window_end, globs)
    tarballs = _tarball_candidates(root, window_start, window_end) if not plain else []

    if not plain and not tarballs:
        base["error_code"] = "LOG_NOT_FOUND"
        base["error_message"] = "요청 시간창에 해당하는 로그 파일을 찾을 수 없습니다."
        return base

    all_lines: list[dict[str, Any]] = []
    source_files: list[str] = []
    timeout_hit = False

    for p in plain:
        if time.monotonic() > deadline:
            timeout_hit = True
            break
        found = _read_plain(p, event_id, window_start, window_end, lim, deadline)
        all_lines.extend(found)
        source_files.append(p.name)

    for p in tarballs:
        if time.monotonic() > deadline:
            timeout_hit = True
            break
        found = _read_tarball(p, event_id, window_start, window_end, lim, deadline, globs)
        all_lines.extend(found)
        source_files.append(p.name)

    caveats: list[str] = []
    if timeout_hit:
        caveats.append("읽기 시간 초과로 일부 파일만 처리했습니다.")

    # Sort by (timestamp, line_no) for deterministic order
    all_lines.sort(key=lambda ln: (ln["ts"], ln["line_no"]))

    steps = _derive_steps(all_lines)

    total_span_ms: int | None = None
    if len(steps) >= 2:
        t0 = _parse_dt(steps[0]["ts"])
        t1 = _parse_dt(steps[-1]["ts"])
        if t0 is not None and t1 is not None:
            total_span_ms = round((t1 - t0).total_seconds() * 1000.0)

    if not all_lines:
        caveats.append(f"EventID[{event_id}] 에 해당하는 로그 라인을 찾지 못했습니다.")
        caveats.append("EventID가 로그 롤오버 후 재사용됐거나 시간창이 맞지 않을 수 있습니다.")
    else:
        caveats.append("EventID는 장기 운영 중 재사용될 수 있습니다. 날짜·시각과 함께 해석하세요.")

    base["lines"] = all_lines
    base["steps"] = steps
    base["total_span_ms"] = total_span_ms
    base["source_files"] = source_files
    base["ok"] = True
    base["caveats"] = caveats
    return base
