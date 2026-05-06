"""Qwen2.5-1.5B vs EXAONE 2.4B 한국어 품질 검증 스크립트.

동일한 NMS 번들 + 질의를 두 모델에 전송해 응답을 비교한다.
실행: uv run python scripts/korean_quality_test.py
"""
import json
import subprocess
import sys
import time
from pathlib import Path

# ── 공통 NMS 번들 (실제 interpret.py 포맷 재현) ──────────────────────────────
BUNDLE = """[이력24h 2건] L1 장195 04-27 14:25 포트다운 | L2 장195 04-27 14:20 포트다운
[타입집계] L2_SW=5 L3_RTR=3 L2_AP=2
[미복구 3건] 407409 L1 04-27 14:25 포트다운 | 407410 L1 04-27 14:25 포트다운 | 407411 L1 04-27 14:25 포트다운"""

SYSTEM_PROMPT = "NMS 알람 해석 보조. DB 데이터 참고해 한국어로 간결히 답하라. 긴급=L1, 높음=L2. 관련 없으면 '조회 범위 밖'."

TEST_CASES = [
    ("종합 요약", "지난 24시간 NMS 알람 현황을 종합해서 요약해줘"),
    ("미복구 분석", "현재 미복구 알람 중 긴급한 건 어떤 상황이야?"),
    ("원인 추론", "포트 다운 알람이 여러 개 발생했는데 원인이 뭘까?"),
    ("조치 권고", "지금 상황에서 운영자가 먼저 확인해야 할 것은?"),
]

# ── 모델 설정 ─────────────────────────────────────────────────────────────────
MODELS = {
    "EXAONE 2.4B": {
        "path": "/home/bigeye/models/exaone/EXAONE-3.5-2.4B-Instruct-Q4_K_M.gguf",
        "port": 8091,
    },
    "Qwen2.5 1.5B": {
        "path": "/home/bigeye/models/qwen/Qwen2.5-1.5B-Instruct-Q4_K_M.gguf",
        "port": 8092,
    },
}

LLAMA_SERVER = "/home/bigeye/mjhan/NeMo/hive_proj/llama.cpp/build-sse42/bin/llama-server"


def start_server(model_name: str, cfg: dict) -> subprocess.Popen:
    cmd = [
        LLAMA_SERVER,
        "-m", cfg["path"],
        "--host", "127.0.0.1",
        "--port", str(cfg["port"]),
        "-ngl", "0",
        "-t", "20",
        "-c", "512",
        "--no-mmap",
        "-a", model_name.replace(" ", "-"),
    ]
    print(f"[서버 시작] {model_name} → port {cfg['port']}")
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # 서버 준비 대기
    import urllib.request
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{cfg['port']}/health", timeout=2)
            print(f"[서버 준비] {model_name}")
            return proc
        except Exception:
            time.sleep(2)
    raise RuntimeError(f"서버 시작 실패: {model_name}")


def call_llm(port: int, user_text: str) -> tuple[str, float]:
    import urllib.request
    payload = json.dumps({
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"{BUNDLE}\n\n[질문] {user_text}"},
        ],
        "max_tokens": 200,
        "temperature": 0.0,
    }).encode()

    t0 = time.perf_counter()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        body = json.loads(resp.read())
    elapsed = time.perf_counter() - t0
    return body["choices"][0]["message"]["content"], elapsed


def run_tests_for_model(model_name: str, port: int) -> dict[str, tuple[str, float]]:
    results = {}
    for case_name, query in TEST_CASES:
        print(f"  [{case_name}] 질의 중...", end="", flush=True)
        try:
            reply, elapsed = call_llm(port, query)
            print(f" {elapsed:.1f}s")
            results[case_name] = (reply, elapsed)
        except Exception as e:
            print(f" 실패: {e}")
            results[case_name] = (f"ERROR: {e}", 0.0)
    return results


def main():
    all_results: dict[str, dict] = {}

    for model_name, cfg in MODELS.items():
        print(f"\n{'='*60}")
        print(f"모델: {model_name}")
        print('='*60)
        proc = start_server(model_name, cfg)
        try:
            all_results[model_name] = run_tests_for_model(model_name, cfg["port"])
        finally:
            proc.terminate()
            proc.wait()
            print(f"[서버 종료] {model_name}")
            time.sleep(2)

    # ── 결과 출력 ─────────────────────────────────────────────────────────────
    print(f"\n\n{'='*60}")
    print("★ 품질 비교 결과")
    print('='*60)

    for case_name, query in TEST_CASES:
        print(f"\n▶ [{case_name}] 질의: {query}")
        print("-" * 50)
        for model_name in MODELS:
            reply, elapsed = all_results[model_name].get(case_name, ("N/A", 0))
            print(f"\n[{model_name}] ({elapsed:.1f}s)")
            print(reply)

    # ── 속도 요약 ─────────────────────────────────────────────────────────────
    print(f"\n\n{'='*60}")
    print("★ 응답 시간 요약")
    print('='*60)
    header = f"{'케이스':<12}" + "".join(f"{m:>20}" for m in MODELS)
    print(header)
    print("-" * (12 + 20 * len(MODELS)))
    for case_name, _ in TEST_CASES:
        row = f"{case_name:<12}"
        for model_name in MODELS:
            _, elapsed = all_results[model_name].get(case_name, ("", 0))
            row += f"{elapsed:>18.1f}s"
        print(row)

    # ── MD 저장 ───────────────────────────────────────────────────────────────
    out_path = Path(__file__).parent.parent / "docs" / "dev-steps" / "step-17c-korean-quality-test.md"
    with open(out_path, "w") as f:
        f.write("# Step 17c — Qwen2.5 1.5B vs EXAONE 2.4B 한국어 품질 검증\n\n")
        f.write(f"**날짜:** 2026-04-27  \n**번들:**\n```\n{BUNDLE}\n```\n\n---\n\n")
        for case_name, query in TEST_CASES:
            f.write(f"## {case_name}\n\n**질의:** {query}\n\n")
            for model_name in MODELS:
                reply, elapsed = all_results[model_name].get(case_name, ("N/A", 0))
                f.write(f"### {model_name} ({elapsed:.1f}s)\n\n{reply}\n\n")
            f.write("---\n\n")
    print(f"\n결과 저장: {out_path}")


if __name__ == "__main__":
    main()
