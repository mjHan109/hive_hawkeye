"""Fine-tune data preparation — filters dataset.jsonl by quality tier and
optionally rewrites medium-quality entries with GPT-4o.

Usage:
    python scripts/eval/finetune_prep.py                   # overall>=4.5 only, no rewrite
    python scripts/eval/finetune_prep.py --rewrite         # also rewrite medium quality
    python scripts/eval/finetune_prep.py --min-score 4.0   # lower good threshold
    python scripts/eval/finetune_prep.py --rewrite --min-score 4.0
    python scripts/eval/finetune_prep.py --limit 50        # process first 50 entries only

Tiers (with default --min-score 4.5):
    good:   overall >= min_score  AND hallucination=false  -> use response as-is
    medium: 3.5 <= overall < min_score  AND hallucination=false -> rewrite with GPT-4o
                                                                   (only when --rewrite)
    bad:    overall < 3.5 OR hallucination=true             -> skip always

Output files (under results/):
    finetune_chatml_<ts>.jsonl  — ChatML format for llama.cpp
    finetune_alpaca_<ts>.jsonl  — Alpaca / instruction format

Failed rewrites are dropped (not substituted with the original response).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

import httpx

# ── Paths ────────────────────────────────────────────────────────────────────
RESULTS_DIR = Path(__file__).parent / "results"
DATASET_PATH = RESULTS_DIR / "dataset.jsonl"

# ── System prompt (verbatim from interpret.py) ────────────────────────────────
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

# Rewrite prompt asks GPT-4o to produce a concise ideal response
_REWRITE_SYSTEM = (
    "당신은 NMS 알람 분석 전문가입니다. 아래 규칙을 엄격히 따르는 모범 답변을 "
    "2~4문장으로 작성하세요. 번들에 없는 정보는 절대 추가하지 마세요.\n"
    + _SYSTEM_PROMPT
)

_REWRITE_USER_TMPL = """\
## 번들 데이터
{bundle}

## 기존 AI 응답 (참고용)
{response}

## 평가자 개선 의견
{suggestion}

위 번들을 근거로, 평가자 의견을 반영한 모범 답변을 2~4문장으로 작성하세요.
장비명·IP·이벤트코드를 반드시 포함하고, 조치 방향으로 마무리하세요."""


# ── Tier classification ───────────────────────────────────────────────────────

def classify(entry: dict, min_score: float) -> str:
    """Return 'good', 'medium', or 'bad'."""
    judge = entry.get("gpt4o", {})
    overall = judge.get("overall", 0.0)
    hallucination = judge.get("hallucination", True)
    if hallucination:
        return "bad"
    if overall >= min_score:
        return "good"
    if overall >= 3.5:
        return "medium"
    return "bad"


# ── Output record builders ────────────────────────────────────────────────────

def _user_message(entry: dict) -> str:
    bundle = entry.get("bundle", "")
    scenario_type = entry.get("type", "unknown")
    return f"{bundle}\n\n[질의] {scenario_type} 알람 상황을 분석해주세요"


def to_chatml(entry: dict, ideal_response: str) -> dict:
    return {
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": _user_message(entry)},
            {"role": "assistant", "content": ideal_response},
        ]
    }


def to_alpaca(entry: dict, ideal_response: str) -> dict:
    return {
        "instruction": _SYSTEM_PROMPT,
        "input": _user_message(entry),
        "output": ideal_response,
    }


# ── GPT-4o rewrite ────────────────────────────────────────────────────────────

async def _rewrite_one(
    client: httpx.AsyncClient,
    api_key: str,
    sem: asyncio.Semaphore,
    entry: dict,
) -> Optional[str]:
    """Return rewritten response string, or None on failure."""
    bundle = entry.get("bundle", "")
    response = entry.get("response", "")
    suggestion = entry.get("gpt4o", {}).get("suggestion", "")

    payload = {
        "model": "gpt-4o",
        "messages": [
            {"role": "system", "content": _REWRITE_SYSTEM},
            {
                "role": "user",
                "content": _REWRITE_USER_TMPL.format(
                    bundle=bundle,
                    response=response,
                    suggestion=suggestion,
                ),
            },
        ],
        "temperature": 0.3,
        "max_tokens": 512,
    }
    async with sem:
        try:
            r = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=45.0,
            )
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"].strip()
        except Exception as exc:  # noqa: BLE001
            sid = entry.get("scenario_id", "?")
            print(f"  [WARN] rewrite failed for {sid}: {exc}", file=sys.stderr)
            return None


# ── Main ──────────────────────────────────────────────────────────────────────

async def main(args: argparse.Namespace) -> None:
    # Load dataset
    if not DATASET_PATH.exists():
        print(f"ERROR: dataset not found at {DATASET_PATH}", file=sys.stderr)
        sys.exit(1)

    raw: list[dict] = []
    with DATASET_PATH.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                raw.append(json.loads(line))

    # Optionally limit
    if args.limit > 0:
        raw = raw[: args.limit]

    total = len(raw)

    # Deduplicate by bundle content — expand.py reuses EXT-01…EXT-09 IDs
    # across runs but generates different bundles each time, so dedup by
    # (scenario_id, type) would collapse 60 distinct entries into 1.
    seen: set[str] = set()
    deduped: list[dict] = []
    for entry in raw:
        key = entry.get("bundle", "")
        if key not in seen:
            seen.add(key)
            deduped.append(entry)

    # Classify tiers
    good_entries: list[dict] = []
    medium_entries: list[dict] = []
    bad_count = 0

    for entry in deduped:
        tier = classify(entry, args.min_score)
        if tier == "good":
            good_entries.append(entry)
        elif tier == "medium":
            medium_entries.append(entry)
        else:
            bad_count += 1

    # Rewrite medium entries if requested
    rewrites_attempted = 0
    rewrites_succeeded = 0
    rewritten: list[tuple[dict, str]] = []  # (entry, ideal_response)

    if args.rewrite and medium_entries:
        # Import _load_api_key only when rewrites are needed
        sys.path.insert(0, str(Path(__file__).parent))
        from judge import _load_api_key  # noqa: PLC0415

        api_key = _load_api_key()
        sem = asyncio.Semaphore(5)

        async with httpx.AsyncClient() as client:
            tasks = [
                _rewrite_one(client, api_key, sem, entry)
                for entry in medium_entries
            ]
            rewrites_attempted = len(tasks)
            results = await asyncio.gather(*tasks)

        for entry, result in zip(medium_entries, results):
            if result is not None:
                rewritten.append((entry, result))
                rewrites_succeeded += 1

    # Build output records
    records_chatml: list[dict] = []
    records_alpaca: list[dict] = []

    for entry in good_entries:
        ideal = entry["response"]
        records_chatml.append(to_chatml(entry, ideal))
        records_alpaca.append(to_alpaca(entry, ideal))

    for entry, ideal in rewritten:
        records_chatml.append(to_chatml(entry, ideal))
        records_alpaca.append(to_alpaca(entry, ideal))

    # Write output files
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    chatml_path = RESULTS_DIR / f"finetune_chatml_{ts}.jsonl"
    alpaca_path = RESULTS_DIR / f"finetune_alpaca_{ts}.jsonl"

    with chatml_path.open("w", encoding="utf-8") as fh:
        for rec in records_chatml:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    with alpaca_path.open("w", encoding="utf-8") as fh:
        for rec in records_alpaca:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    output_count = len(records_chatml)
    print(
        f"total={total}  good={len(good_entries)}  medium={len(medium_entries)}  "
        f"bad={bad_count}  rewrites_attempted={rewrites_attempted}  "
        f"rewrites_succeeded={rewrites_succeeded}  output={output_count}"
    )
    print(f"chatml  -> {chatml_path}")
    print(f"alpaca  -> {alpaca_path}")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare fine-tune JSONL files from evaluated dataset.jsonl"
    )
    parser.add_argument(
        "--rewrite",
        action="store_true",
        help="Rewrite medium-quality entries with GPT-4o (requires OPENAI_API_KEY)",
    )
    parser.add_argument(
        "--min-score",
        type=float,
        default=4.5,
        dest="min_score",
        help="Minimum overall score for 'good' tier (default: 4.5). "
             "Medium tier is always 3.5 <= overall < min_score.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Limit number of raw entries processed (0 = all, default: 0)",
    )
    return parser.parse_args()


if __name__ == "__main__":
    asyncio.run(main(_parse_args()))
