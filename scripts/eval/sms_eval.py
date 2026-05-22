"""SMS 알람 메시지 품질 평가 — EXAONE으로 SMS 생성 후 GPT-4o로 품질 채점.

사용법:
  # 기본 (최대 20개 번들)
  python scripts/eval/sms_eval.py

  # 개수 제한
  python scripts/eval/sms_eval.py --limit 10

  # judge 모델 변경
  python scripts/eval/sms_eval.py --model gpt-4o

  # EXAONE 서버 주소 변경 (기본 http://127.0.0.1:8081)
  python scripts/eval/sms_eval.py --exaone-url http://127.0.0.1:8081
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
RESULTS_DIR = Path(__file__).parent / "results"
DATASET_PATH = RESULTS_DIR / "dataset.jsonl"

sys.path.insert(0, str(REPO / "scripts/eval"))
from judge import _load_api_key  # noqa: E402


# ── SMS 시스템 프롬프트 (interpret.py와 동기화) ───────────────────────────────

_SMS_SYSTEM_PROMPT = (
    "당신은 NMS 알람 SMS 문자메시지 작성 전문가입니다. "
    "규칙: ①별표·샵·대시 등 마크다운 기호 사용 절대 금지. "
    "②한 문장 또는 두 문장 이내. "
    "③장비명, 이벤트명, 발생/변경/복구 상태 반드시 포함. "
    "예시: 'IDC_CORE_RTR_1(10.1.1.1) CPU이용률초과 발생. 긴급 조치 필요.'"
)


# ── SMS judge 프롬프트 ─────────────────────────────────────────────────────────

_SMS_JUDGE_SYSTEM = """\
당신은 NMS 알람 SMS 메시지 품질 평가 전문가입니다.
운영자가 즉시 이해하고 조치할 수 있는 SMS인지 평가합니다.
반드시 JSON만 반환하세요 (마크다운 없이)."""

_SMS_JUDGE_USER_TMPL = """\
다음 SMS 메시지의 품질을 평가해주세요.

## 평가 대상 SMS
{sms}

## 원본 번들 (알람 컨텍스트)
{bundle}

---
아래 기준으로 평가하고 반드시 JSON만 반환하세요:

- brevity (1-5): 1-2문장, 간결한가 (길거나 장황하면 감점)
- no_markdown (1-5): 별표·샵·대시 등 마크다운 기호가 없는가 (기호 있으면 1점)
- device_citation (1-5): 장비명 또는 IP가 정확히 포함됐는가
- urgency (1-5): 번들의 알람 심각도에 맞는 긴급도 표현인가 (과소·과대 모두 감점)
- overall (숫자): brevity·no_markdown·device_citation·urgency 평균, 소수점 1자리
- violation (true/false): 마크다운 사용 또는 심각도 오류 등 치명적 규칙 위반 여부
- issues (배열): 발견된 문제점 (없으면 [])

예시: {{"brevity":4,"no_markdown":5,"device_citation":5,"urgency":4,"overall":4.5,"violation":false,"issues":[]}}"""


# ── dataset.jsonl 로드 및 번들 중복 제거 ─────────────────────────────────────

def _load_unique_bundles(limit: int) -> list[dict]:
    """dataset.jsonl에서 중복 없는 고유 번들을 최대 limit개 반환."""
    if not DATASET_PATH.exists():
        print(f"❌ dataset.jsonl 없음: {DATASET_PATH}")
        sys.exit(1)

    seen_bundles: set[str] = set()
    unique: list[dict] = []

    with open(DATASET_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue

            bundle = (entry.get("bundle") or "").strip()
            if not bundle or bundle in seen_bundles:
                continue

            seen_bundles.add(bundle)
            unique.append({
                "bundle": bundle,
                "scenario_id": entry.get("scenario_id", "?"),
                "type": entry.get("type", "unknown"),
            })

            if len(unique) >= limit:
                break

    return unique


# ── EXAONE SMS 생성 (동기, 순차 실행) ────────────────────────────────────────

def _generate_sms_sync(bundle: str, exaone_url: str) -> tuple[str, int]:
    """EXAONE 로컬 서버에 번들을 전달해 SMS 문자를 생성한다. 동기 호출."""
    url = f"{exaone_url.rstrip('/')}/v1/chat/completions"
    payload = {
        "model": "exaone",
        "messages": [
            {"role": "system", "content": _SMS_SYSTEM_PROMPT},
            {"role": "user", "content": bundle},
        ],
        "temperature": 0,
        "max_tokens": 120,
    }

    with httpx.Client(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
        t0 = time.perf_counter()
        resp = client.post(url, json=payload)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        resp.raise_for_status()

    text = resp.json()["choices"][0]["message"]["content"].strip()
    # 마크다운 기호 방어적 제거 (모델이 규칙 무시 시)
    text = re.sub(r"[*#`]", "", text).strip()
    return text, elapsed_ms


# ── GPT-4o SMS 채점 (비동기) ──────────────────────────────────────────────────

async def _judge_sms(
    client: httpx.AsyncClient,
    api_key: str,
    model: str,
    sms: str,
    bundle: str,
) -> dict:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _SMS_JUDGE_SYSTEM},
            {
                "role": "user",
                "content": _SMS_JUDGE_USER_TMPL.format(
                    sms=sms,
                    bundle=bundle[:600],  # 번들 길이 제한
                ),
            },
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
        "max_tokens": 300,
    }

    r = await client.post(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=30.0,
    )
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    result = json.loads(content)

    # overall 재계산 (모델 계산 오류 방지)
    dims = ["brevity", "no_markdown", "device_citation", "urgency"]
    scores = [float(result.get(d, 3)) for d in dims]
    result["overall"] = round(sum(scores) / len(scores), 1)

    return result


# ── 결과 출력 ─────────────────────────────────────────────────────────────────

def _print_sms_result(
    idx: int,
    item: dict,
    sms: str,
    sms_ms: int,
    judge: dict,
) -> None:
    sid = item.get("scenario_id", "?")
    overall = judge.get("overall", 0)
    violation = judge.get("violation", False)

    if violation or overall < 3.0:
        flag = "🔴"
    elif overall < 4.0:
        flag = "🟡"
    else:
        flag = "🟢"

    print(f"\n[{idx:02d}] {sid} ({item.get('type', '?')})")
    print(f"  SMS: {sms}")
    print(f"  생성: {sms_ms}ms | {flag} overall={overall}")
    dims = ["brevity", "no_markdown", "device_citation", "urgency"]
    print("  " + " | ".join(f"{d}={judge.get(d, '?')}" for d in dims))
    if violation:
        print("  ⚠️  치명적 규칙 위반 감지")
    if judge.get("issues"):
        print(f"  문제점: {judge['issues']}")


def _print_summary(results: list[dict]) -> None:
    valid = [r for r in results if "judge" in r and "error" not in r.get("judge", {})]
    if not valid:
        print("채점 결과 없음.")
        return

    dims = ["brevity", "no_markdown", "device_citation", "urgency"]
    avg_overall = sum(r["judge"]["overall"] for r in valid) / len(valid)
    violations = sum(1 for r in valid if r["judge"].get("violation"))
    low = [r["scenario_id"] for r in valid if r["judge"]["overall"] < 3.0]

    print(f"\n{'='*60}")
    print(f"[SMS 평가 요약] {len(valid)}개 채점")
    print(f"  overall 평균: {avg_overall:.1f} / 5.0")
    for d in dims:
        vals = [float(r["judge"].get(d, 0)) for r in valid]
        print(f"  {d}: {sum(vals)/len(vals):.1f}")
    print(f"  치명적 위반: {violations}건")
    if low:
        print(f"  저점 SMS (overall < 3.0): {low}")

    avg_ms = sum(r.get("sms_ms", 0) for r in valid) / len(valid)
    print(f"  EXAONE 평균 응답시간: {avg_ms:.0f}ms")


# ── 메인 ──────────────────────────────────────────────────────────────────────

async def main(args: argparse.Namespace) -> None:
    api_key = _load_api_key()
    model = args.model
    exaone_url = args.exaone_url
    limit = args.limit

    print(f"dataset.jsonl 로드 중: {DATASET_PATH}")
    bundles = _load_unique_bundles(limit)
    print(f"  고유 번들: {len(bundles)}개 (limit={limit})")
    print(f"  EXAONE 서버: {exaone_url}")
    print(f"  Judge 모델: {model}\n")

    RESULTS_DIR.mkdir(exist_ok=True)

    # Step 1: EXAONE SMS 순차 생성
    sms_items: list[dict] = []
    print("─── SMS 생성 (EXAONE 순차 호출) ───")
    for i, item in enumerate(bundles, 1):
        sid = item.get("scenario_id", "?")
        print(f"  [{i:02d}/{len(bundles)}] {sid} 생성 중...", end=" ", flush=True)
        try:
            sms_text, sms_ms = _generate_sms_sync(item["bundle"], exaone_url)
            print(f"완료 ({sms_ms}ms)")
            sms_items.append({**item, "sms": sms_text, "sms_ms": sms_ms})
        except Exception as e:
            print(f"🔴 오류: {e}")
            sms_items.append({**item, "sms": None, "sms_ms": 0, "sms_error": str(e)})

    # Step 2: GPT-4o 채점 (비동기 병렬)
    valid_items = [it for it in sms_items if it.get("sms")]
    print(f"\n─── SMS 채점 (GPT-4o 병렬 호출, {len(valid_items)}건) ───")

    async def _judge_one(client: httpx.AsyncClient, item: dict) -> dict:
        try:
            judge = await _judge_sms(client, api_key, model, item["sms"], item["bundle"])
            return {**item, "judge": judge}
        except Exception as e:
            return {**item, "judge": {"error": str(e)}}

    async with httpx.AsyncClient() as client:
        tasks = [_judge_one(client, it) for it in valid_items]
        judged_items = await asyncio.gather(*tasks)

    # 실패 항목(SMS 생성 오류)도 결과에 포함
    failed_items = [it for it in sms_items if not it.get("sms")]
    all_results = list(judged_items) + failed_items

    # 결과 출력 (scenario_id 순)
    print()
    for i, r in enumerate(judged_items, 1):
        if "judge" in r and "error" not in r.get("judge", {}):
            _print_sms_result(i, r, r["sms"], r.get("sms_ms", 0), r["judge"])
        else:
            err = r.get("judge", {}).get("error") or r.get("sms_error", "unknown")
            print(f"\n[{i:02d}] {r.get('scenario_id', '?')} 🔴 오류: {err}")

    _print_summary(list(judged_items))

    # 결과 저장
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = RESULTS_DIR / f"sms_eval_{ts}.json"
    output = {
        "timestamp": ts,
        "model": model,
        "exaone_url": exaone_url,
        "limit": limit,
        "total": len(bundles),
        "generated": len(valid_items),
        "results": all_results,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n결과 저장: {out_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="SMS 알람 메시지 품질 평가")
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="평가할 최대 번들 수 (기본 20)",
    )
    parser.add_argument(
        "--model",
        default="gpt-4o",
        help="Judge 모델 (기본 gpt-4o)",
    )
    parser.add_argument(
        "--exaone-url",
        default="http://127.0.0.1:8081",
        help="EXAONE 서버 URL (기본 http://127.0.0.1:8081)",
    )
    args = parser.parse_args()
    asyncio.run(main(args))
