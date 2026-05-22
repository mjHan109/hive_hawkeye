"""프롬프트 개선 어드바이저 — dataset.jsonl의 저점 케이스를 분석해 시스템 프롬프트 규칙 개선안을 제안한다.

사용법:
  # 전체 저점 케이스 분석 (기본 threshold 4.0 / actionability 3.5)
  python scripts/eval/prompt_advisor.py

  # 특정 시나리오 유형만
  python scripts/eval/prompt_advisor.py --type complex_fault

  # 임계값 변경
  python scripts/eval/prompt_advisor.py --threshold 4.2

  # judge 모델 지정
  python scripts/eval/prompt_advisor.py --model gpt-4o
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
RESULTS_DIR = Path(__file__).parent / "results"
DATASET_PATH = RESULTS_DIR / "dataset.jsonl"

sys.path.insert(0, str(REPO / "scripts/eval"))
from judge import _load_api_key  # noqa: E402


# ── 분석 프롬프트 ─────────────────────────────────────────────────────────────

_ADVISOR_SYSTEM = """\
당신은 NMS 알람 분석 AI 시스템의 프롬프트 엔지니어입니다.
제공된 저점 케이스들을 분석하고, 시스템 프롬프트 규칙을 개선하는 구체적인 제안을 JSON으로 반환합니다.
반드시 JSON만 반환하세요 (마크다운 없이)."""

_ADVISOR_USER_TMPL = """\
다음은 NMS 알람 분석 AI의 저점 케이스들입니다 (시나리오 유형: {scenario_type}).

## 현재 시스템 프롬프트 규칙
{system_prompt}

## 저점 케이스 목록 ({count}건)

{cases}

---
위 케이스들을 분석하여 다음 JSON 형식으로 반환하세요:

{{
  "type": "시나리오 유형",
  "root_cause": "이 케이스들이 낮은 점수를 받는 근본 원인 (한국어 2-3문장)",
  "rule_proposals": ["추가해야 할 새 규칙 1", "추가해야 할 새 규칙 2", ...],
  "modified_rules": {{"규칙 번호(예: rule_3)": "개선된 규칙 내용 (기존 규칙을 교체)"}},
  "example_improved_response": "가장 대표적인 케이스에 대한 이상적인 응답 예시"
}}"""

_SYSTEM_PROMPT_TEXT = """\
1. 이력·[Active]에 L1이 있으면 반드시 '긴급' 사용.
2. [Active]에 알람이 있으면 절대 '정상' 사용 금지.
3. 이력 0건이어도 [Active] 알람은 '미복구' 명시.
4. [근본원인] 주석이 있으면 장비명과 '근본 원인' 단어를 반드시 답변에 포함하세요.
5. [패턴] 예외시간이 있으면 반드시 '예외시간' 단어를 사용하세요.
6. 번들에 [패턴]이 있으면 그 키워드를 반드시 그대로 답변에 포함.
7. [Active] none이면 현재 이상 없는 상태. 이력이 있으면 '현재 복구/해소' 명시.
8. [Remediation] 섹션이 있으면 해당 이벤트 코드의 조치 방법을 반드시 언급하세요."""


# ── dataset.jsonl 로드 ────────────────────────────────────────────────────────

def _load_dataset() -> list[dict]:
    """dataset.jsonl을 읽어 gpt4o 평가 결과가 있는 항목만 반환."""
    if not DATASET_PATH.exists():
        print(f"❌ dataset.jsonl 없음: {DATASET_PATH}")
        sys.exit(1)

    entries: list[dict] = []
    with open(DATASET_PATH, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                print(f"  ⚠️  라인 {i} JSON 파싱 오류 — 건너뜀")
                continue

            gpt4o = entry.get("gpt4o")
            if not isinstance(gpt4o, dict):
                continue
            if "error" in gpt4o:
                continue
            if gpt4o.get("overall") is None:
                continue
            entries.append(entry)

    return entries


def _filter_weak_cases(
    entries: list[dict],
    overall_threshold: float,
    actionability_threshold: float,
    type_filter: str | None,
) -> list[dict]:
    """저점 케이스 필터링."""
    weak = []
    for entry in entries:
        gpt4o = entry.get("gpt4o", {})
        overall = float(gpt4o.get("overall", 5.0))
        actionability = float(gpt4o.get("actionability", 5.0))

        is_weak = overall < overall_threshold or actionability < actionability_threshold
        if not is_weak:
            continue

        if type_filter and entry.get("type") != type_filter:
            continue

        weak.append(entry)

    return weak


def _group_by_type(entries: list[dict], top_n: int = 3) -> dict[str, list[dict]]:
    """유형별로 그룹화하고, 각 그룹에서 최악 케이스 top_n개 선택."""
    groups: dict[str, list[dict]] = {}
    for entry in entries:
        t = entry.get("type") or "unknown"
        groups.setdefault(t, []).append(entry)

    # 각 그룹 내에서 overall 오름차순 정렬 후 상위 top_n 유지
    result = {}
    for t, group in groups.items():
        sorted_group = sorted(
            group,
            key=lambda e: (
                float(e.get("gpt4o", {}).get("overall", 5.0))
                + float(e.get("gpt4o", {}).get("actionability", 5.0)) * 0.5
            ),
        )
        result[t] = sorted_group[:top_n]

    return result


# ── 케이스 직렬화 ─────────────────────────────────────────────────────────────

def _format_cases_for_prompt(cases: list[dict]) -> str:
    """케이스 목록을 프롬프트용 텍스트로 직렬화."""
    lines = []
    for i, entry in enumerate(cases, 1):
        gpt4o = entry.get("gpt4o", {})
        bundle = (entry.get("bundle") or "").strip()
        response = (entry.get("response") or "").strip()

        # 번들/응답 길이 제한 (토큰 절약)
        bundle_short = bundle[:400] + ("..." if len(bundle) > 400 else "")
        response_short = response[:300] + ("..." if len(response) > 300 else "")

        dims = ["clarity", "urgency_accuracy", "actionability", "completeness", "korean_quality"]
        score_str = " | ".join(
            f"{d}={gpt4o.get(d, '?')}" for d in dims
        )
        overall = gpt4o.get("overall", "?")
        issues = gpt4o.get("issues") or []
        suggestion = gpt4o.get("suggestion") or ""
        hallucination = gpt4o.get("hallucination", False)

        sid = entry.get("scenario_id", f"case-{i}")
        lines.append(
            f"### 케이스 {i} [{sid}]\n"
            f"**번들:**\n{bundle_short}\n\n"
            f"**AI 응답:**\n{response_short}\n\n"
            f"**점수:** overall={overall} | {score_str}\n"
            f"**환각:** {hallucination}\n"
            f"**문제점:** {issues}\n"
            f"**개선 제안(judge):** {suggestion}\n"
        )
    return "\n---\n".join(lines)


# ── GPT-4o 호출 ───────────────────────────────────────────────────────────────

async def _call_advisor(
    client: httpx.AsyncClient,
    api_key: str,
    model: str,
    scenario_type: str,
    cases: list[dict],
) -> dict:
    cases_text = _format_cases_for_prompt(cases)
    user_msg = _ADVISOR_USER_TMPL.format(
        scenario_type=scenario_type,
        system_prompt=_SYSTEM_PROMPT_TEXT,
        count=len(cases),
        cases=cases_text,
    )

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _ADVISOR_SYSTEM},
            {"role": "user", "content": user_msg},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
        "max_tokens": 1200,
    }

    r = await client.post(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=60.0,
    )
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    return json.loads(content)


# ── 통합 제안 생성 ─────────────────────────────────────────────────────────────

async def _call_consolidated(
    client: httpx.AsyncClient,
    api_key: str,
    model: str,
    per_type_results: list[dict],
) -> dict:
    """모든 유형 분석 결과를 취합해 최종 통합 규칙 제안을 생성한다."""
    summaries = []
    for r in per_type_results:
        summaries.append(
            f"유형: {r.get('type', '?')}\n"
            f"  근본원인: {r.get('root_cause', '')}\n"
            f"  신규 규칙: {r.get('rule_proposals', [])}\n"
            f"  수정 규칙: {r.get('modified_rules', {})}"
        )

    user_msg = (
        "다음은 여러 시나리오 유형에 대한 프롬프트 개선 분석입니다:\n\n"
        + "\n\n".join(summaries)
        + "\n\n위 분석을 종합하여 전체 시스템 프롬프트에 적용할 최종 통합 규칙을 JSON으로 반환하세요:\n"
        "{\n"
        '  "consolidated_rule_proposals": ["최우선 추가 규칙 1", "규칙 2", ...],\n'
        '  "consolidated_modified_rules": {"rule_N": "개선된 규칙 텍스트"},\n'
        '  "priority_order": ["가장 시급한 개선 항목 순서로 나열"]\n'
        "}"
    )

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _ADVISOR_SYSTEM},
            {"role": "user", "content": user_msg},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
        "max_tokens": 800,
    }

    r = await client.post(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=60.0,
    )
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    return json.loads(content)


# ── 결과 출력 ──────────────────────────────────────────────────────────────────

def _print_type_result(result: dict) -> None:
    t = result.get("type", "?")
    print(f"\n{'='*60}")
    print(f"[유형: {t}]")
    print(f"  근본 원인: {result.get('root_cause', '')}")

    proposals = result.get("rule_proposals") or []
    if proposals:
        print(f"  신규 규칙 제안:")
        for p in proposals:
            print(f"    - {p}")

    modified = result.get("modified_rules") or {}
    if modified:
        print(f"  수정 규칙:")
        for k, v in modified.items():
            print(f"    [{k}] {v}")

    example = result.get("example_improved_response") or ""
    if example:
        short = example[:200] + ("..." if len(example) > 200 else "")
        print(f"  개선 응답 예시: {short}")


def _print_consolidated(result: dict) -> None:
    print(f"\n{'='*60}")
    print("[통합 규칙 제안]")

    proposals = result.get("consolidated_rule_proposals") or []
    if proposals:
        print("  추가 규칙:")
        for p in proposals:
            print(f"    - {p}")

    modified = result.get("consolidated_modified_rules") or {}
    if modified:
        print("  수정 규칙:")
        for k, v in modified.items():
            print(f"    [{k}] {v}")

    priority = result.get("priority_order") or []
    if priority:
        print("  우선순위:")
        for i, item in enumerate(priority, 1):
            print(f"    {i}. {item}")


# ── 메인 ──────────────────────────────────────────────────────────────────────

async def main(args: argparse.Namespace) -> None:
    api_key = _load_api_key()
    model = args.model

    print(f"dataset.jsonl 로드 중: {DATASET_PATH}")
    all_entries = _load_dataset()
    print(f"  전체 항목: {len(all_entries)}건")

    weak = _filter_weak_cases(
        all_entries,
        overall_threshold=args.threshold,
        actionability_threshold=3.5,
        type_filter=args.type,
    )
    print(f"  저점 케이스: {len(weak)}건 (overall < {args.threshold} OR actionability < 3.5)")

    if not weak:
        print("저점 케이스가 없습니다. --threshold를 높여 보세요.")
        return

    if args.type:
        # 단일 유형 처리
        groups = {args.type: sorted(
            weak,
            key=lambda e: (
                float(e.get("gpt4o", {}).get("overall", 5.0))
                + float(e.get("gpt4o", {}).get("actionability", 5.0)) * 0.5
            ),
        )[:3]}
    else:
        groups = _group_by_type(weak, top_n=3)

    print(f"  유형 그룹: {list(groups.keys())}")
    print(f"  Judge 모델: {model}\n")

    RESULTS_DIR.mkdir(exist_ok=True)

    per_type_results: list[dict] = []

    async with httpx.AsyncClient() as client:
        for scenario_type, cases in groups.items():
            print(f"🟡 [{scenario_type}] {len(cases)}건 분석 중...", end=" ", flush=True)
            try:
                result = await _call_advisor(client, api_key, model, scenario_type, cases)
                result["type"] = scenario_type
                result["case_count"] = len(cases)
                result["case_ids"] = [e.get("scenario_id") for e in cases]
                per_type_results.append(result)
                print("🟢 완료")
                _print_type_result(result)
            except Exception as e:
                print(f"🔴 오류: {e}")
                per_type_results.append({
                    "type": scenario_type,
                    "error": str(e),
                    "case_count": len(cases),
                })

        # 통합 제안 (유형이 2개 이상일 때만)
        valid_results = [r for r in per_type_results if "error" not in r]
        consolidated: dict = {}
        if len(valid_results) >= 2:
            print(f"\n🟡 통합 규칙 제안 생성 중...", end=" ", flush=True)
            try:
                consolidated = await _call_consolidated(client, api_key, model, valid_results)
                print("🟢 완료")
                _print_consolidated(consolidated)
            except Exception as e:
                print(f"🔴 통합 제안 오류: {e}")
        elif len(valid_results) == 1:
            # 단일 유형이면 해당 결과를 consolidated로 사용
            r = valid_results[0]
            consolidated = {
                "consolidated_rule_proposals": r.get("rule_proposals") or [],
                "consolidated_modified_rules": r.get("modified_rules") or {},
                "priority_order": [],
            }

    # 결과 저장
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = RESULTS_DIR / f"prompt_advisor_{ts}.json"
    output = {
        "timestamp": ts,
        "model": model,
        "threshold": args.threshold,
        "type_filter": args.type,
        "weak_case_count": len(weak),
        "per_type": per_type_results,
        "consolidated": consolidated,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n결과 저장: {out_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="프롬프트 개선 어드바이저")
    parser.add_argument(
        "--type",
        default=None,
        help="특정 시나리오 유형만 분석 (예: complex_fault)",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=4.0,
        help="overall 점수 임계값 (기본 4.0)",
    )
    parser.add_argument(
        "--model",
        default="gpt-4o",
        help="분석에 사용할 GPT 모델 (기본 gpt-4o)",
    )
    args = parser.parse_args()
    asyncio.run(main(args))
