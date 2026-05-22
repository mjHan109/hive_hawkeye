"""OpenAI Fine-tuning API — gpt-4o-mini NMS 도메인 파인튜닝.

목적:
  EXAONE 파인튜닝 비교 기준선 확보.
  base gpt-4o-mini vs FT gpt-4o-mini를 동일 21개 eval 시나리오로 비교.

사용법:
  # 1. 학습 실행 (파일 업로드 → job 생성 → 완료 대기)
  python scripts/finetune/openai_finetune.py train

  # 2. 기존 job 상태 확인
  python scripts/finetune/openai_finetune.py status --job-id ftjob-xxxxx

  # 3. 파인튜닝 모델 ID 목록
  python scripts/finetune/openai_finetune.py list

  # 4. 완료된 모델로 eval 비교 (compare.py 방식)
  python scripts/finetune/openai_finetune.py eval --model ft:gpt-4o-mini-2024-07-18:org::xxxxx

환경변수:
  OPENAI_API_KEY  — 필수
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
RESULTS_DIR = REPO / "scripts/eval/results"
DATASET_PATH = RESULTS_DIR / "dataset.jsonl"
FT_STATE_PATH = Path(__file__).parent / "ft_state.json"

sys.path.insert(0, str(REPO / "scripts/eval"))
from judge import _load_api_key, _call_judge

BASE_URL = "https://api.openai.com/v1"
BASE_MODEL = "gpt-4o-mini-2024-07-18"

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


# ── 헬퍼 ──────────────────────────────────────────────────────────────────────

def _headers(api_key: str) -> dict:
    return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}


def _latest_chatml() -> Path:
    matches = sorted(RESULTS_DIR.glob("finetune_chatml_*.jsonl"))
    if not matches:
        print("학습 데이터 없음. 먼저 실행: python scripts/eval/finetune_prep.py")
        sys.exit(1)
    return matches[-1]


def _save_state(data: dict) -> None:
    FT_STATE_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2))


def _load_state() -> dict:
    if FT_STATE_PATH.exists():
        return json.loads(FT_STATE_PATH.read_text())
    return {}


# ── train ─────────────────────────────────────────────────────────────────────

def cmd_train(args: argparse.Namespace) -> None:
    api_key = _load_api_key()
    data_path = Path(args.data) if args.data else _latest_chatml()
    print(f"학습 데이터: {data_path.name} ({sum(1 for _ in data_path.open())}건)")

    # 1. 파일 업로드
    print("\n[1/3] OpenAI Files API 업로드 중...")
    with httpx.Client(timeout=120.0) as client:
        with data_path.open("rb") as f:
            r = client.post(
                f"{BASE_URL}/files",
                headers={"Authorization": f"Bearer {api_key}"},
                files={"file": (data_path.name, f, "application/jsonl")},
                data={"purpose": "fine-tune"},
            )
        r.raise_for_status()
        file_id = r.json()["id"]
        print(f"  → file_id: {file_id}")

        # 2. Fine-tuning job 생성
        print("\n[2/3] Fine-tuning job 생성 중...")
        r = client.post(
            f"{BASE_URL}/fine_tuning/jobs",
            headers=_headers(api_key),
            json={
                "training_file": file_id,
                "model": BASE_MODEL,
                "hyperparameters": {
                    "n_epochs": args.epochs,
                },
                "suffix": "nms-alarm",
            },
        )
        r.raise_for_status()
        job = r.json()
        job_id = job["id"]
        print(f"  → job_id: {job_id}")
        print(f"  → status: {job['status']}")

    state = {
        "file_id": file_id,
        "job_id": job_id,
        "base_model": BASE_MODEL,
        "created_at": datetime.now().isoformat(),
        "data_file": str(data_path),
        "ft_model": None,
    }
    _save_state(state)
    print(f"\n상태 저장: {FT_STATE_PATH}")

    if args.wait:
        _wait_for_completion(api_key, job_id, state)
    else:
        print(f"\n[3/3] 비동기 실행 중. 완료 확인:")
        print(f"  python scripts/finetune/openai_finetune.py status --job-id {job_id}")


def _wait_for_completion(api_key: str, job_id: str, state: dict) -> None:
    print("\n[3/3] 완료 대기 중 (10분~1시간 소요)...")
    with httpx.Client(timeout=30.0) as client:
        while True:
            r = client.get(
                f"{BASE_URL}/fine_tuning/jobs/{job_id}",
                headers=_headers(api_key),
            )
            r.raise_for_status()
            job = r.json()
            status = job["status"]
            ft_model = job.get("fine_tuned_model")
            print(f"  [{datetime.now().strftime('%H:%M:%S')}] status={status}", end="")
            if ft_model:
                print(f" | model={ft_model}")
            else:
                print()
            if status in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(30)

    if status == "succeeded" and ft_model:
        state["ft_model"] = ft_model
        state["completed_at"] = datetime.now().isoformat()
        _save_state(state)
        print(f"\n✅ 파인튜닝 완료: {ft_model}")
        print(f"\n다음 단계 — eval 비교:")
        print(f"  python scripts/finetune/openai_finetune.py eval --model {ft_model}")
    else:
        print(f"\n❌ 파인튜닝 실패: status={status}")
        sys.exit(1)


# ── status ────────────────────────────────────────────────────────────────────

def cmd_status(args: argparse.Namespace) -> None:
    api_key = _load_api_key()
    job_id = args.job_id or _load_state().get("job_id")
    if not job_id:
        print("job_id 없음. --job-id 또는 ft_state.json 확인")
        sys.exit(1)

    with httpx.Client(timeout=30.0) as client:
        r = client.get(
            f"{BASE_URL}/fine_tuning/jobs/{job_id}",
            headers=_headers(api_key),
        )
        r.raise_for_status()
        job = r.json()

    print(f"job_id:    {job['id']}")
    print(f"status:    {job['status']}")
    print(f"model:     {job.get('fine_tuned_model', '(미완료)')}")
    print(f"created:   {job.get('created_at')}")
    print(f"finished:  {job.get('finished_at', '-')}")

    if job.get("fine_tuned_model") and job["status"] == "succeeded":
        state = _load_state()
        state["ft_model"] = job["fine_tuned_model"]
        state["completed_at"] = datetime.now().isoformat()
        _save_state(state)
        print(f"\n파인튜닝 완료 모델 저장됨: {FT_STATE_PATH}")


# ── list ──────────────────────────────────────────────────────────────────────

def cmd_list(args: argparse.Namespace) -> None:
    api_key = _load_api_key()
    with httpx.Client(timeout=30.0) as client:
        r = client.get(f"{BASE_URL}/fine_tuning/jobs?limit=10", headers=_headers(api_key))
        r.raise_for_status()
        jobs = r.json().get("data", [])

    print(f"{'job_id':<30} {'status':<12} {'model'}")
    print("-" * 80)
    for j in jobs:
        ft = j.get("fine_tuned_model") or "-"
        print(f"{j['id']:<30} {j['status']:<12} {ft}")


# ── eval ──────────────────────────────────────────────────────────────────────

async def _eval_compare(api_key: str, ft_model: str) -> None:
    """base gpt-4o-mini vs FT 모델을 compare.py 방식으로 21개 시나리오 비교."""
    # 최근 eval 파일 (EXAONE 응답 포함) 로드
    eval_files = sorted(RESULTS_DIR.glob("eval_*.json"))
    eval_files = [f for f in eval_files if "_judged" not in f.name]
    eval_path = next(
        (f for f in reversed(eval_files)
         if len([x for x in json.loads(f.read_text()) if x.get("response")]) >= 20),
        eval_files[-1] if eval_files else None,
    )
    if not eval_path:
        print("eval 파일 없음. run_eval.py 먼저 실행하세요.")
        sys.exit(1)

    scenarios = [s for s in json.loads(eval_path.read_text()) if s.get("response")]
    print(f"비교 대상: {eval_path.name} ({len(scenarios)}개)")
    print(f"Base: {BASE_MODEL}  |  FT: {ft_model}\n")

    dims = ["clarity", "urgency_accuracy", "actionability", "completeness", "korean_quality"]
    rows = []

    async with httpx.AsyncClient(timeout=60.0) as client:
        for s in scenarios:
            sid = s["scenario_id"]
            bundle = s.get("bundle", "")
            query = s.get("query", "알람 분석해줘")
            stype = s.get("type", "")
            print(f"  [{sid}]", end=" ", flush=True)

            # base와 FT 모델 동시 응답 생성
            async def _gen(model: str) -> str:
                r = await client.post(
                    f"{BASE_URL}/chat/completions",
                    headers=_headers(api_key),
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": _SYSTEM_PROMPT},
                            {"role": "user", "content": f"{query}\n\n{bundle}"},
                        ],
                        "temperature": 0.3,
                        "max_tokens": 300,
                    },
                )
                r.raise_for_status()
                return r.json()["choices"][0]["message"]["content"]

            resp_base, resp_ft = await asyncio.gather(_gen(BASE_MODEL), _gen(ft_model))

            # 동시 채점
            score_base, score_ft = await asyncio.gather(
                _call_judge(client, api_key, "gpt-4o-mini", bundle, resp_base, stype),
                _call_judge(client, api_key, "gpt-4o-mini", bundle, resp_ft, stype),
            )
            for sc in (score_base, score_ft):
                sc["overall"] = round(sum(sc.get(d, 3) for d in dims) / len(dims), 1)

            diff = round(score_ft["overall"] - score_base["overall"], 1)
            winner = f"FT +{diff}" if diff > 0 else (f"base +{-diff}" if diff < 0 else "동일")
            print(f"base={score_base['overall']} vs FT={score_ft['overall']} → {winner}")

            rows.append({
                "scenario_id": sid, "type": stype,
                "base": {"response": resp_base, "score": score_base},
                "ft":   {"response": resp_ft,   "score": score_ft},
            })

            # dataset.jsonl 누적
            for model_key, resp, sc in [
                (BASE_MODEL, resp_base, score_base),
                (ft_model,   resp_ft,   score_ft),
            ]:
                entry = {
                    "scenario_id": sid, "type": stype,
                    "bundle": bundle, "response": resp,
                    "model": model_key, "keyword_pass": None, "gpt4o": sc,
                }
                with open(DATASET_PATH, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    # 요약
    base_avg = sum(r["base"]["score"]["overall"] for r in rows) / len(rows)
    ft_avg   = sum(r["ft"]["score"]["overall"]   for r in rows) / len(rows)
    print(f"\n{'='*60}")
    print(f"[비교 요약] {len(rows)}개 시나리오")
    print(f"  base {BASE_MODEL}: {base_avg:.2f}")
    print(f"  FT   {ft_model[:40]}...: {ft_avg:.2f}")
    print(f"  차이: {ft_avg - base_avg:+.2f}")

    print(f"\n  {'항목':<22} base   FT")
    for d in dims:
        b = sum(r["base"]["score"].get(d, 0) for r in rows) / len(rows)
        f_ = sum(r["ft"]["score"].get(d, 0) for r in rows) / len(rows)
        print(f"  {d:<22} {b:.2f}  {f_:.2f}  ({f_-b:+.2f})")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = RESULTS_DIR / f"ft_compare_{ts}.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2))
    print(f"\n결과 저장: {out.name}")
    total = sum(1 for _ in open(DATASET_PATH) if _.strip())
    print(f"dataset.jsonl 누적: {total}건")


def cmd_eval(args: argparse.Namespace) -> None:
    api_key = _load_api_key()
    ft_model = args.model or _load_state().get("ft_model")
    if not ft_model:
        print("ft_model 없음. --model 또는 ft_state.json 확인")
        sys.exit(1)
    asyncio.run(_eval_compare(api_key, ft_model))


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="OpenAI gpt-4o-mini 파인튜닝 + eval 비교")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_train = sub.add_parser("train", help="파인튜닝 학습 실행")
    p_train.add_argument("--data", default="", help="ChatML JSONL 경로 (생략 시 최근 파일)")
    p_train.add_argument("--epochs", type=int, default=3, help="학습 에폭 (기본 3)")
    p_train.add_argument("--wait", action="store_true", help="완료까지 대기")

    p_status = sub.add_parser("status", help="job 상태 확인")
    p_status.add_argument("--job-id", default="", dest="job_id")

    sub.add_parser("list", help="파인튜닝 job 목록")

    p_eval = sub.add_parser("eval", help="base vs FT 비교")
    p_eval.add_argument("--model", default="", help="ft: 모델 ID")

    args = parser.parse_args()
    {"train": cmd_train, "status": cmd_status, "list": cmd_list, "eval": cmd_eval}[args.cmd](args)
