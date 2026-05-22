"""모델 비교 — 같은 시나리오에 대한 EXAONE vs GPT-4o-mini 응답 품질 비교.

GPT-4o-mini가 현재 시스템 프롬프트로 응답을 생성하고,
EXAONE(기존 eval 결과)과 나란히 GPT-4o judge 채점을 비교한다.

사용법:
  python scripts/eval/compare.py
  python scripts/eval/compare.py --eval results/eval_20260520_141612.json
  python scripts/eval/compare.py --model-b gpt-4o  # 비교 모델 변경
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts/eval"))
RESULTS_DIR = Path(__file__).parent / "results"
DATASET_PATH = RESULTS_DIR / "dataset.jsonl"

from judge import _load_api_key, _call_judge, _append_dataset

# 현재 시스템 프롬프트 — interpret.py _SYSTEM_PROMPT와 동기화 유지
_SYSTEM_PROMPT = (
    "당신은 NMS 알람 분석 전문가입니다. 번들 데이터만 근거로 한국어로 답변하세요. "
    "알람이 있으면 장비명·IP·이벤트코드를 반드시 인용하세요.\n"
    "필수 규칙:\n"
    "1. 이력·[Active]에 L1이 있으면 반드시 '긴급' 사용.\n"
    "2. [Active]에 알람이 있으면 절대 '정상' 사용 금지.\n"
    "3. 이력 0건이어도 [Active] 알람은 '미복구' 명시.\n"
    "4. [근본원인] 주석이 있으면 장비명과 '근본 원인' 단어를 반드시 답변에 포함하세요.\n"
    "5. [패턴] 예외시간이 있으면 반드시 '예외시간' 단어를 사용하세요.\n"
    "6. 번들에 [패턴]이 있으면 그 키워드를 반드시 그대로 답변에 포함: "
    "'[패턴] 동일 장비'→'동일 장비', '[패턴] 산발'→'산발', "
    "'[패턴] 악화'→'악화', '[패턴] 개선'→'개선', '[패턴] 예외시간'→'예외시간'.\n"
    "7. [Active] none이면 현재 이상 없는 상태. 이력이 있으면 이력을 요약하고 '현재 복구/해소' 명시. "
    "이력도 없으면 '현재 이상 없음'만 답변. 번들에 없는 장비명·수치는 절대 생성 금지.\n"
    "8. [Remediation] 섹션이 있으면 해당 이벤트 코드의 조치 방법을 반드시 언급하세요. "
    "없으면 '담당자 확인 요망'으로 조치 방향을 명시하세요."
)


async def generate_response(
    client: httpx.AsyncClient, api_key: str, model: str, query: str, bundle: str
) -> tuple[str, int]:
    t0 = time.perf_counter()
    r = await client.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": f"{query}\n\n{bundle}"},
            ],
            "temperature": 0.3,
            "max_tokens": 300,
        },
        timeout=30.0,
    )
    r.raise_for_status()
    text = r.json()["choices"][0]["message"]["content"]
    ms = int((time.perf_counter() - t0) * 1000)
    return text, ms


async def compare_scenario(
    client: httpx.AsyncClient,
    api_key: str,
    judge_model: str,
    gen_model: str,
    exaone_result: dict,
) -> dict:
    sid = exaone_result["scenario_id"]
    bundle = exaone_result.get("bundle", "")
    query = exaone_result.get("query", "")
    scenario_type = exaone_result.get("type", "")
    exaone_resp = exaone_result.get("response", "")

    print(f"  [{sid}] 생성+채점 중...", end=" ", flush=True)

    # A: GPT-4o-mini 응답 생성
    try:
        gpt_resp, gpt_ms = await generate_response(client, api_key, gen_model, query, bundle)
    except Exception as e:
        print(f"생성 실패: {e}")
        return {}

    # B: 두 응답 동시 채점
    judge_a, judge_b = await asyncio.gather(
        _call_judge(client, api_key, judge_model, bundle, exaone_resp, scenario_type),
        _call_judge(client, api_key, judge_model, bundle, gpt_resp, scenario_type),
    )

    # overall 재계산
    dims = ["clarity", "urgency_accuracy", "actionability", "completeness", "korean_quality"]
    for j in (judge_a, judge_b):
        vals = [j.get(d, 3) for d in dims]
        j["overall"] = round(sum(vals) / len(vals), 1)

    diff = round(judge_b["overall"] - judge_a["overall"], 1)
    winner = f"GPT-4o-mini +{diff}" if diff > 0 else (f"EXAONE +{-diff}" if diff < 0 else "동일")
    print(f"EXAONE={judge_a['overall']} vs {gen_model}={judge_b['overall']} → {winner}")

    row = {
        "scenario_id": sid,
        "type": scenario_type,
        "bundle": bundle,
        "query": query,
        "exaone": {
            "response": exaone_resp,
            "elapsed_ms": exaone_result.get("elapsed_ms", 0),
            "gpt4o_score": judge_a,
        },
        gen_model.replace("/", "_").replace("-", "_"): {
            "response": gpt_resp,
            "elapsed_ms": gpt_ms,
            "gpt4o_score": judge_b,
        },
    }

    # dataset.jsonl 누적 (두 모델 각각)
    for model_key, data in [(f"exaone_vs_{gen_model}", judge_a), (gen_model, judge_b)]:
        entry = {
            "scenario_id": sid,
            "type": scenario_type,
            "bundle": bundle,
            "response": exaone_resp if "exaone" in model_key else gpt_resp,
            "model": "exaone" if "exaone" in model_key else gen_model,
            "keyword_pass": exaone_result.get("score", {}).get("pass"),
            "gpt4o": data,
        }
        with open(DATASET_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    return row


async def main(args: argparse.Namespace) -> None:
    api_key = _load_api_key()

    # EXAONE 결과 로드
    if args.eval:
        eval_path = Path(args.eval)
    else:
        files = sorted(RESULTS_DIR.glob("eval_*.json"))
        files = [f for f in files if "_judged" not in f.name]
        # 21개 시나리오가 있는 가장 최근 파일 선택
        eval_path = next(
            (f for f in reversed(files)
             if len([x for x in json.loads(f.read_text()) if x.get("response")]) >= 20),
            files[-1],
        )

    with open(eval_path, encoding="utf-8") as f:
        exaone_results = json.load(f)
    exaone_results = [r for r in exaone_results if r.get("response") and not r.get("error")]

    print(f"비교 대상: {eval_path.name} ({len(exaone_results)}개 시나리오)")
    print(f"생성 모델: {args.model_b} | Judge: {args.judge_model}\n")

    RESULTS_DIR.mkdir(exist_ok=True)
    rows = []
    async with httpx.AsyncClient() as client:
        for result in exaone_results:
            row = await compare_scenario(
                client, api_key, args.judge_model, args.model_b, result
            )
            if row:
                rows.append(row)

    # 요약
    if rows:
        exaone_avg = sum(r["exaone"]["gpt4o_score"]["overall"] for r in rows) / len(rows)
        gpt_key = args.model_b.replace("/", "_").replace("-", "_")
        gpt_avg = sum(r[gpt_key]["gpt4o_score"]["overall"] for r in rows) / len(rows)

        print(f"\n{'='*60}")
        print(f"[비교 요약] {len(rows)}개 시나리오")
        print(f"  EXAONE 2.4B:   overall 평균 {exaone_avg:.1f}")
        print(f"  {args.model_b}: overall 평균 {gpt_avg:.1f}")
        diff = round(gpt_avg - exaone_avg, 1)
        print(f"  차이: {'+' if diff>0 else ''}{diff}")

        dims = ["clarity", "urgency_accuracy", "actionability", "completeness", "korean_quality"]
        print(f"\n  {'항목':<22} EXAONE  {args.model_b}")
        for d in dims:
            a = sum(r["exaone"]["gpt4o_score"].get(d, 0) for r in rows) / len(rows)
            b = sum(r[gpt_key]["gpt4o_score"].get(d, 0) for r in rows) / len(rows)
            delta = f"+{b-a:.1f}" if b > a else (f"{b-a:.1f}" if b < a else " =")
            print(f"  {d:<22} {a:.1f}    {b:.1f}  ({delta})")

        # EXAONE가 더 나은 시나리오
        exaone_wins = [r["scenario_id"] for r in rows
                       if r["exaone"]["gpt4o_score"]["overall"] > r[gpt_key]["gpt4o_score"]["overall"]]
        gpt_wins = [r["scenario_id"] for r in rows
                    if r[gpt_key]["gpt4o_score"]["overall"] > r["exaone"]["gpt4o_score"]["overall"]]
        if exaone_wins:
            print(f"\n  EXAONE 우세: {exaone_wins}")
        if gpt_wins:
            print(f"  {args.model_b} 우세: {gpt_wins}")

        # 결과 저장
        from datetime import datetime
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = RESULTS_DIR / f"compare_{ts}.json"
        with open(out, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=2, default=str)
        print(f"\n비교 결과 저장: {out.name}")

        total = sum(1 for _ in open(DATASET_PATH) if _.strip()) if DATASET_PATH.exists() else 0
        print(f"dataset.jsonl 누적: {total}건")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="EXAONE vs GPT-4o-mini 응답 품질 비교")
    parser.add_argument("--eval", help="EXAONE eval 결과 JSON (생략 시 최근 전체 파일)")
    parser.add_argument("--model-b", default="gpt-4o-mini",
                        help="비교할 모델 (기본 gpt-4o-mini)")
    parser.add_argument("--judge-model", default="gpt-4o-mini",
                        help="Judge 모델 (기본 gpt-4o-mini)")
    args = parser.parse_args()
    asyncio.run(main(args))
