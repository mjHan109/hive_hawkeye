"""시나리오 확장 — GPT-4o로 새 알람 시나리오를 생성하고, GPT-4o-mini 응답을 judge한다.

기존 21개 시나리오를 넘어 다양한 장애 패턴을 커버하는 새 케이스를 만든다.

사용법:
  python scripts/eval/expand.py            # 20개 신규 시나리오 생성
  python scripts/eval/expand.py --count 40  # 40개 생성
  python scripts/eval/expand.py --judge-only results/scenarios_extended_*.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts/eval"))
RESULTS_DIR = Path(__file__).parent / "results"
DATASET_PATH = RESULTS_DIR / "dataset.jsonl"

from judge import _load_api_key, _call_judge

# interpret.py _SYSTEM_PROMPT와 동기화 유지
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

_GEN_SYSTEM = """\
당신은 한국 NMS 알람 분석 AI를 위한 테스트 시나리오 설계 전문가입니다.
실제 네트워크 운영 환경의 다양한 장애 상황을 반영한 현실적인 시나리오를 만듭니다."""

_GEN_USER = """\
다음 NMS 알람 분석 eval 시나리오를 {count}개 생성해주세요.

## 기존 시나리오 유형 (이미 커버됨, 중복 최소화)
- single_device_down: 단일 장비 다운
- multi_port_down: 다중 포트 다운
- utilization_exceed: CPU/메모리/디스크 임계치 초과
- complex_fault: 복합 장애 (연쇄 장애, 근본 원인)
- no_active_alarm: 알람 없는 정상 상태
- escalation: 등급 상승
- maintenance_window: 예외시간 패턴
- snmp_trap: SNMP 트랩
- syslog_event: Syslog 이벤트

## 새로 만들 유형 (다양성을 위해 아래 유형 포함)
- flapping: 장비가 반복적으로 Up/Down
- partial_recovery: 일부만 복구된 상황
- cascading_multi_site: 여러 사이트 연쇄 장애
- intermittent: 간헐적 알람 패턴
- false_positive_risk: 오탐 가능성 있는 상황
- high_severity_cluster: 동일 장비 여러 L1 동시 발생
- bandwidth_exhaustion: 대역폭 포화
- authentication_failure: 인증 실패 반복
- hardware_degradation: 하드웨어 성능 저하 징후

## 번들 형식 (반드시 이 형식 사용)
[이력24h N건] L레벨 장비명 MM-DD HH:MM 이벤트명
[타입집계] 코드=건수 ...
[Active N] L레벨 장비명(IP) 이벤트명(코드) MM-DD HH:MM
[Remediation] 코드 이벤트명: 설명

## 반드시 아래 형식의 JSON 객체로 반환 (마크다운 없이):
{{"scenarios": [
  {{
    "id": "EXT-01",
    "type": "유형코드",
    "description": "시나리오 설명 (한국어, 1줄)",
    "bundle": "번들 내용",
    "query": "운영자 질의 (한국어)",
    "must_contain": ["반드시 있어야 할 키워드1", "키워드2"],
    "must_not_invent": ["있으면 안 되는 가상 장비명1"],
    "must_reference": ["번들에서 인용해야 할 값1"],
    "should_contain": ["있으면 좋은 키워드"]
  }}
]}}"""


async def generate_scenarios(
    client: httpx.AsyncClient, api_key: str, count: int
) -> list[dict]:
    print(f"GPT-4o로 {count}개 시나리오 생성 중...")
    r = await client.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": "gpt-4o",
            "messages": [
                {"role": "system", "content": _GEN_SYSTEM},
                {"role": "user", "content": _GEN_USER.format(count=count)},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.8,
            "max_tokens": 8000,
        },
        timeout=60.0,
    )
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    parsed = json.loads(content)
    # GPT-4o는 {"scenarios": [...]} 또는 {"items": [...]} 형태로 반환할 수 있음
    if isinstance(parsed, dict):
        # "scenarios" 키 우선, 없으면 list 값 탐색
        if "scenarios" in parsed and isinstance(parsed["scenarios"], list):
            scenarios = parsed["scenarios"]
        else:
            scenarios = next(
                (v for v in parsed.values() if isinstance(v, list)), []
            )
    elif isinstance(parsed, list):
        scenarios = parsed
    else:
        scenarios = []
    # 각 항목이 비어있지 않은 str이면 json.loads 재시도
    fixed = []
    for s in scenarios:
        if isinstance(s, str):
            s = s.strip()
            if s:
                try:
                    fixed.append(json.loads(s))
                except json.JSONDecodeError:
                    pass
        elif isinstance(s, dict):
            fixed.append(s)
    scenarios = fixed
    print(f"  → {len(scenarios)}개 생성됨")
    return scenarios


async def generate_and_judge_scenario(
    client: httpx.AsyncClient,
    api_key: str,
    scenario: dict,
    sem: asyncio.Semaphore,
) -> dict:
    async with sem:
        sid = scenario.get("id", "?")
        bundle = scenario.get("bundle", "")
        query = scenario.get("query", "알람 상황 분석해줘")
        scenario_type = scenario.get("type", "")

        print(f"  [{sid}] 응답 생성+채점...", end=" ", flush=True)
        t0 = time.perf_counter()
        try:
            # GPT-4o-mini로 응답 생성
            resp_r = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": "gpt-4o-mini",
                    "messages": [
                        {"role": "system", "content": _SYSTEM_PROMPT},
                        {"role": "user", "content": f"{query}\n\n{bundle}"},
                    ],
                    "temperature": 0.3,
                    "max_tokens": 300,
                },
                timeout=30.0,
            )
            resp_r.raise_for_status()
            response = resp_r.json()["choices"][0]["message"]["content"]
            gen_ms = int((time.perf_counter() - t0) * 1000)

            # GPT-4o-mini judge
            score = await _call_judge(client, api_key, "gpt-4o-mini", bundle, response, scenario_type)
            dims = ["clarity", "urgency_accuracy", "actionability", "completeness", "korean_quality"]
            vals = [score.get(d, 3) for d in dims]
            score["overall"] = round(sum(vals) / len(vals), 1)
            score["judge_model"] = "gpt-4o-mini"

            flag = "🔴" if score.get("hallucination") else ("🟡" if score["overall"] < 3.5 else "🟢")
            print(f"{flag} overall={score['overall']} | {gen_ms}ms")

            result = {
                "scenario_id": sid,
                "type": scenario_type,
                "description": scenario.get("description", ""),
                "bundle": bundle,
                "query": query,
                "response": response,
                "elapsed_ms": gen_ms,
                "model": "gpt-4o-mini",
                "gpt4o": score,
                # keyword scoring
                "score": _keyword_score(scenario, response),
            }
            # dataset 누적
            entry = {
                "scenario_id": sid, "type": scenario_type,
                "bundle": bundle, "response": response,
                "model": "gpt-4o-mini", "keyword_pass": result["score"]["pass"],
                "gpt4o": score,
            }
            with open(DATASET_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            return result

        except Exception as e:
            print(f"❌ {e}")
            return {"scenario_id": sid, "error": str(e)}


def _keyword_score(scenario: dict, response: str) -> dict:
    must = scenario.get("must_contain", [])
    hits = [k for k in must if k in response]
    viols = [k for k in scenario.get("must_not_invent", []) if k in response]
    refs = scenario.get("must_reference", [])
    ref_hits = [v for v in refs if v in response]
    passed = len(hits) == len(must) and not viols and (not refs or ref_hits)
    return {
        "must_contain_hits": len(hits), "must_contain_total": len(must),
        "must_contain_missing": [k for k in must if k not in response],
        "hallucination_violations": viols,
        "must_reference_hits": len(ref_hits), "must_reference_total": len(refs),
        "pass": passed,
    }


async def main(args: argparse.Namespace) -> None:
    api_key = _load_api_key()
    RESULTS_DIR.mkdir(exist_ok=True)

    if args.judge_only:
        path = Path(args.judge_only)
        scenarios = json.loads(path.read_text())
        print(f"기존 시나리오 파일 로드: {path.name} ({len(scenarios)}개)")
    else:
        async with httpx.AsyncClient() as client:
            scenarios = await generate_scenarios(client, api_key, args.count)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        scen_path = RESULTS_DIR / f"scenarios_extended_{ts}.json"
        with open(scen_path, "w", encoding="utf-8") as f:
            json.dump(scenarios, f, ensure_ascii=False, indent=2)
        print(f"시나리오 저장: {scen_path.name}")

    print(f"\nGPT-4o-mini 응답 생성 + 채점 시작 ({len(scenarios)}개)...")
    sem = asyncio.Semaphore(5)
    async with httpx.AsyncClient() as client:
        tasks = [generate_and_judge_scenario(client, api_key, s, sem) for s in scenarios]
        results = await asyncio.gather(*tasks)

    results = [r for r in results if r and "error" not in r]
    if not results:
        print("결과 없음")
        return

    valids = [r for r in results if "gpt4o" in r]
    avg = sum(r["gpt4o"]["overall"] for r in valids) / len(valids)
    kw_pass = sum(1 for r in results if r.get("score", {}).get("pass"))
    halluc = sum(1 for r in valids if r["gpt4o"].get("hallucination"))

    print(f"\n{'='*60}")
    print(f"[확장 시나리오 결과] {len(valids)}개")
    print(f"  overall 평균: {avg:.1f} | 키워드 PASS: {kw_pass}/{len(results)} | 환각: {halluc}건")
    low = [r["scenario_id"] for r in valids if r["gpt4o"]["overall"] < 3.5]
    if low:
        print(f"  개선 필요: {low}")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = RESULTS_DIR / f"expanded_{ts}.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n결과 저장: {out.name}")

    total = sum(1 for _ in open(DATASET_PATH) if _.strip()) if DATASET_PATH.exists() else 0
    print(f"dataset.jsonl 누적: {total}건")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="GPT-4o 시나리오 확장 + GPT-4o-mini 채점")
    parser.add_argument("--count", type=int, default=20, help="생성할 시나리오 수 (기본 20)")
    parser.add_argument("--judge-only", help="기존 시나리오 JSON만 채점 (생성 생략)")
    args = parser.parse_args()
    asyncio.run(main(args))
