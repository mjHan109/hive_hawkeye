"""GPT-4o eval judge — eval 결과 JSON을 읽어 LLM 품질 점수를 추가한다.

사용법:
  # 가장 최근 eval 결과 채점
  python scripts/eval/judge.py

  # 특정 결과 파일 채점
  python scripts/eval/judge.py results/eval_20260522_104500.json

  # 모델 지정 (기본 gpt-4o-mini)
  python scripts/eval/judge.py --model gpt-4o

  # 상세 피드백 출력
  python scripts/eval/judge.py --verbose
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx

# ── 경로·환경 ────────────────────────────────────────────────────────────────
REPO = Path(__file__).resolve().parents[2]
RESULTS_DIR = Path(__file__).parent / "results"
DATASET_PATH = RESULTS_DIR / "dataset.jsonl"

# API 키 탐색: 환경변수 → hive/.env
def _load_api_key() -> str:
    key = os.environ.get("OPENAI_API_KEY", "")
    if key:
        return key
    env_path = REPO / "hive" / ".env"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            if line.startswith("OPENAI_API_KEY="):
                key = line.split("=", 1)[1].strip()
                if key:
                    return key
    raise RuntimeError(
        "OPENAI_API_KEY를 찾을 수 없습니다. "
        "환경변수 또는 hive/.env에 설정하세요."
    )


# ── Judge 프롬프트 ───────────────────────────────────────────────────────────
_SYSTEM = """\
당신은 한국 NMS(네트워크 관리 시스템) 운영 전문가이자 AI 응답 품질 평가자입니다.
네트워크 운영자 관점에서 알람 메시지의 실무적 유용성을 냉정하게 평가합니다."""

_USER_TMPL = """\
다음 NMS 알람 상황과 AI 생성 응답을 평가해주세요.

## 알람 컨텍스트 (번들)
{bundle}

## 시나리오 유형
{scenario_type}

## AI 응답
{response}

---
아래 기준으로 평가하고 반드시 JSON만 반환하세요 (마크다운 없이):

- clarity (1-5): 운영자가 즉시 이해할 수 있는 명확한 설명인가
- urgency_accuracy (1-5): 실제 심각도에 맞게 긴급도를 표현했는가 (과소·과대 모두 감점)
- actionability (1-5): 담당자가 어떤 조치를 해야 할지 알 수 있는가
- completeness (1-5): 번들의 핵심 정보(장비명·이벤트·시간·등급)가 빠짐없이 반영됐는가
- korean_quality (1-5): 한국어가 자연스럽고 전문 운영 어체에 맞는가
- hallucination (true/false): 번들에 없는 사실을 만들어냈는가
- issues (배열): 발견된 문제점 (없으면 [])
- suggestion (문자열): 개선 방향 한 줄 (한국어)
- overall (숫자): clarity·urgency_accuracy·actionability·completeness·korean_quality 평균, 소수점 1자리

예시: {{"clarity":4,"urgency_accuracy":5,"actionability":3,"completeness":4,"korean_quality":5,"hallucination":false,"issues":[],"suggestion":"조치 방향 명시 필요","overall":4.2}}"""


# ── GPT-4o 호출 ──────────────────────────────────────────────────────────────
async def _call_judge(
    client: httpx.AsyncClient,
    api_key: str,
    model: str,
    bundle: str,
    response: str,
    scenario_type: str,
) -> dict:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {
                "role": "user",
                "content": _USER_TMPL.format(
                    bundle=bundle,
                    response=response,
                    scenario_type=scenario_type,
                ),
            },
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
        "max_tokens": 400,
    }
    r = await client.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json=payload,
        timeout=30.0,
    )
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    return json.loads(content)


# ── 단일 시나리오 채점 ───────────────────────────────────────────────────────
async def judge_scenario(
    client: httpx.AsyncClient,
    api_key: str,
    model: str,
    result: dict,
    verbose: bool,
) -> dict:
    sid = result["scenario_id"]
    bundle = result.get("bundle", "")
    response = result.get("response", "")
    scenario_type = result.get("type", "unknown")

    if not response or result.get("dry_run") or result.get("error"):
        print(f"  [{sid}] 응답 없음 — 건너뜀")
        return result

    print(f"  [{sid}] 채점 중...", end=" ", flush=True)
    t0 = time.perf_counter()
    try:
        gpt4o = await _call_judge(client, api_key, model, bundle, response, scenario_type)
        elapsed = int((time.perf_counter() - t0) * 1000)

        # overall 재계산 보정 (모델이 잘못 계산하는 경우 대비)
        dims = ["clarity", "urgency_accuracy", "actionability", "completeness", "korean_quality"]
        scores = [gpt4o.get(d, 3) for d in dims]
        gpt4o["overall"] = round(sum(scores) / len(scores), 1)
        gpt4o["judge_model"] = model
        gpt4o["judge_ms"] = elapsed

        result = {**result, "gpt4o": gpt4o}

        flag = "🔴" if gpt4o.get("hallucination") else ("🟡" if gpt4o["overall"] < 3.5 else "🟢")
        print(f"{flag} overall={gpt4o['overall']} | {elapsed}ms")
        if verbose:
            for d in dims:
                print(f"      {d}: {gpt4o.get(d)}")
            if gpt4o.get("issues"):
                print(f"      issues: {gpt4o['issues']}")
            print(f"      suggestion: {gpt4o.get('suggestion', '')}")

    except Exception as e:
        print(f"❌ 오류: {e}")
        result = {**result, "gpt4o": {"error": str(e)}}

    return result


# ── dataset.jsonl에 누적 저장 ────────────────────────────────────────────────
def _append_dataset(result: dict) -> None:
    gpt4o = result.get("gpt4o", {})
    if "error" in gpt4o or not gpt4o:
        return
    entry = {
        "scenario_id": result.get("scenario_id"),
        "type": result.get("type"),
        "bundle": result.get("bundle", ""),
        "response": result.get("response", ""),
        "keyword_pass": result.get("score", {}).get("pass"),
        "gpt4o": gpt4o,
    }
    with open(DATASET_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


# ── 요약 출력 ────────────────────────────────────────────────────────────────
def _print_summary(results: list[dict]) -> None:
    judged = [r for r in results if "gpt4o" in r and "error" not in r.get("gpt4o", {})]
    if not judged:
        return

    dims = ["clarity", "urgency_accuracy", "actionability", "completeness", "korean_quality"]
    avg_overall = sum(r["gpt4o"]["overall"] for r in judged) / len(judged)
    halluc = sum(1 for r in judged if r["gpt4o"].get("hallucination"))
    low = [r["scenario_id"] for r in judged if r["gpt4o"]["overall"] < 3.5]

    print(f"\n{'='*60}")
    print(f"[GPT-4o Judge 요약] {len(judged)}개 채점")
    print(f"  overall 평균: {avg_overall:.1f} / 5.0")
    for d in dims:
        vals = [r["gpt4o"].get(d, 0) for r in judged]
        print(f"  {d}: {sum(vals)/len(vals):.1f}")
    print(f"  환각 감지: {halluc}건")
    if low:
        print(f"  개선 필요 (overall < 3.5): {low}")

    # 키워드 pass vs gpt4o overall 비교
    kw_pass = sum(1 for r in judged if r.get("score", {}).get("pass"))
    gpt_high = sum(1 for r in judged if r["gpt4o"]["overall"] >= 4.0)
    print(f"\n  키워드 PASS: {kw_pass}/{len(judged)}  |  GPT-4o 4.0+: {gpt_high}/{len(judged)}")
    print(f"  → dataset.jsonl 누적: {sum(1 for _ in open(DATASET_PATH) if _.strip()) if DATASET_PATH.exists() else 0}건")


# ── 메인 ─────────────────────────────────────────────────────────────────────
async def main(args: argparse.Namespace) -> None:
    api_key = _load_api_key()
    model = args.model

    # 결과 파일 결정
    if args.result_file:
        result_path = Path(args.result_file)
    else:
        files = sorted(RESULTS_DIR.glob("eval_*.json"))
        if not files:
            print("채점할 eval 결과가 없습니다. 먼저 run_eval.py를 실행하세요.")
            return
        result_path = files[-1]

    print(f"채점 대상: {result_path.name}")
    print(f"Judge 모델: {model}")

    with open(result_path, encoding="utf-8") as f:
        results: list[dict] = json.load(f)

    RESULTS_DIR.mkdir(exist_ok=True)

    async with httpx.AsyncClient() as client:
        judged_results = []
        for result in results:
            judged = await judge_scenario(client, api_key, model, result, args.verbose)
            judged_results.append(judged)
            _append_dataset(judged)

    # 결과 저장 (원본 파일에 gpt4o 필드 추가)
    out_path = result_path.with_name(result_path.stem + "_judged.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(judged_results, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n채점 결과 저장: {out_path.name}")

    _print_summary(judged_results)


async def main_all(args: argparse.Namespace) -> None:
    """--all 모드: 미채점 파일 전부 일괄 처리."""
    api_key = _load_api_key()
    model = args.model
    files = sorted(RESULTS_DIR.glob("eval_*.json"))
    files = [f for f in files if "_judged" not in f.name]
    # 이미 채점된 파일 건너뜀
    todo = [f for f in files if not f.with_name(f.stem + "_judged.json").exists()]
    skip = len(files) - len(todo)
    print(f"전체 {len(files)}개 파일 | 이미 채점됨 {skip}개 | 처리 대상 {len(todo)}개")

    sem = asyncio.Semaphore(5)  # OpenAI 동시 요청 제한

    async def _process_file(path: Path) -> None:
        async with sem:
            with open(path, encoding="utf-8") as f:
                results = json.load(f)
            scored = []
            async with httpx.AsyncClient() as client:
                for result in results:
                    judged = await judge_scenario(client, api_key, model, result, False)
                    scored.append(judged)
                    _append_dataset(judged)
            out = path.with_name(path.stem + "_judged.json")
            with open(out, "w", encoding="utf-8") as f:
                json.dump(scored, f, ensure_ascii=False, indent=2, default=str)
            valids = [r for r in scored if "gpt4o" in r and "error" not in r.get("gpt4o", {})]
            if valids:
                avg = sum(r["gpt4o"]["overall"] for r in valids) / len(valids)
                print(f"  ✅ {path.name} → overall 평균 {avg:.1f} ({len(valids)}건)")

    tasks = [_process_file(f) for f in todo]
    await asyncio.gather(*tasks)

    total = sum(1 for _ in open(DATASET_PATH) if _.strip()) if DATASET_PATH.exists() else 0
    print(f"\n완료. dataset.jsonl 누적: {total}건")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="GPT-4o eval judge")
    parser.add_argument(
        "result_file",
        nargs="?",
        help="채점할 eval 결과 JSON (생략 시 가장 최근 파일)",
    )
    parser.add_argument(
        "--model",
        default="gpt-4o-mini",
        help="Judge 모델 (기본 gpt-4o-mini, 정밀 채점은 gpt-4o)",
    )
    parser.add_argument("--verbose", action="store_true", help="항목별 점수 상세 출력")
    parser.add_argument("--all", dest="all_files", action="store_true",
                        help="미채점 eval 파일 전부 일괄 처리")
    args = parser.parse_args()
    if args.all_files:
        asyncio.run(main_all(args))
    else:
        asyncio.run(main(args))
