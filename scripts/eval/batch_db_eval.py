"""실 DB 알람 번들 배치 eval — EXAONE 분석 + GPT-4o-mini 채점 → dataset.jsonl 누적.

사용법:
  python scripts/eval/batch_db_eval.py               # 1 번들, 24h 윈도우
  python scripts/eval/batch_db_eval.py --count 3     # 3회 실행 (1h/6h/24h 윈도우)
  python scripts/eval/batch_db_eval.py --hours 6     # 단일 실행, 6h 윈도우
  python scripts/eval/batch_db_eval.py --query "현재 알람 상황 어때?"  # 커스텀 질의

환경 변수:
  NMS_DATABASE_URL  — 필수. 없으면 exit 1.
  OPENAI_API_KEY    — 채점용. 없어도 응답은 저장됨.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

# ── 경로 설정 ─────────────────────────────────────────────────────────────────
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "workflows/nms_alarm_query/src"))
sys.path.insert(0, str(REPO / "workflows/web_nat_chat/src"))
sys.path.insert(0, str(REPO / "scripts/eval"))

RESULTS_DIR = Path(__file__).parent / "results"
DATASET_PATH = RESULTS_DIR / "dataset.jsonl"

# ── DB 환경 변수 검증 ─────────────────────────────────────────────────────────
_NMS_DB_URL = os.environ.get("NMS_DATABASE_URL", "")
if not _NMS_DB_URL:
    print(
        "오류: NMS_DATABASE_URL 환경 변수가 설정되지 않았습니다.\n"
        "  export NMS_DATABASE_URL='mysql+pymysql://user:pass@host/db'\n"
        "  실행 후 다시 시도하세요."
    )
    sys.exit(1)

# judge 모듈 임포트 (scripts/eval이 이미 sys.path에 있음)
from judge import _load_api_key, _call_judge  # noqa: E402

# ── EXAONE 시스템 프롬프트 (interpret.py / expand.py와 동기화 유지) ──────────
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

# --count 모드에서 사용할 hours 시퀀스
_HOURS_SEQUENCE = [1, 6, 24, 48, 72]


# ── DB 번들 빌드 ──────────────────────────────────────────────────────────────
def _fetch_bundle_compact_local(hours: int = 24) -> tuple[str, int]:
    """실 DB 3종 조회 → 컴팩트 번들 문자열 + 총 DB 행 수.

    interpret.py._fetch_bundle_compact()을 미러링하되 hours 파라미터를 받는다.
    web_nat_chat 임포트는 함수 내부에서 수행해 스크립트 로드 시 임포트 오류를 방지한다.
    """
    from nms_alarm_query.nms_db.scope import mch_scope_params
    from nms_alarm_query.nms_db.session import run_query
    from nms_alarm_query.nms_db.sql_templates import (
        pick_count_by_type_sql,
        pick_event_context_sql,
        pick_recent_critical_sql,
    )
    from nms_alarm_query.register import compute_window_start_utc
    from web_nat_chat.interpret import _build_compact_bundle

    scope = mch_scope_params()
    ws = compute_window_start_utc(hours)
    event_levels = [1, 2]

    rows_hist = run_query(
        pick_recent_critical_sql(),
        {
            "_event_levels": event_levels,
            "window_start": ws,
            "page_offset": 0,
            "page_limit": 5,
            **scope,
        },
    )
    rows_cnt = run_query(
        pick_count_by_type_sql(),
        {"_event_levels": event_levels, "max_rows": 5},
    )
    rows_ctx = run_query(
        pick_event_context_sql(),
        {"_event_levels": event_levels, "max_rows": 5, **scope},
    )

    total_rows = len(rows_hist) + len(rows_cnt) + len(rows_ctx)
    bundle = _build_compact_bundle(rows_hist, rows_cnt, rows_ctx, hours=hours)
    return bundle, total_rows


# ── EXAONE 동기 호출 ──────────────────────────────────────────────────────────
def _call_exaone(query: str, bundle: str) -> tuple[str, int]:
    """EXAONE에 동기 POST 요청. (response_text, elapsed_ms) 반환."""
    with httpx.Client(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
        t0 = time.perf_counter()
        resp = client.post(
            "http://127.0.0.1:8081/v1/chat/completions",
            json={
                "model": "exaone-2.4b",
                "messages": [
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": f"{query}\n\n{bundle}"},
                ],
                "temperature": 0,
                "max_tokens": 400,
            },
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
    resp.raise_for_status()
    text = resp.json()["choices"][0]["message"]["content"].strip()
    return text, elapsed_ms


# ── 단일 번들 실행 ────────────────────────────────────────────────────────────
async def _run_one(
    client: httpx.AsyncClient,
    api_key: str | None,
    idx: int,
    hours: int,
    query: str,
    ts: str,
) -> dict:
    """번들 조회 → EXAONE 분석 → GPT-4o-mini 채점 → entry 반환."""
    scenario_id = f"DB-{ts}-{idx:02d}"
    print(f"\n[{scenario_id}] hours={hours}h 번들 조회 중...", flush=True)

    # 1. DB 번들
    try:
        bundle, total_rows = _fetch_bundle_compact_local(hours=hours)
    except Exception as exc:
        print(f"  DB 조회 실패: {exc}")
        raise

    preview = bundle.replace("\n", " ")[:80]
    print(f"  번들 미리보기: {preview}")
    print(f"  DB 행 수: {total_rows}", flush=True)

    # 2. EXAONE 분석
    try:
        response, elapsed_ms = _call_exaone(query, bundle)
    except httpx.ConnectError as exc:
        print(f"  EXAONE 연결 실패: {exc}")
        raise
    except Exception as exc:
        print(f"  EXAONE 오류: {exc}")
        raise

    print(f"  EXAONE elapsed={elapsed_ms}ms", flush=True)

    # 3. GPT-4o-mini 채점
    score: dict = {}
    if api_key:
        try:
            score = await _call_judge(client, api_key, "gpt-4o-mini", bundle, response, "realdb")
            dims = ["clarity", "urgency_accuracy", "actionability", "completeness", "korean_quality"]
            vals = [score.get(d, 3) for d in dims]
            score["overall"] = round(sum(vals) / len(vals), 1)
            score["judge_model"] = "gpt-4o-mini"
            overall = score["overall"]
            halluc = score.get("hallucination", False)
            flag = "RED" if halluc else ("WARN" if overall < 3.5 else "OK")
            print(f"  judge [{flag}] overall={overall} hallucination={halluc}", flush=True)
        except Exception as exc:
            print(f"  채점 오류 (응답은 저장됨): {exc}")
    else:
        print("  OpenAI 키 없음 — 채점 생략 (응답 저장)")

    entry = {
        "scenario_id": scenario_id,
        "type": "realdb",
        "bundle": bundle,
        "response": response,
        "model": "exaone",
        "keyword_pass": None,
        "gpt4o": score,
    }
    return entry


# ── 메인 ─────────────────────────────────────────────────────────────────────
async def main(args: argparse.Namespace) -> None:
    RESULTS_DIR.mkdir(exist_ok=True)

    # OpenAI 키 (채점 선택)
    api_key: str | None = None
    try:
        api_key = _load_api_key()
    except RuntimeError as exc:
        print(f"경고: {exc}\n채점 없이 응답만 저장합니다.")

    # hours 목록 결정
    if args.count > 1:
        hours_list = _HOURS_SEQUENCE[: args.count]
    else:
        hours_list = [args.hours]

    query = args.query
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    results: list[dict] = []

    # EXAONE은 serial=1이므로 judge AsyncClient만 공유, EXAONE 호출은 동기
    async with httpx.AsyncClient() as client:
        for i, hours in enumerate(hours_list):
            try:
                entry = await _run_one(client, api_key, i, hours, query, ts)
            except Exception:
                print(f"  번들 {i} 실패 — 건너뜀")
                continue

            results.append(entry)

            # dataset.jsonl 누적
            with open(DATASET_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    if not results:
        print("\n결과 없음 — eval 중단")
        return

    # 전체 결과 저장
    out_path = RESULTS_DIR / f"batch_db_eval_{ts}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n결과 저장: {out_path.name}")

    # 요약
    scored = [r for r in results if r.get("gpt4o") and "overall" in r["gpt4o"]]
    n = len(results)
    avg = sum(r["gpt4o"]["overall"] for r in scored) / len(scored) if scored else 0.0
    halluc = sum(1 for r in scored if r["gpt4o"].get("hallucination"))

    print(f"\n{'='*60}")
    print(f"[실 DB 배치 eval] 번들 {n}건")
    if scored:
        print(f"  overall 평균: {avg:.1f} / 5.0")
        print(f"  환각 감지: {halluc}건")
    total_ds = sum(1 for _ in open(DATASET_PATH) if _.strip()) if DATASET_PATH.exists() else 0
    print(f"  dataset.jsonl 누적: {total_ds}건")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="실 NMS DB 알람 번들 EXAONE 분석 + GPT-4o-mini 채점"
    )
    parser.add_argument(
        "--count",
        type=int,
        default=1,
        help="생성할 번들 수 (기본 1). count>1이면 hours=[1,6,24,48,72][:count] 사용",
    )
    parser.add_argument(
        "--hours",
        type=int,
        default=24,
        help="단일 실행 시 이력 윈도우 시간 (기본 24, --count 1일 때만 적용)",
    )
    parser.add_argument(
        "--query",
        default="현재 알람 상황 분석해줘",
        help="운영자 질의 텍스트 (기본: '현재 알람 상황 분석해줘')",
    )
    args = parser.parse_args()
    asyncio.run(main(args))
