"""Compute per-model quality stats from dataset.jsonl and write model_confidence.json.

Usage:
  python scripts/eval/confidence_score.py                # compute and print
  python scripts/eval/confidence_score.py --output path  # override output path
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

REPO = Path(__file__).resolve().parents[2]
RESULTS_DIR = Path(__file__).parent / "results"
DATASET_PATH = RESULTS_DIR / "dataset.jsonl"
DEFAULT_OUTPUT = RESULTS_DIR / "model_confidence.json"


def load_dataset(path: Path) -> list[dict]:
    entries = []
    with path.open(encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as exc:
                print(f"Warning: skipping line {lineno}: {exc}", file=sys.stderr)
    return entries


def compute_stats(entries: list[dict]) -> dict:
    """Return per-model stats dict and overall default_confidence."""
    # Group by model field; missing model → key "unknown"
    groups: dict[str, list[dict]] = {}
    for entry in entries:
        model = entry.get("model") or "unknown"
        groups.setdefault(model, []).append(entry)

    models_out: dict[str, dict] = {}

    for model, group in sorted(groups.items()):
        total = len(group)

        # overall_avg: only entries that have a numeric gpt4o.overall
        valid_overall = [
            e["gpt4o"]["overall"]
            for e in group
            if isinstance(e.get("gpt4o"), dict)
            and isinstance(e["gpt4o"].get("overall"), (int, float))
        ]
        overall_avg = round(mean(valid_overall), 3) if valid_overall else 0.0

        # hallucination_rate: gpt4o.hallucination == True counts as hallucinated
        hallucinated = sum(
            1
            for e in group
            if isinstance(e.get("gpt4o"), dict) and e["gpt4o"].get("hallucination") is True
        )
        hallucination_rate = round(hallucinated / total, 4) if total else 0.0

        # pass_rate: only entries that have a keyword_pass key (boolean)
        entries_with_kw = [e for e in group if "keyword_pass" in e]
        if entries_with_kw:
            passed = sum(1 for e in entries_with_kw if e.get("keyword_pass") is True)
            pass_rate = round(passed / len(entries_with_kw), 4)
        else:
            pass_rate = None

        # confidence: floor at 0, cap at 100
        confidence = round(overall_avg / 5.0 * 100 * (1.0 - hallucination_rate))
        confidence = max(0, min(100, confidence))

        models_out[model] = {
            "count": total,
            "overall_avg": overall_avg,
            "hallucination_rate": hallucination_rate,
            "pass_rate": pass_rate,
            "confidence": confidence,
        }

    # default_confidence = mean of all model confidence values
    if models_out:
        default_confidence = round(mean(m["confidence"] for m in models_out.values()))
    else:
        default_confidence = 81  # fallback when no data

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "models": models_out,
        "default_confidence": default_confidence,
    }


def print_table(result: dict) -> None:
    header = f"{'model':<30} {'count':>6} {'overall_avg':>12} {'hallucination%':>15} {'pass%':>7} {'confidence%':>12}"
    print(header)
    print("-" * len(header))
    for model, stats in result["models"].items():
        pass_pct = (
            f"{stats['pass_rate'] * 100:.1f}" if stats["pass_rate"] is not None else "  n/a"
        )
        print(
            f"{model:<30} {stats['count']:>6} {stats['overall_avg']:>12.3f}"
            f" {stats['hallucination_rate'] * 100:>14.2f}%"
            f" {pass_pct:>7}"
            f" {stats['confidence']:>11}%"
        )
    print()
    print(f"default_confidence: {result['default_confidence']}%")


def main() -> None:
    parser = argparse.ArgumentParser(description="Compute per-model AI confidence scores.")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DATASET_PATH,
        help="Path to dataset.jsonl (default: scripts/eval/results/dataset.jsonl)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Output JSON path (default: scripts/eval/results/model_confidence.json)",
    )
    args = parser.parse_args()

    if not args.dataset.exists():
        print(f"Error: dataset not found: {args.dataset}", file=sys.stderr)
        sys.exit(1)

    entries = load_dataset(args.dataset)
    if not entries:
        print("Error: no valid entries in dataset.", file=sys.stderr)
        sys.exit(1)

    result = compute_stats(entries)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print_table(result)
    print(f"\nWritten to: {args.output}")


if __name__ == "__main__":
    main()
