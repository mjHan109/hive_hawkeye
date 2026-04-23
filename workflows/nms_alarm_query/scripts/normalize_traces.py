"""
nat-traces.jsonl → data/normalized/YYYY-MM-DD.jsonl

각 워크플로우 실행(workflow_run_id)을 한 줄 JSON 레코드로 정규화.
출력 필드:
  run_id, date, timestamp_iso, nat_task, user_query,
  tool_calls: [{tool, input, rows, row_count}],
  final_answer, token_usage: {prompt, completion, total}
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

TRACES_FILE = Path(__file__).parent.parent / "nat-traces.jsonl"
OUTPUT_DIR = Path(__file__).parent.parent / "data" / "normalized"

# tool name → nat_task 카테고리 (project 필드 없을 때 툴 이름으로 추론)
_TASK_MAP = {
    "get_recent_critical_alarms": "query",
    "get_recent_critical_alarms_per_mch": "query",
    "get_recent_critical_alarms_keyset": "query",
    "list_unrecovered_critical_alarms": "query",
    "get_nms_log_pseudo_trace": "log",
    "get_sys_events_recent": "log",
    "aggregate_critical_alarms": "anomaly",
    "count_critical_alarms_by_equipment_type": "anomaly",
    "get_corr_if_perf": "anomaly",
}


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _date(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _infer_task(tool_names: list) -> str:
    tasks = {_TASK_MAP.get(t, "other") for t in tool_names}
    tasks.discard("other")
    if len(tasks) == 1:
        return tasks.pop()
    if tasks:
        return "+".join(sorted(tasks))
    return "all"


def _parse_tool_output(raw) -> tuple:
    if not isinstance(raw, str):
        return [], 0
    try:
        parsed = json.loads(raw)
        rows = parsed.get("rows", [])
        count = parsed.get("row_count", len(rows))
        return rows, count
    except json.JSONDecodeError:
        return [], 0


def load_entries(path: Path) -> list:
    entries = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return sorted(entries, key=lambda e: e["payload"]["event_timestamp"])


def group_runs(entries: list) -> list:
    """WORKFLOW_START로 열고 WORKFLOW_END로 닫는 순차 그룹핑."""
    runs = []
    current = None

    for entry in entries:
        etype = entry["payload"]["event_type"]

        if etype == "WORKFLOW_START":
            meta = entry["payload"].get("metadata") or {}
            provided = meta.get("provided_metadata") or {}
            messages = (entry["payload"]["data"] or {}).get("input", {}).get("messages", [])
            user_query = next(
                (m["content"] for m in messages if m.get("role") == "user"), ""
            )
            current = {
                "run_id": provided.get("workflow_run_id", ""),
                "start_ts": entry["payload"]["event_timestamp"],
                "user_query": user_query,
                "tool_calls": [],
                "final_answer": "",
                "token_usage": {},
            }

        elif etype == "FUNCTION_END" and current is not None:
            name = entry["payload"]["name"]
            data = entry["payload"]["data"] or {}

            if name == "<workflow>":
                out = data.get("output") or {}
                choices = out.get("choices", []) if isinstance(out, dict) else []
                if choices:
                    current["final_answer"] = choices[0].get("message", {}).get("content", "")
                usage = out.get("usage", {}) if isinstance(out, dict) else {}
                if usage:
                    current["token_usage"] = {
                        "prompt": usage.get("prompt_tokens", 0),
                        "completion": usage.get("completion_tokens", 0),
                        "total": usage.get("total_tokens", 0),
                    }
            elif name not in ("root", "react_agent"):
                rows, row_count = _parse_tool_output(data.get("output", ""))
                current["tool_calls"].append({
                    "tool": name,
                    "input": data.get("input", {}),
                    "rows": rows,
                    "row_count": row_count,
                })

        elif etype == "WORKFLOW_END" and current is not None:
            if not current["token_usage"]:
                out = (entry["payload"]["data"] or {}).get("output") or {}
                usage = out.get("usage", {}) if isinstance(out, dict) else {}
                if usage:
                    current["token_usage"] = {
                        "prompt": usage.get("prompt_tokens", 0),
                        "completion": usage.get("completion_tokens", 0),
                        "total": usage.get("total_tokens", 0),
                    }

            tool_names = [tc["tool"] for tc in current["tool_calls"]]
            runs.append({
                "run_id": current["run_id"],
                "date": _date(current["start_ts"]),
                "timestamp_iso": _iso(current["start_ts"]),
                "nat_task": _infer_task(tool_names),
                "user_query": current["user_query"],
                "tool_calls": current["tool_calls"],
                "final_answer": current["final_answer"],
                "token_usage": current["token_usage"],
            })
            current = None

    return runs


def write_by_date(runs: list, output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    counts = {}
    handles = {}
    try:
        for record in runs:
            date = record["date"]
            if date not in handles:
                handles[date] = open(output_dir / f"{date}.jsonl", "a", encoding="utf-8")
                counts[date] = 0
            handles[date].write(json.dumps(record, ensure_ascii=False) + "\n")
            counts[date] += 1
    finally:
        for fh in handles.values():
            fh.close()
    return counts


def main(traces_file=TRACES_FILE, output_dir=OUTPUT_DIR):
    if not traces_file.exists():
        print(f"Trace file not found: {traces_file}", file=sys.stderr)
        sys.exit(1)

    entries = load_entries(traces_file)
    runs = group_runs(entries)
    counts = write_by_date(runs, output_dir)

    total = sum(counts.values())
    print(f"Normalized {total} runs → {output_dir}")
    for date, n in sorted(counts.items()):
        print(f"  {date}: {n} runs")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="normalize nat-traces.jsonl into per-run records")
    p.add_argument("--traces", type=Path, default=TRACES_FILE)
    p.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = p.parse_args()
    main(args.traces, args.output_dir)
