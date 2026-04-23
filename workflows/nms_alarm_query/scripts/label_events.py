"""
data/normalized/*.jsonl → data/labeled/YYYY-MM-DD.jsonl

정규화된 run 레코드의 각 이벤트 행에 라벨을 부여.
출력 필드 (run당 한 줄):
  run_id, date, timestamp_iso, nat_task, user_query,
  events: [{event_id, occur_dt, mch_id, event_level, event_msg,
             severity, event_type, root_cause, impact_scope}],
  final_answer, token_usage, verified
"""

import json
import re
import sys
from pathlib import Path

NORMALIZED_DIR = Path(__file__).parent.parent / "data" / "normalized"
OUTPUT_DIR = Path(__file__).parent.parent / "data" / "labeled"

# -------------------------------------------------------------------
# 라벨링 규칙
# -------------------------------------------------------------------

# severity: EVENT_LEVEL + RECOV_GB 기반
def _severity(event_level, recov_gb) -> str:
    level = int(event_level) if event_level is not None else 99
    recovered = str(recov_gb) not in ("0", "", None) and recov_gb is not None
    if level == 1 and not recovered:
        return "critical"
    if level in (1, 2):
        return "warning"
    return "info"


# severity for list_unrecovered rows (RECOV_GB 필드 없음 → 항상 미복구)
def _severity_unrecovered(event_level) -> str:
    level = int(event_level) if event_level is not None else 99
    return "critical" if level == 1 else "warning"


# event_type: nat_task 카테고리 기반 (도메인 맵핑)
_TASK_TO_EVENT_TYPE = {
    "query": "network",
    "log": "system",
    "anomaly": "network",  # 집계·이상 탐지 → 네트워크 이벤트 기반
    "all": "network",
    "other": "unknown",
}

_EVENT_TYPE_OVERRIDES = {
    # EVENT_MSG 패턴 → event_type 덮어쓰기
    r"CPU|메모리|memory|disk|디스크|이용률": "system",
    r"보안|공격|attack|flood|DDoS|ddos|침입|intrusion": "security",
    r"앱|application|서비스|service|API|api": "application",
}


def _event_type(nat_task: str, event_msg: str) -> str:
    msg = event_msg or ""
    for pattern, etype in _EVENT_TYPE_OVERRIDES.items():
        if re.search(pattern, msg, re.IGNORECASE):
            return etype
    return _TASK_TO_EVENT_TYPE.get(nat_task, "network")


# root_cause: EVENT_MSG 패턴 기반
_ROOT_CAUSE_PATTERNS = [
    (r"이용률|utilization|CPU|메모리|memory|disk|디스크|용량|임계", "resource_shortage"),
    (r"링크.다운|link.down|LINK.DOWN|포트.다운|port.down|interface.down|인터페이스.다운", "link_down"),
    (r"설정|config|configuration|오설정|misconfiguration", "config_error"),
    (r"공격|attack|flood|DDoS|ddos|침입|intrusion|exploit", "external_attack"),
]


def _root_cause(event_msg: str) -> str:
    msg = event_msg or ""
    for pattern, cause in _ROOT_CAUSE_PATTERNS:
        if re.search(pattern, msg, re.IGNORECASE):
            return cause
    return "unknown"


# impact_scope: run 내 고유 MCH_ID 수 기반
def _impact_scope(mch_ids: set) -> str:
    n = len(mch_ids)
    if n == 1:
        return "single_device"
    if n <= 5:
        return "service"
    return "multi_service"


# -------------------------------------------------------------------
# 행 추출 헬퍼
# -------------------------------------------------------------------

def _extract_events(run: dict) -> list:
    events = []
    all_mch_ids = set()

    for tc in run.get("tool_calls", []):
        tool = tc["tool"]
        for row in tc.get("rows", []):
            if not isinstance(row, dict):
                continue

            # 집계 결과 행 (event 행 아님) — 스킵
            if "cnt_this_window" in row or "equipment_type_cd" in row:
                continue

            mch_id = row.get("MCH_ID")
            if mch_id:
                all_mch_ids.add(mch_id)

            event_level = row.get("EVENT_LEVEL")
            recov_gb = row.get("RECOV_GB")
            event_msg = row.get("EVENT_MSG", "")
            occur_dt = row.get("OCCUR_DT") or row.get("FIRST_OCCUR_DT", "")

            if tool == "list_unrecovered_critical_alarms":
                sev = _severity_unrecovered(event_level)
            else:
                sev = _severity(event_level, recov_gb)

            events.append({
                "event_id": row.get("EVENT_ID"),
                "occur_dt": occur_dt,
                "mch_id": mch_id,
                "event_level": event_level,
                "event_msg": event_msg,
                "source_tool": tool,
                "severity": sev,
                "event_type": _event_type(run.get("nat_task", ""), event_msg),
                "root_cause": _root_cause(event_msg),
                # impact_scope는 run 전체 MCH_ID 확인 후 채움
                "impact_scope": None,
            })

    scope = _impact_scope(all_mch_ids)
    for ev in events:
        ev["impact_scope"] = scope

    return events


# -------------------------------------------------------------------
# 메인 파이프라인
# -------------------------------------------------------------------

def label_file(input_path: Path, output_dir: Path) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / input_path.name
    count = 0

    with open(input_path, encoding="utf-8") as fin, \
         open(out_path, "a", encoding="utf-8") as fout:
        for line in fin:
            line = line.strip()
            if not line:
                continue
            try:
                run = json.loads(line)
            except json.JSONDecodeError:
                continue

            events = _extract_events(run)
            record = {
                "run_id": run.get("run_id"),
                "date": run.get("date"),
                "timestamp_iso": run.get("timestamp_iso"),
                "nat_task": run.get("nat_task"),
                "user_query": run.get("user_query"),
                "events": events,
                "final_answer": run.get("final_answer"),
                "token_usage": run.get("token_usage"),
                "verified": False,  # 사람 검증 전 기본값
            }
            fout.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1

    return count


def main(normalized_dir=NORMALIZED_DIR, output_dir=OUTPUT_DIR):
    if not normalized_dir.exists():
        print(f"Normalized dir not found: {normalized_dir}", file=sys.stderr)
        print("Run normalize_traces.py first.", file=sys.stderr)
        sys.exit(1)

    files = sorted(normalized_dir.glob("*.jsonl"))
    if not files:
        print("No normalized files found.", file=sys.stderr)
        sys.exit(1)

    total = 0
    for f in files:
        n = label_file(f, output_dir)
        print(f"  {f.name}: {n} runs labeled")
        total += n

    print(f"Labeled {total} runs → {output_dir}")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="label normalized run records")
    p.add_argument("--normalized-dir", type=Path, default=NORMALIZED_DIR)
    p.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = p.parse_args()
    main(args.normalized_dir, args.output_dir)
