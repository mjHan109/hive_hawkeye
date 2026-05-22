"""NMS 알람 분석 평가 실행기.

사용법:
  # 전체 실행 (LLM 호출)
  python scripts/eval/run_eval.py

  # 번들/채점기준만 확인 (LLM 미호출)
  python scripts/eval/run_eval.py --dry-run

  # 특정 시나리오만
  python scripts/eval/run_eval.py --scenario E-01

  # 유형별 필터
  python scripts/eval/run_eval.py --type complex_fault

  # eval 완료 후 GPT-4o judge 자동 실행
  python scripts/eval/run_eval.py --judge

  # judge 모델 지정
  python scripts/eval/run_eval.py --judge --judge-model gpt-4o
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

# ── 경로 설정 ───────────────────────────────────────────────────────────────
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "workflows/web_nat_chat/src"))
sys.path.insert(0, str(REPO / "workflows/nms_alarm_query/src"))

from dotenv import load_dotenv
load_dotenv(REPO / "workflows/nms_alarm_query/.env")

from scenarios import SCENARIOS
from web_nat_chat.interpret import _llm_interpret

RESULTS_DIR = Path(__file__).parent / "results"
RESULTS_DIR.mkdir(exist_ok=True)


# ── 채점 ────────────────────────────────────────────────────────────────────

def score_response(scenario: dict, response: str) -> dict:
    resp_lower = response.lower()

    must_hits = [kw for kw in scenario["must_contain"] if kw in response]
    must_total = len(scenario["must_contain"])

    violations = [kw for kw in scenario["must_not_invent"] if kw in response]

    ref_hits = [val for val in scenario["must_reference"] if val in response]
    ref_total = len(scenario["must_reference"])

    should_hits = [kw for kw in scenario.get("should_contain", []) if kw in response]

    passed = (
        len(must_hits) == must_total
        and len(violations) == 0
        and (ref_total == 0 or len(ref_hits) > 0)
    )

    return {
        "must_contain_hits": len(must_hits),
        "must_contain_total": must_total,
        "must_contain_missing": [kw for kw in scenario["must_contain"] if kw not in response],
        "hallucination_violations": violations,
        "must_reference_hits": len(ref_hits),
        "must_reference_total": ref_total,
        "should_contain_hits": should_hits,
        "pass": passed,
    }


# ── 실행 ────────────────────────────────────────────────────────────────────

async def run_scenario(scenario: dict, dry_run: bool) -> dict:
    sid = scenario["id"]
    print(f"\n{'='*60}")
    print(f"[{sid}] {scenario['description']}")
    print(f"  질의: {scenario['query']}")
    print(f"  번들:\n    " + scenario["bundle"].replace("\n", "\n    "))

    if dry_run:
        print("  [dry-run] LLM 호출 생략")
        return {"scenario_id": sid, "dry_run": True}

    print("  LLM 호출 중...")
    t0 = time.perf_counter()
    try:
        response = await _llm_interpret(scenario["query"], scenario["bundle"])
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
    except Exception as e:
        print(f"  [ERROR] LLM 호출 실패: {e}")
        return {
            "scenario_id": sid,
            "error": str(e),
            "score": {"pass": False},
        }

    score = score_response(scenario, response)
    result = {
        "scenario_id": sid,
        "type": scenario["type"],
        "description": scenario["description"],
        "query": scenario["query"],
        "bundle": scenario["bundle"],
        "response": response,
        "elapsed_ms": elapsed_ms,
        "score": score,
    }

    status = "✅ PASS" if score["pass"] else "❌ FAIL"
    print(f"  {status} | {elapsed_ms}ms")
    print(f"  must_contain: {score['must_contain_hits']}/{score['must_contain_total']}", end="")
    if score["must_contain_missing"]:
        print(f" (누락: {score['must_contain_missing']})", end="")
    print()
    if score["hallucination_violations"]:
        print(f"  ⚠️  환각 감지: {score['hallucination_violations']}")
    if score["should_contain_hits"]:
        print(f"  가점 키워드: {score['should_contain_hits']}")
    print(f"  응답:\n    " + response[:300].replace("\n", "\n    ") + ("..." if len(response) > 300 else ""))

    return result


async def main(args: argparse.Namespace) -> None:
    scenarios = SCENARIOS

    if args.scenario:
        scenarios = [s for s in scenarios if s["id"] == args.scenario]
        if not scenarios:
            print(f"시나리오 '{args.scenario}' 없음. 가능한 ID: {[s['id'] for s in SCENARIOS]}")
            return

    if args.type:
        scenarios = [s for s in scenarios if s["type"] == args.type]

    print(f"평가 시작: {len(scenarios)}개 시나리오 | dry-run={args.dry_run}")

    results = []
    for scenario in scenarios:
        result = await run_scenario(scenario, dry_run=args.dry_run)
        results.append(result)

    if args.dry_run:
        return

    # 요약
    passed = sum(1 for r in results if r.get("score", {}).get("pass"))
    total = len(results)
    avg_ms = sum(r.get("elapsed_ms", 0) for r in results) / max(total, 1)

    print(f"\n{'='*60}")
    print(f"[요약] 통과: {passed}/{total} ({passed/total*100:.0f}%) | 평균 응답: {avg_ms:.0f}ms")
    for r in results:
        sc = r.get("score", {})
        status = "✅" if sc.get("pass") else "❌"
        print(f"  {status} {r['scenario_id']} | {r.get('elapsed_ms',0)}ms")

    # 결과 저장
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = RESULTS_DIR / f"eval_{ts}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n결과 저장: {out_path}")

    # GPT-4o judge 자동 실행
    if args.judge:
        print(f"\nGPT-4o judge 실행 중 (model={args.judge_model})...")
        import subprocess
        subprocess.run(
            [sys.executable, str(Path(__file__).parent / "judge.py"),
             str(out_path), "--model", args.judge_model],
            check=False,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="LLM 호출 없이 번들/기준만 출력")
    parser.add_argument("--scenario", help="특정 시나리오 ID만 실행 (예: E-01)")
    parser.add_argument("--type", help="유형 필터 (예: complex_fault)")
    parser.add_argument("--judge", action="store_true", help="eval 완료 후 GPT-4o judge 자동 실행")
    parser.add_argument("--judge-model", default="gpt-4o-mini", help="judge 모델 (기본 gpt-4o-mini)")
    args = parser.parse_args()
    asyncio.run(main(args))
