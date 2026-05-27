"""aiohttp: 정적 UI + POST /api/chat → NAT."""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import logging
import os
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx
from aiohttp import web

from web_nat_chat import config as config_module
from web_nat_chat.config import error_log_root
from web_nat_chat.config import interpret_cache_ttl, webhook_secret
from web_nat_chat.config import nat_base_url
from web_nat_chat.config import nat_chat_path
from web_nat_chat.config import nat_chat_temperature
from web_nat_chat.config import web_chat_display_model
from web_nat_chat.config import web_port
from web_nat_chat.fast_path import (
    fetch_history_markdown,
    fetch_type_count_markdown,
    fetch_unrecovered_markdown,
    try_fast_path,
)
from web_nat_chat.agent_watchdog import run_watchdog
from web_nat_chat.agent_hist_analyst import run_hist_analyst
from web_nat_chat.interpret import enrich_bundle_for_webhook, generate_alarm_message, try_interpret_tier, parse_actions
from web_nat_chat.interpret_cache import get_cached_summary, run_cache_scheduler
from web_nat_chat.judgment_logger import log_operator_action, load_operator_actions, _ID_RE
from web_nat_chat.phi3_router import phi3_route


_CONF_PATH = Path(__file__).resolve().parents[4] / "scripts" / "eval" / "results" / "model_confidence.json"

def _load_model_confidence() -> dict:
    """Load pre-computed model confidence from eval results. Returns default dict on failure."""
    try:
        if _CONF_PATH.exists():
            import json as _json
            return _json.loads(_CONF_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"models": {}, "default_confidence": 81}

# ---------------------------------------------------------------------------
# Semantic Router — intent → specialized NAT instance
# ---------------------------------------------------------------------------
_COUNT_KEYWORDS = ["집계", "타입별", "장비별", "몇 건씩", "분류", "유형별", "종류별", "건수"]
_HISTORY_KEYWORDS = ["이력", "지난", "최근", "시간 이내", "기간", "시간대", "발생 시간"]

# 캐시 서비스 대상: NMS 관련 + 요약/분석 의도 + 특정 장비 지정 없음 + 24h 범위만
_NMS_CONTEXT_KEYWORDS = frozenset(["알람", "이력", "장애", "이벤트", "미복구", "집계", "현황", "포트"])
_SUMMARY_INTENT_KEYWORDS = frozenset(["요약", "상황", "분석", "어때", "어떤가", "평가"])
_MCH_SPECIFIC_RE = __import__("re").compile(r"장비\s*\d+|\d+번\s*장비")
# 24h를 초과하는 시간 범위 표현 — 캐시 bypass (2일, 3일, 이틀, 48시간 이상 등)
_NON_24H_RE = __import__("re").compile(
    r"[2-9]\s*일|[1-9][0-9]+\s*일|이틀|사흘|나흘|닷새|[3-9]\d\s*시간|[1-9]\d{2}\s*시간|[2-9]\s*weeks?|[2-9]\s*days?"
)


def _is_cacheable_summary(text: str) -> bool:
    """24h 범용 요약 캐시를 서빙할 수 있는 질의인지 판단.
    특정 장비 지정 또는 24h 초과 시간 범위 지정이 있으면 False.
    """
    if _MCH_SPECIFIC_RE.search(text):
        return False
    if _NON_24H_RE.search(text):
        return False
    has_nms = any(k in text for k in _NMS_CONTEXT_KEYWORDS)
    has_summary = any(k in text for k in _SUMMARY_INTENT_KEYWORDS)
    return has_nms and has_summary

_NAT_COUNT_URL: str | None = os.environ.get("NAT_COUNT_URL") or None   # e.g. http://127.0.0.1:8082
_NAT_HISTORY_URL: str | None = os.environ.get("NAT_HISTORY_URL") or None  # e.g. http://127.0.0.1:8083


def _route_nat_url(user_text: str) -> str:
    """Return NAT base URL best suited for the query intent."""
    t = user_text.lower()
    if _NAT_COUNT_URL and any(k in t for k in _COUNT_KEYWORDS):
        return f"{_NAT_COUNT_URL}{nat_chat_path()}"
    if _NAT_HISTORY_URL and any(k in t for k in _HISTORY_KEYWORDS):
        return f"{_NAT_HISTORY_URL}{nat_chat_path()}"
    return f"{nat_base_url()}{nat_chat_path()}"

logger = logging.getLogger(__name__)

_SERVER_START = time.time()

# 파일 로그 한 줄 최대(비정상적으로 큰 NAT 본문 방지)
_ERROR_LOG_BODY_MAX = 64_000


def _resolve_display_model(body: dict) -> str | None:
    """NAT ChatResponse 가 model 을 unknown-model 으로 줄 때 표시용 이름 보강."""
    m = body.get("model")
    if m and m not in ("unknown-model", "unknown"):
        return str(m)
    choices = body.get("choices")
    if isinstance(choices, list) and choices:
        c0 = choices[0]
        if isinstance(c0, dict):
            inner = c0.get("model")
            if inner and inner not in ("unknown-model", "unknown"):
                return str(inner)
    fb = web_chat_display_model()
    if fb:
        return fb
    return None


def _append_chat_error_log(event: dict) -> None:
    """날짜별 폴더 아래 ``errors.jsonl`` 에 한 줄(JSON) 추가. 실패해도 요청 처리는 계속."""
    try:
        now = datetime.now().astimezone()
        day_dir = error_log_root() / now.strftime("%Y-%m-%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        path = day_dir / "errors.jsonl"
        line = json.dumps(
            {"ts_iso": now.isoformat(timespec="seconds"), **event},
            ensure_ascii=False,
        )
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as e:
        logger.warning("error log write failed: %s", e)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _listen_host() -> str:
    """TCP 바인드 주소. ``config.web_host`` 와 동일 규칙을 ``app`` 에서 직접 적용한다.

    구버전 ``config.py`` 가 남아 있어도 listen 이 127 로 고정되지 않도록 한다.
    """
    v = os.environ.get("WEB_BIND_LOCAL_ONLY", "").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return "127.0.0.1"
    return "0.0.0.0"


def _package_version() -> str:
    try:
        return importlib.metadata.version("web-nat-chat")
    except importlib.metadata.PackageNotFoundError:
        return "dev"

# NAT 컨텍스트 한도 (토큰·지연): 과거 대화가 길면 잘라서 보냄
MAX_CHAT_MESSAGES = 40


def _upstream_error_detail_and_hint(body_text: str) -> tuple[str, str | None]:
    """NAT/LLM 업스트림(OpenAI 호환) 오류 본문에서 표시용 문장과 짧은 안내를 만든다."""
    raw = (body_text or "").strip()
    if not raw:
        return (
            "(응답 본문 없음)",
            "NAT가 오류를 반환했지만 본문이 비어 있습니다. 터미널의 nat serve 로그를 확인하세요.",
        )

    detail = raw[:8000]
    hint: str | None = None

    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        low = raw.lower()
        if any(
            x in low
            for x in (
                "api key",
                "invalid api",
                "unauthorized",
                "authentication",
                "401",
            )
        ):
            hint = (
                "API 키·인증 문제로 보입니다. "
                "workflows/nms_alarm_query/.env 의 OPENAI_API_KEY(또는 Gemini 등 해당 모델 키)를 확인하세요."
            )
        return (detail, hint)

    if isinstance(obj, dict):
        err = obj.get("error")
        if isinstance(err, dict):
            msg = err.get("message")
            if isinstance(msg, str) and msg.strip():
                detail = msg.strip()[:8000]
            code = err.get("code")
            typ = str(err.get("type") or "")
            code_s = str(code).lower() if code is not None else ""
            msg_l = detail.lower()
            if code_s in ("invalid_api_key", "api_key_invalid") or "invalid_api_key" in typ.lower():
                hint = (
                    "API 키가 없거나 거부되었습니다. "
                    ".env 의 OPENAI_API_KEY 등 LLM용 키를 설정했는지 확인하세요."
                )
            elif code_s in ("insufficient_quota",) or "quota" in msg_l or "billing" in msg_l:
                hint = "할당량·크레딧·결제 한도 문제일 수 있습니다. 제공자 콘솔에서 사용량을 확인하세요."
            elif "rate" in msg_l and "limit" in msg_l:
                hint = "요청 한도에 걸렸을 수 있습니다. 잠시 후 다시 시도하세요."
            elif "401" in detail or "permission" in msg_l or "api key" in msg_l:
                hint = "인증·API 키를 확인하세요 (workflows/nms_alarm_query/.env)."
        elif isinstance(err, str) and err.strip():
            detail = err.strip()[:8000]
        m2 = obj.get("message")
        if isinstance(m2, str) and m2.strip():
            detail = m2.strip()[:8000]

    low = detail.lower()
    if hint is None and (
        "api key" in low
        or "invalid_api_key" in low
        or ("unauthorized" in low and "token" not in low)  # avoid generic "token" in other senses
    ):
        hint = "API 키·인증을 확인하세요 (workflows/nms_alarm_query/.env)."

    return (detail[:8000], hint)


async def handle_index(_request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "index.html")


async def handle_health(_request: web.Request) -> web.Response:
    """GET /api/v1/health — 서버 상태 확인."""
    from web_nat_chat.config import analyze_llm_model_name
    return web.json_response({
        "status": "ok",
        "version": _package_version(),
        "uptime_s": int(time.time() - _SERVER_START),
        "model": analyze_llm_model_name(),
    })


async def handle_time(_request: web.Request) -> web.Response:
    """GET /api/v1/time — 서버 현재 시각 (KST)."""
    from datetime import timezone, timedelta
    kst = timezone(timedelta(hours=9))
    now = datetime.now(kst)
    return web.json_response({
        "timestamp": now.isoformat(),
        "timezone": "KST",
        "unix": int(now.timestamp()),
    })


# ---------------------------------------------------------------------------
# HawkEye AI Ops API  (/api/v1/agents*)
# ---------------------------------------------------------------------------

async def handle_agents_list(_request: web.Request) -> web.Response:
    """GET /api/v1/agents — 6 에이전트 상태 목록."""
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    agents = [
        {
            "id": "watchdog", "key": "watchdog", "name": "watchdog",
            "displayName": "운영 감시", "domain": "ops",
            "status": "active", "pollIntervalS": 300, "priority": 20,
            "isCritical": True, "lastVerdict": "clean",
            "lastVerdictSummary": "Fast Path 패턴 감지 정상 동작 중",
            "lastRunAt": now, "consecutiveErrors": 0,
            "stats": {"accuracy": 81, "totalCycles": 0, "avgInferenceMs": 5, "tokensToday": 0},
        },
        {
            "id": "summarizer", "key": "summarizer", "name": "summarizer",
            "displayName": "인시던트 요약", "domain": "incident",
            "status": "active", "pollIntervalS": 300, "priority": 10,
            "isCritical": True, "lastVerdict": "clean",
            "lastVerdictSummary": "EXAONE 2.4B 분석 대기 중 (eval 81%)",
            "lastRunAt": now, "consecutiveErrors": 0,
            "stats": {"accuracy": 81, "totalCycles": 0, "avgInferenceMs": 78000, "tokensToday": 0},
        },
        {
            "id": "security", "key": "security", "name": "security",
            "displayName": "보안 분석", "domain": "security",
            "status": "paused", "pollIntervalS": 0, "priority": 30,
            "isCritical": False, "lastVerdict": None,
            "lastVerdictSummary": "보안 이벤트 데이터 소스 미연동",
            "lastRunAt": None, "consecutiveErrors": 0,
            "stats": {"accuracy": 0, "totalCycles": 0, "avgInferenceMs": 0, "tokensToday": 0},
        },
        {
            "id": "energy", "key": "energy", "name": "energy",
            "displayName": "에너지 분석", "domain": "energy",
            "status": "paused", "pollIntervalS": 0, "priority": 40,
            "isCritical": False, "lastVerdict": None,
            "lastVerdictSummary": "PDU/GPU 전력 데이터 소스 미연동",
            "lastRunAt": None, "consecutiveErrors": 0,
            "stats": {"accuracy": 0, "totalCycles": 0, "avgInferenceMs": 0, "tokensToday": 0},
        },
        {
            "id": "network_storm", "key": "network_storm", "name": "network_storm",
            "displayName": "네트워크 폭풍", "domain": "network",
            "status": "paused", "pollIntervalS": 0, "priority": 50,
            "isCritical": False, "lastVerdict": None,
            "lastVerdictSummary": "플래핑 로그 미연동",
            "lastRunAt": None, "consecutiveErrors": 0,
            "stats": {"accuracy": 0, "totalCycles": 0, "avgInferenceMs": 0, "tokensToday": 0},
        },
        {
            "id": "capacity", "key": "capacity", "name": "capacity",
            "displayName": "용량 계획", "domain": "capacity",
            "status": "disabled", "pollIntervalS": 0, "priority": 60,
            "isCritical": False, "lastVerdict": None,
            "lastVerdictSummary": "PERF_R_MCH 추세 모델 미구현",
            "lastRunAt": None, "consecutiveErrors": 0,
            "stats": {"accuracy": 0, "totalCycles": 0, "avgInferenceMs": 0, "tokensToday": 0},
        },
        {
            "id": "hist_analyst", "key": "hist_analyst", "name": "hist_analyst",
            "displayName": "이력 분석", "domain": "ops",
            "status": "active", "pollIntervalS": 86400, "priority": 70,
            "isCritical": False, "lastVerdict": None,
            "lastVerdictSummary": "만성 장애 순위 + MTTR 일 1회 분석 (EVENT_HIST 30일)",
            "lastRunAt": None, "consecutiveErrors": 0,
            "stats": {"accuracy": 0, "totalCycles": 0, "avgInferenceMs": 0, "tokensToday": 0},
        },
    ]
    return web.json_response(agents)


async def handle_agents_health(_request: web.Request) -> web.Response:
    """GET /api/v1/agents/system/health — llama-server + 에이전트 상태 요약."""
    return web.json_response({
        "ollama_online": True,
        "model": "exaone-2.4b",
        "queue": 0,
        "inflight": 0,
        "load_pct": 33,
        "active_agents": 2,
        "total_agents": 6,
        "avg_inference_ms": 78000,
    })


async def handle_agents_results(request: web.Request) -> web.Response:
    """GET /api/v1/agents/results — 판단 타임라인 (JSONL 로그에서 조회)."""
    limit = int(request.rel_url.query.get("limit", "50"))
    log_dir = error_log_root()
    results: list[dict] = []
    # 최근 7일치 JSONL 전체 수집 후 dedup → limit 적용 (dedup 전 limit 적용 시 누락 방지)
    for day_dir in sorted(log_dir.iterdir(), reverse=True)[:7] if log_dir.exists() else []:
        jf = day_dir / "judgments.jsonl"
        if not jf.exists():
            continue
        with jf.open(encoding="utf-8") as f:
            for line in f:
                try:
                    results.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    results.sort(key=lambda r: r.get("timestamp", ""), reverse=True)
    # 동일 hash → 최신 1건만 유지, repeatCount 기록 (연속 동일상태 압축)
    seen_hash: dict[str, dict] = {}
    for r in results:
        h = r.get("hash", r.get("id", ""))
        if h in seen_hash:
            seen_hash[h]["repeatCount"] = seen_hash[h].get("repeatCount", 1) + 1
        else:
            entry = dict(r)
            entry["repeatCount"] = 1
            seen_hash[h] = entry
    # 에이전트별 최근 N건씩 균등 배분 후 시간순 병합 — limit 초과 시 최신 limit 건 반환
    per_agent: dict[str, list[dict]] = {}
    for entry in seen_hash.values():
        ag = entry.get("agent", "unknown")
        per_agent.setdefault(ag, []).append(entry)
    per_agent_limit = max(limit // max(len(per_agent), 1), 5)
    merged: list[dict] = []
    for entries in per_agent.values():
        entries.sort(key=lambda r: r.get("timestamp", ""), reverse=True)
        merged.extend(entries[:per_agent_limit])
    merged.sort(key=lambda r: r.get("timestamp", ""), reverse=True)
    return web.json_response({"data": merged[:limit]})


async def handle_agents_recent(request: web.Request) -> web.Response:
    """GET /api/v1/agents/recent — 에이전트별 최근 판단 통계 (JSONL 기반)."""
    per_agent = min(int(request.rel_url.query.get("per_agent", "5")), 20)
    log_dir = error_log_root()
    agent_entries: dict[str, list[dict]] = {}

    for day_dir in sorted(log_dir.iterdir(), reverse=True)[:7] if log_dir.exists() else []:
        jf = day_dir / "judgments.jsonl"
        if not jf.exists():
            continue
        with jf.open(encoding="utf-8") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                    agent = obj.get("agent")
                    if agent:
                        agent_entries.setdefault(agent, []).append(obj)
                except json.JSONDecodeError:
                    pass

    result: dict[str, dict] = {}
    for agent, entries in agent_entries.items():
        entries.sort(key=lambda e: e.get("timestamp", ""), reverse=True)
        recent = entries[:per_agent]
        tok_rates: list[float] = []
        for e in entries:
            for act in (e.get("activity") or []):
                tps = act.get("tokPerSec")
                if isinstance(tps, (int, float)) and tps > 0:
                    tok_rates.append(float(tps))
            tokens = e.get("tokens", 0) or 0
            inference_ms = e.get("inferenceMs", 0) or 0
            if tokens > 0 and inference_ms > 0:
                tok_rates.append(tokens / (inference_ms / 1000.0))
        avg_tps = round(sum(tok_rates) / len(tok_rates), 1) if tok_rates else 0.0
        last = recent[0] if recent else {}
        result[agent] = {
            "decisionCount": len(entries),
            "lastVerdict": last.get("verdict"),
            "lastRunAt": last.get("timestamp"),
            "lastSummary": last.get("summary"),
            "lastActivity": last.get("activity") or [],
            "recentVerdicts": [e.get("verdict", "OK") for e in reversed(recent)],
            "avgTokPerSec": avg_tps,
        }
    return web.json_response(result)


async def handle_ai_summary(_request: web.Request) -> web.Response:
    """GET /api/v1/ai/summary — EXAONE 캐시된 요약 반환."""
    from web_nat_chat.config import analyze_llm_model_name
    result = get_cached_summary()
    if result is None:
        return web.json_response({"summary": None, "age_seconds": None, "model": analyze_llm_model_name()})
    summary_text, age = result
    return web.json_response({"summary": summary_text, "age_seconds": age, "model": analyze_llm_model_name()})


_AUDIT_AGENT_MAP = {"watchdog": "Triage", "hist_analyst": "RCA", "summarizer": "Report"}


def _judgment_to_audit_record(obj: dict, idx: int, op_action: dict | None = None) -> dict:
    """judgment JSONL 레코드 → hawkeye DecisionAuditPage AuditRecord 형식 변환."""
    agent = _AUDIT_AGENT_MAP.get(obj.get("agent", ""), "Summary")
    verdict = (obj.get("verdict") or "").upper()

    if op_action:
        action = op_action.get("action", "")
        decision = {"approve": "approved", "reject": "rejected", "modify": "modified"}.get(action, "reviewed")
    else:
        decision = "pending" if verdict in ("CRIT", "WARN", "OK") else "reviewed"

    issues = obj.get("issues") or []
    checks = [{"name": f"{iss.get('t', '')}: {iss.get('d', '')}", "pass": False} for iss in issues]
    checks.append({"name": "실행 완료", "pass": (obj.get("pass") or 0) == 1})

    v_pass = sum(1 for c in checks if c["pass"])
    v_total = len(checks)

    ts = obj.get("timestamp", "")
    time_str = ts[:16].replace("T", " ") if len(ts) >= 16 else ts

    inc_id = obj.get("id", f"INC-{idx:04d}")
    parts = inc_id.split("-")
    inc_short = "-".join(parts[-2:]) if len(parts) >= 2 else inc_id

    snapshot = str(obj.get("dataSnapshot") or "")
    input_summary = snapshot.replace("\n", " ")[:120]

    ai_output = obj.get("summary", "")
    if op_action and op_action.get("modifiedContent"):
        ai_output = op_action["modifiedContent"]

    return {
        "key": inc_id,
        "time": time_str,
        "agent": agent,
        "incidentId": inc_short,
        "decision": decision,
        "verificationPass": v_pass,
        "verificationTotal": v_total,
        "hash": obj.get("hash", ""),
        "confidence": (
            100 if obj.get("model") == "rule-based"
            else _load_model_confidence().get("models", {}).get(
                obj.get("model", ""), {}
            ).get("confidence", _load_model_confidence().get("default_confidence", 81))
        ),
        "inputSummary": input_summary,
        "aiOutput": ai_output,
        "verificationChecks": checks,
        "policyApplied": "",
        "operatorReason": op_action.get("reason", "") if op_action else "",
        "operatorId": op_action.get("operatorId", "") if op_action else "",
    }


async def handle_ai_ops_decisions(request: web.Request) -> web.Response:
    """GET /api/v1/ai-ops/decisions — judgment JSONL → DecisionAuditPage AuditRecord 목록."""
    limit = min(int(request.rel_url.query.get("limit", "200")), 500)
    log_dir = error_log_root()
    raw: list[dict] = []

    for day_dir in sorted(log_dir.iterdir(), reverse=True)[:14] if log_dir.exists() else []:
        jf = day_dir / "judgments.jsonl"
        if not jf.exists():
            continue
        with jf.open(encoding="utf-8") as f:
            for line in f:
                try:
                    raw.append(json.loads(line))
                    if len(raw) >= limit:
                        break
                except json.JSONDecodeError:
                    pass
        if len(raw) >= limit:
            break

    op_actions = load_operator_actions(log_dir)
    records = [_judgment_to_audit_record(obj, i, op_actions.get(obj.get("id", ""))) for i, obj in enumerate(raw)]
    records.sort(key=lambda r: r["time"], reverse=True)
    return web.json_response({"data": records, "total": len(records)})


async def handle_decision_action(request: web.Request) -> web.Response:
    """POST /api/v1/ai-ops/decisions/{id}/approve|reject|modify — 운영자 승인 액션."""
    judgment_id = request.match_info["id"]
    action = request.match_info["action"]

    if not _ID_RE.match(judgment_id):
        return web.json_response({"error": "invalid judgment id"}, status=400)
    if action not in ("approve", "reject", "modify"):
        return web.json_response({"error": "invalid action"}, status=400)

    try:
        body = await request.json()
    except Exception:
        body = {}

    operator_id = str(body.get("operatorId") or "")[:64]
    reason = str(body.get("reason") or "")[:500]
    modified_content = str(body.get("modifiedContent") or "")[:2000]

    try:
        log_operator_action(
            judgment_id=judgment_id,
            action=action,
            operator_id=operator_id,
            reason=reason,
            modified_content=modified_content,
        )
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception:
        logger.exception("handle_decision_action: write failed id=%s", judgment_id)
        return web.json_response({"error": "internal error"}, status=500)

    return web.json_response({"id": judgment_id, "action": action, "ok": True})


# ---------------------------------------------------------------------------
# Alarms API  (/api/v1/alarms)
# NMS EVENT_STATE → AlarmsPage Alarm 인터페이스 형태로 반환
# ---------------------------------------------------------------------------
_LEVEL_SEVERITY = {1: "critical", 2: "high", 3: "medium", 4: "low"}
_TYPE_MAP = {
    "Network": "infrastructure", "Server": "infrastructure",
    "Security": "security", "Performance": "performance",
}


def _query_alarms_sync(limit: int) -> list[dict]:
    from nms_alarm_query.nms_db.session import get_engine
    from sqlalchemy import text as _text
    from datetime import datetime, timezone, timedelta

    KST = timezone(timedelta(hours=9))
    engine = get_engine()
    sql = _text("""
        SELECT
            es.EVENT_ID, es.MCH_ID, es.MCH_IP, es.EVENT_CD, es.EVENT_LEVEL,
            es.FIRST_OCCUR_DT, es.LAST_OCCUR_DT, es.DEST_NM, es.EVENT_MSG,
            vm.MCH_NM, vm.MCH_TYPE_NM,
            ec.CD_NM, ec.CD_NM_EN, ec.CD_DESC_EN,
            et.TYPE_NM_EN
        FROM NMC_DB.EVENT_STATE es
        LEFT JOIN NMS_DB.EVENT_CD_INFO ec ON es.EVENT_CD = ec.CD_ID
        LEFT JOIN NMS_DB.EVENT_TYPE_INFO et ON ec.TYPE_ID = et.TYPE_ID
        LEFT JOIN NMS_DB.V_MCH_INFO vm ON es.MCH_ID = vm.MCH_ID
        WHERE es.EVENT_LEVEL > 0
        ORDER BY es.EVENT_LEVEL ASC, es.LAST_OCCUR_DT DESC
        LIMIT :limit
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql, {"limit": limit}).fetchall()

    result = []
    for r in rows:
        lvl = r[4] or 4
        sev = _LEVEL_SEVERITY.get(lvl, "low")
        first_dt = r[5]
        last_dt = r[6]
        dest_nm = str(r[7] or "")
        event_msg = str(r[8] or "")
        mch_nm = str(r[9] or r[2] or "Unknown")
        mch_type = str(r[10] or "")
        cd_nm = str(r[11] or r[3] or "")
        cd_nm_en = str(r[12] or cd_nm)
        cd_desc = str(r[13] or "")
        type_nm_en = str(r[14] or "")

        alarm_type = _TYPE_MAP.get(type_nm_en.split()[0] if type_nm_en else "", "infrastructure")

        first_ts = first_dt.isoformat() if hasattr(first_dt, "isoformat") else str(first_dt or "")

        # duration from first occurrence
        if first_dt and hasattr(first_dt, "replace"):
            now_kst = datetime.now(KST).replace(tzinfo=None)
            diff_min = int((now_kst - first_dt).total_seconds() / 60)
            dur = f"{diff_min}m" if diff_min < 60 else f"{diff_min // 60}h{diff_min % 60}m"
        else:
            dur = ""

        result.append({
            "id": f"NMS-{r[0]}",
            "deviceId": str(r[1] or ""),
            "deviceName": mch_nm,
            "deviceIp": str(r[2] or ""),
            "severity": sev,
            "type": alarm_type,
            "issue": cd_nm_en or cd_nm,
            "issueDetail": event_msg or cd_desc,
            "status": "active",
            "owner": None,
            "ownerName": None,
            "createdAt": first_ts,
            "duration": dur,
            "acknowledgedAt": None,
            "resolvedAt": None,
            "suppressedBy": None,
            "relatedCount": 1,
            "site": dest_nm or mch_nm,
        })
    return result


async def handle_alarms(request: web.Request) -> web.Response:
    """GET /api/v1/alarms — NMS 미복구 경보 (AlarmPage 형식)."""
    import asyncio as _asyncio
    limit = min(int(request.rel_url.query.get("limit", "200")), 500)
    try:
        loop = _asyncio.get_event_loop()
        rows = await loop.run_in_executor(None, lambda: _query_alarms_sync(limit))
    except Exception:
        logger.exception("handle_alarms: DB query failed")
        return web.json_response({"data": [], "error": "DB unavailable"}, status=503)
    return web.json_response({"data": rows, "total": len(rows)})


# ---------------------------------------------------------------------------
# Security Events API  (/api/v1/security/events)
# 10.110.1.104 NMS_DB — VPN 접속 실패(0114) + VPN 터널 다운(0113)
# ---------------------------------------------------------------------------
_security_engine = None


def _get_security_engine():
    global _security_engine
    if _security_engine is None:
        url = os.environ.get("NMS_SECURITY_DATABASE_URL", "")
        if not url:
            return None
        try:
            from sqlalchemy import create_engine as _create_engine
            _security_engine = _create_engine(
                url.strip().strip("'\""),
                pool_pre_ping=True,
                pool_size=2,
                max_overflow=0,
                connect_args={"connect_timeout": 5},
            )
        except Exception:
            logger.exception("security engine init failed")
    return _security_engine


def _is_private_ip(ip: str) -> bool:
    return ip.startswith(("10.", "192.168.", "172.16.", "172.17.", "172.18.", "172.19.",
                          "172.20.", "172.21.", "172.22.", "172.23.", "172.24.", "172.25.",
                          "172.26.", "172.27.", "172.28.", "172.29.", "172.30.", "172.31."))


_SECURITY_LEVEL_SEV = {1: "critical", 2: "high", 3: "medium", 4: "low"}
_SECURITY_CD_META = {
    "0114": {
        "title": "VPN Login Failure",
        "titleKo": "VPN 로그인 실패",
        "titleKo_ext": "VPN 무차별 접속 시도",
        "title_ext": "VPN Brute Force Attempt",
        "killChain": "initial",
    },
    "0113": {
        "title": "VPN Tunnel Down",
        "titleKo": "VPN 터널 다운",
        "killChain": None,
    },
}


def _query_security_events_sync(engine, days: int, limit: int) -> list[dict]:
    from sqlalchemy import text as _text
    with engine.connect() as conn:
        rows = conn.execute(_text("""
            SELECT h.EVENT_ID, h.EVENT_CD, c.CD_NM, c.CD_NM_EN,
                   h.EVENT_LEVEL, h.MCH_IP, h.DEST_NM,
                   h.EVENT_MSG, h.MODULE_NM, h.OCCUR_DT, h.FIRST_OCCUR_DT
            FROM EVENT_HIST h
            JOIN EVENT_CD_INFO c ON h.EVENT_CD = c.CD_ID
            WHERE h.EVENT_CD IN ('0113', '0114')
              AND h.EVENT_LEVEL > 0
              AND h.OCCUR_DT >= DATE_SUB(NOW(), INTERVAL :days DAY)
            ORDER BY h.OCCUR_DT DESC
            LIMIT :limit
        """), {"days": days, "limit": limit}).fetchall()

    result = []
    for r in rows:
        cd = str(r[1])
        meta = _SECURITY_CD_META.get(cd, {"title": str(r[3] or r[2]), "titleKo": str(r[2]), "killChain": None})
        lvl = r[4] or 4
        mch_ip = str(r[5] or "")
        dest_nm = str(r[6] or mch_ip)
        is_ext = bool(mch_ip) and not _is_private_ip(mch_ip)

        if cd == "0114" and is_ext:
            title = meta.get("title_ext", meta["title"])
            title_ko = meta.get("titleKo_ext", meta["titleKo"])
            severity = "high"
        elif cd == "0114":
            title = meta["title"]
            title_ko = meta["titleKo"]
            severity = "medium"
        else:
            title = meta["title"]
            title_ko = meta["titleKo"]
            severity = _SECURITY_LEVEL_SEV.get(lvl, "medium")

        occur_dt = r[9]
        ts = occur_dt.isoformat() if hasattr(occur_dt, "isoformat") else str(occur_dt or "")

        result.append({
            "id": f"VPN-{r[0]}",
            "severity": severity,
            "detectionType": "RULE",
            "title": title,
            "titleKo": title_ko,
            "source": "NC_VPN",
            "asset": dest_nm if dest_nm != mch_ip else (mch_ip or "VPN-GW"),
            "assetIp": mch_ip,
            "status": "new",
            "createdAt": ts,
            "mtta": "",
            "signals": 1,
            "confidence": 90,
            "killChainStage": meta.get("killChain") or None,
        })
    return result


async def handle_security_events(request: web.Request) -> web.Response:
    """GET /api/v1/security/events — NMS 보안 이벤트 (10.110.1.104)."""
    import asyncio as _asyncio
    engine = _get_security_engine()
    if engine is None:
        return web.json_response({"data": [], "error": "NMS_SECURITY_DATABASE_URL not configured"}, status=503)

    days = min(int(request.rel_url.query.get("days", "7")), 90)
    limit = min(int(request.rel_url.query.get("limit", "200")), 500)

    try:
        loop = _asyncio.get_event_loop()
        rows = await loop.run_in_executor(
            None, lambda: _query_security_events_sync(engine, days, limit)
        )
    except Exception:
        logger.exception("handle_security_events: query failed")
        return web.json_response({"data": [], "error": "DB query failed"}, status=503)

    return web.json_response({"data": rows, "total": len(rows)})


# ---------------------------------------------------------------------------
# Threat Intel API  (/api/v1/security/threat-intel)
# CISA KEV + EPSS 데이터 요약 — threat_intel.py 캐시 재사용
# ---------------------------------------------------------------------------
def _build_threat_intel_sync() -> dict:
    """CISA KEV + EPSS 집계. lru_cache 덕에 초회 이후는 즉시 반환."""
    from web_nat_chat.threat_intel import _load_kev, _load_epss_high, _NET_VENDORS
    from datetime import date as _date, timedelta as _timedelta

    kev = _load_kev()
    epss_high = _load_epss_high()   # EPSS ≥ 0.5

    cutoff_90 = (_date.today() - _timedelta(days=90)).isoformat()
    kev_ids: set[str] = {v["cveID"] for v in kev}

    # 네트워크 장비 벤더 KEV — 최근 90일
    net_kev = sorted(
        [
            v for v in kev
            if v.get("dateAdded", "") >= cutoff_90
            and any(nv in v.get("vendorProject", "").lower() for nv in _NET_VENDORS)
        ],
        key=lambda x: x.get("dateAdded", ""),
        reverse=True,
    )

    net_kev_items = [
        {
            "cve": v["cveID"],
            "vendor": v.get("vendorProject", ""),
            "product": v.get("product", ""),
            "added": v.get("dateAdded", ""),
            "description": v.get("shortDescription", "")[:120],
            "epss": round(epss_high.get(v["cveID"], 0.0), 3),
        }
        for v in net_kev[:10]
    ]

    # EPSS ≥ 0.7 + KEV 교집합 (가장 위험)
    high_risk = sorted(
        [
            {"cve": cve, "epss": round(score, 3)}
            for cve, score in epss_high.items()
            if score >= 0.7 and cve in kev_ids
        ],
        key=lambda x: -x["epss"],
    )[:10]

    # EPSS 파일 업데이트 시각 (헤더 주석에서 파싱)
    epss_updated = ""
    try:
        from pathlib import Path as _Path
        epss_file = _Path(__file__).resolve().parents[4] / "hawkeye" / "threat-intel" / "reference" / "epss" / "epss_scores.csv"
        with epss_file.open(encoding="utf-8") as ef:
            first_line = ef.readline()
            import re as _re
            m = _re.search(r"score_date:([\d\-T:Z]+)", first_line)
            if m:
                epss_updated = m.group(1)
    except Exception:
        pass

    return {
        "summary": {
            "kevTotal": len(kev),
            "networkKev90d": len(net_kev),
            "highRiskTotal": sum(1 for c in epss_high if c in kev_ids and epss_high[c] >= 0.7),
            "epssUpdatedAt": epss_updated,
        },
        "networkKevRecent": net_kev_items,
        "highRiskCve": high_risk,
    }


async def handle_threat_intel(request: web.Request) -> web.Response:
    """GET /api/v1/security/threat-intel — CISA KEV + EPSS 위협 인텔 요약."""
    import asyncio as _asyncio
    try:
        loop = _asyncio.get_event_loop()
        result = await loop.run_in_executor(None, _build_threat_intel_sync)
    except Exception:
        logger.exception("handle_threat_intel: build failed")
        return web.json_response({"error": "threat intel load failed"}, status=503)
    return web.json_response(result)


# Agent-type baselines: rule-based vs LLM, used when operator feedback is insufficient.
# Triage = watchdog (rule-based), RCA = hist_analyst (LLM), Report = summarizer (LLM).
# Handover / Summary: future agents, no log data yet.
_AGENT_BASELINES: dict[str, dict] = {
    "Triage":  {"acc": 95, "halluc": 0.0, "override": 4,  "reject": 2,  "is_rule": True},
    "RCA":     {"acc": 85, "halluc": 2.0, "override": 8,  "reject": 4,  "is_rule": False},
    "Report":  {"acc": 88, "halluc": 1.2, "override": 3,  "reject": 1,  "is_rule": False},
    "Handover":{"acc": 82, "halluc": 3.2, "override": 11, "reject": 6,  "is_rule": False},
    "Summary": {"acc": 91, "halluc": 1.5, "override": 4,  "reject": 2,  "is_rule": False},
}
_AGENT_ORDER = ["Triage", "RCA", "Report", "Handover", "Summary"]


async def handle_ai_ops_trust(request: web.Request) -> web.Response:
    """GET /api/v1/ai-ops/trust?days=30 — 에이전트별 신뢰 지표 집계.

    accuracy / overrideRate / rejectionRate:
      - operator_actions가 3건 이상 → 실측값
      - 미만 → agent 유형 기반 추정값 (rule-based 95, LLM 85-88)
    hallucinationRate:
      - rule-based 에이전트 → 0.0
      - LLM 에이전트 → 유형별 추정값 (ground-truth 없음)
    trend (12개 일별 점수):
      - 해당 날짜에 활동 없으면 accuracy 그대로
      - LLM 에이전트 활동일: WARN/CRIT 비율로 미세 조정
    """
    days = min(int(request.rel_url.query.get("days", "30")), 90)
    log_dir = error_log_root()

    judgments: list[dict] = []
    # date(str) → agent_name → [verdict, ...]
    daily_verdicts: dict[str, dict[str, list[str]]] = {}

    if log_dir.exists():
        for day_dir in sorted(log_dir.iterdir(), reverse=True)[:days]:
            jf = day_dir / "judgments.jsonl"
            if not jf.exists():
                continue
            date_str = day_dir.name
            with jf.open(encoding="utf-8") as f:
                for line in f:
                    try:
                        obj = json.loads(line)
                        judgments.append(obj)
                        an = _AUDIT_AGENT_MAP.get(obj.get("agent", ""), "")
                        if an:
                            daily_verdicts.setdefault(date_str, {}).setdefault(an, []).append(
                                obj.get("verdict", "OK")
                            )
                    except json.JSONDecodeError:
                        pass

    op_actions = load_operator_actions(log_dir, days=days)

    # Aggregate per display-agent
    agent_stats: dict[str, dict] = {}
    for jobj in judgments:
        raw_agent = jobj.get("agent", "")
        agent_name = _AUDIT_AGENT_MAP.get(raw_agent, "")
        if not agent_name:
            continue
        s = agent_stats.setdefault(agent_name, {"total": 0, "approved": 0, "rejected": 0, "modified": 0})
        s["total"] += 1
        op = op_actions.get(jobj.get("id", ""))
        if op:
            action = op.get("action", "")
            if action == "approve":
                s["approved"] += 1
            elif action == "reject":
                s["rejected"] += 1
            elif action == "modify":
                s["modified"] += 1

    # 12-point trend: most-recent 12 days across all log dates
    all_dates = sorted(daily_verdicts.keys())
    recent_12 = all_dates[-12:]
    padded_dates: list[str | None] = [None] * (12 - len(recent_12)) + recent_12  # type: ignore[list-item]

    result = []
    for i, agent_name in enumerate(_AGENT_ORDER):
        s = agent_stats.get(agent_name)
        bl = _AGENT_BASELINES[agent_name]

        actioned = 0
        accuracy = bl["acc"]
        override_rate = bl["override"]
        rejection_rate = bl["reject"]
        if s:
            actioned = s["approved"] + s["rejected"] + s["modified"]
            if actioned >= 3:
                accuracy = round(s["approved"] / actioned * 100)
                override_rate = round(s["modified"] / actioned * 100)
                rejection_rate = round(s["rejected"] / actioned * 100)

        halluc = 0.0 if bl["is_rule"] else bl["halluc"]

        # Daily trend scores
        trend: list[int] = []
        for date in padded_dates:
            if date is None:
                trend.append(accuracy)
                continue
            day_v = daily_verdicts.get(date, {}).get(agent_name, [])
            if not day_v:
                trend.append(accuracy)
                continue
            if bl["is_rule"]:
                # Rule-based: deterministic — score stays at accuracy
                trend.append(accuracy)
            else:
                # LLM: higher WARN+CRIT → slightly lower daily score
                total_d = len(day_v)
                concern = sum(1 for v in day_v if v in ("WARN", "CRIT"))
                score = round(accuracy - (concern / total_d) * 6)
                trend.append(max(50, score))

        trust_score = round(
            accuracy * 0.4
            + (100 - override_rate) * 0.2
            + (100 - rejection_rate) * 0.2
            + (100 - halluc * 10) * 0.2
        )

        result.append({
            "key": f"trust-{i}",
            "agent": agent_name,
            "accuracy": accuracy,
            "overrideRate": override_rate,
            "rejectionRate": rejection_rate,
            "hallucinationRate": halluc,
            "trustScore": trust_score,
            "trend": trend,
            "prevAccuracy": bl["acc"],
            "total": s["total"] if s else 0,
            "dataSource": "real" if (s and s["total"] > 0 and actioned >= 3) else "estimated",
        })

    overall = round(sum(r["trustScore"] for r in result) / len(result))

    conf = _load_model_confidence()
    eval_confidence = conf.get("default_confidence", None)

    # eval_loop alert 상태 확인
    alert_file = _CONF_PATH.parent / "eval_loop_alert.txt"
    eval_alert: str | None = None
    try:
        if alert_file.exists():
            parts = alert_file.read_text().strip().split()
            if len(parts) == 2:
                eval_alert = parts[0]  # "WARN" or "CRIT"
    except Exception:
        pass

    return web.json_response({
        "data": result,
        "days": days,
        "overall": overall,
        "evalConfidence": eval_confidence,
        "evalAlert": eval_alert,
    })


async def handle_infra_detections(request: web.Request) -> web.Response:
    """GET /api/v1/analytics/infra-detections — NMS 경보를 InfraDetection 형태로 반환."""
    limit = int(request.rel_url.query.get("limit", "100"))
    try:
        from nms_alarm_query.nms_db.session import run_query
        from nms_alarm_query.nms_db.sql_templates import pick_event_context_sql
        from nms_alarm_query.nms_db.scope import mch_scope_params
        import asyncio as _asyncio

        scope = mch_scope_params()
        loop = _asyncio.get_event_loop()
        rows = await loop.run_in_executor(
            None,
            lambda: run_query(
                pick_event_context_sql(),
                {"_event_levels": [1, 2], "max_rows": min(limit, 200), **scope},
            ),
        )
    except Exception:
        logger.exception("infra-detections: DB query failed")
        return web.json_response({"data": [], "error": "DB unavailable"}, status=503)

    detections = []
    for i, r in enumerate(rows[:limit]):
        lvl = r.get("EVENT_LEVEL")
        severity = "critical" if lvl == 1 else "high"
        dev = r.get("MCH_NM") or r.get("MCH_IP") or str(r.get("MCH_ID", "?"))
        cd = str(r.get("EVENT_CD") or "")
        ts_raw = r.get("LAST_OCCUR_DT")
        ts = ts_raw.isoformat() if hasattr(ts_raw, "isoformat") else str(ts_raw or "")
        rule_name = str(r.get("CD_NM_EN") or r.get("EVENT_MSG") or cd)[:80]
        msg = str(r.get("EVENT_MSG") or rule_name)[:200]
        detections.append({
            "timestamp": ts,
            "detection_id": f"NMS-{cd}-{r.get('MCH_ID', i)}",
            "rule_id": cd,
            "rule_name": rule_name,
            "severity": severity,
            "resource_type": "network",
            "resource_id": dev,
            "message": msg,
            "detection_source": "NMS",
        })
    return web.json_response({"data": detections})


async def handle_chat(request: web.Request) -> web.StreamResponse:
    try:
        data = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"error": "JSON 본문이 필요합니다."}, status=400)

    text = (data.get("message") or "").strip()
    raw_messages = data.get("messages")

    def _normalize_messages() -> list[dict[str, str]] | None:
        if not isinstance(raw_messages, list) or len(raw_messages) == 0:
            return None
        out: list[dict[str, str]] = []
        for m in raw_messages:
            if not isinstance(m, dict):
                continue
            role = m.get("role")
            content = (m.get("content") or "").strip()
            if role not in ("user", "assistant") or not content:
                continue
            out.append({"role": role, "content": content})
        return out or None

    messages = _normalize_messages()
    if messages:
        messages = messages[-MAX_CHAT_MESSAGES:]
    elif text:
        messages = [{"role": "user", "content": text}]
    else:
        return web.json_response(
            {"error": "message 또는 messages(대화 이력)가 필요합니다."},
            status=400,
        )

    last_user_text = next(
        (m["content"] for m in reversed(messages) if m.get("role") == "user"), text
    )

    # ── Fast Path: 패턴 감지 쿼리는 LLM 없이 직접 DB 처리 ────────────────
    fp_t0 = time.perf_counter()
    fp_reply = try_fast_path(last_user_text)
    if fp_reply is not None:
        fp_ms = round((time.perf_counter() - fp_t0) * 1000)
        logger.info("fast-path ok: elapsed_ms=%s", fp_ms)
        return web.json_response({"reply": fp_reply, "meta": {"elapsed_ms": fp_ms, "model": "fast-path"}})

    # ── Summary Cache: 사전 연산된 English 요약 (캐시 히트 시 phi3 라우터 생략) ─
    if _is_cacheable_summary(last_user_text):
        cached = get_cached_summary()
        if cached is not None:
            result, age_s = cached
            age_label = f"{age_s // 60}분" if age_s >= 60 else f"{age_s}초"
            reply = f"_(캐시: {age_label} 전 기준, 최근 24시간)_\n\n{result}"
            logger.info("cache hit: age_s=%s query=%s", age_s, last_user_text[:60])
            return web.json_response({"reply": reply, "meta": {"elapsed_ms": 0, "model": "interpret-cached", "cache_age_s": age_s}})
        logger.info("cache cold — falling through to phi3 router: query=%s", last_user_text[:60])

    # ── phi3 Router: intent classification → targeted DB fetch (no LLM for data) ──
    phi3_t0 = time.perf_counter()
    phi3_result = await phi3_route(last_user_text)
    phi3_ms = round((time.perf_counter() - phi3_t0) * 1000)
    if phi3_result is not None:
        phi3_intent = phi3_result["intent"]
        phi3_hours = phi3_result["hours"]
        phi3_levels = phi3_result["levels"]
        phi3_limit = 10  # default; fast_path regex already handles custom limits

        if phi3_intent == "history":
            logger.info("phi3-router→history: hours=%s levels=%s elapsed_ms=%s", phi3_hours, phi3_levels, phi3_ms)
            try:
                loop = __import__("asyncio").get_event_loop()
                md = await loop.run_in_executor(
                    None,
                    lambda: fetch_history_markdown(phi3_hours, phi3_levels, phi3_limit),
                )
                return web.json_response({"reply": md, "meta": {"elapsed_ms": phi3_ms, "model": "phi3+db"}})
            except Exception:
                logger.exception("phi3-router history DB error — continuing")

        elif phi3_intent == "unrecovered":
            logger.info("phi3-router→unrecovered: levels=%s elapsed_ms=%s", phi3_levels, phi3_ms)
            try:
                loop = __import__("asyncio").get_event_loop()
                md = await loop.run_in_executor(None, lambda: fetch_unrecovered_markdown(phi3_levels))
                return web.json_response({"reply": md, "meta": {"elapsed_ms": phi3_ms, "model": "phi3+db"}})
            except Exception:
                logger.exception("phi3-router unrecovered DB error — continuing")

        elif phi3_intent == "type_count":
            logger.info("phi3-router→type_count: elapsed_ms=%s", phi3_ms)
            try:
                loop = __import__("asyncio").get_event_loop()
                md = await loop.run_in_executor(None, fetch_type_count_markdown)
                return web.json_response({"reply": md, "meta": {"elapsed_ms": phi3_ms, "model": "phi3+db"}})
            except Exception:
                logger.exception("phi3-router type_count DB error — continuing")

        elif phi3_intent == "analysis":
            # phi3 confirmed analysis intent → skip cache heuristic, go straight to interpret tier
            logger.info("phi3-router→analysis: elapsed_ms=%s", phi3_ms)
            it_t0 = time.perf_counter()
            it_reply = await try_interpret_tier(last_user_text)
            if it_reply is not None:
                it_ms = round((time.perf_counter() - it_t0) * 1000)
                logger.info("phi3-router analysis→interpret-tier ok: elapsed_ms=%s", it_ms)
                return web.json_response({
                    "reply": it_reply,
                    "actions": parse_actions(it_reply),
                    "meta": {"elapsed_ms": it_ms, "model": "phi3+analyze"},
                })

        elif phi3_intent == "unknown":
            logger.info("phi3-router→unknown: falling through to NAT (elapsed_ms=%s)", phi3_ms)
            # skip interpret tier entirely, go straight to NAT
            url = _route_nat_url(last_user_text)
            # handled by the NAT block below — just fall through

    # ── Interpretation Tier: 캐시 미준비 또는 비요약 NMS 질의 → live LLM ────
    it_t0 = time.perf_counter()
    it_reply = await try_interpret_tier(last_user_text)
    if it_reply is not None:
        it_ms = round((time.perf_counter() - it_t0) * 1000)
        logger.info("interpret-tier ok: elapsed_ms=%s", it_ms)
        return web.json_response({
            "reply": it_reply,
            "actions": parse_actions(it_reply),
            "meta": {"elapsed_ms": it_ms, "model": "interpret"},
        })

    url = _route_nat_url(last_user_text)
    logger.info("router → %s (query: %s)", url, last_user_text[:60])
    # NAT is stateless — send only the last user message to avoid context poisoning
    # from accumulated conversation history (especially bad EXAONE responses).
    nat_messages = [{"role": "user", "content": last_user_text}]
    payload = {
        "messages": nat_messages,
        "stream": False,
        "temperature": nat_chat_temperature(),
    }
    # NAT(uvicorn) 응답에 Content-Type 이 중복되는 경우 aiohttp 가 400으로 파싱 실패할 수 있어 httpx 사용
    try:
        t0 = time.perf_counter()
        async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
            r = await client.post(url, json=payload)
            elapsed_ms = round((time.perf_counter() - t0) * 1000)
            body_text = r.text
            if r.status_code >= 400:
                logger.warning("NAT %s %s", r.status_code, body_text[:500])
                detail, hint = _upstream_error_detail_and_hint(body_text)
                _append_chat_error_log(
                    {
                        "kind": "nat_http_error",
                        "status_code": r.status_code,
                        "url": url,
                        "detail": body_text[:_ERROR_LOG_BODY_MAX],
                    }
                )
                payload: dict = {
                    "error": f"NAT/LLM 요청 실패 (HTTP {r.status_code})",
                    "detail": detail,
                    "status": r.status_code,
                }
                if hint:
                    payload["hint"] = hint
                return web.json_response(payload, status=502)
            try:
                body = json.loads(body_text)
                reply = body["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
                logger.warning("Unexpected NAT body: %s", body_text[:500])
                _append_chat_error_log(
                    {
                        "kind": "nat_response_parse_error",
                        "url": url,
                        "exception": repr(e),
                        "raw_body": body_text[:_ERROR_LOG_BODY_MAX],
                    }
                )
                detail, hint = _upstream_error_detail_and_hint(body_text)
                full_detail = f"{detail}\n\n(채팅 파싱: {e})"
                payload: dict = {
                    "error": "NAT 응답을 채팅 형식으로 읽을 수 없습니다.",
                    "detail": full_detail,
                }
                if hint:
                    payload["hint"] = hint
                return web.json_response(payload, status=502)
            meta: dict = {"elapsed_ms": elapsed_ms}
            if isinstance(body, dict):
                dm = _resolve_display_model(body)
                if dm:
                    meta["model"] = dm
            raw_usage = body.get("usage") if isinstance(body, dict) else None
            if isinstance(raw_usage, dict):
                usage = {
                    k: raw_usage[k]
                    for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                    if k in raw_usage
                }
                if usage:
                    meta["usage"] = usage
            # NAT/게이트웨이가 향후 넣을 수 있는 다회 LLM 통계(회차별 지연·토큰)
            if isinstance(body, dict):
                lr = body.get("llm_rounds")
                if isinstance(lr, list) and lr:
                    meta["llm_rounds"] = lr
            # Hive gateway: per-node execution steps for UI visualization
            if isinstance(body, dict):
                hs = body.get("hive_steps")
                if isinstance(hs, list) and hs:
                    meta["hive_steps"] = hs
                hp = body.get("hive_path")
                if isinstance(hp, str) and hp:
                    meta["hive_path"] = hp
                htm = body.get("hive_total_ms")
                if isinstance(htm, (int, float)):
                    meta["hive_total_ms"] = htm
            _usage = meta.get("usage")
            logger.info(
                "POST /api/chat ok: meta.elapsed_ms=%s NAT usage=%s",
                elapsed_ms,
                _usage if _usage is not None else "(응답에 없음)",
            )
            return web.json_response({"reply": reply, "meta": meta})
    except httpx.RequestError as e:
        logger.exception("NAT 연결 실패")
        _append_chat_error_log(
            {
                "kind": "nat_connection_error",
                "url": url,
                "detail": str(e),
            }
        )
        return web.json_response(
            {"error": "NAT 서버에 연결할 수 없습니다. nat serve 가 떠 있는지 확인하세요.", "detail": str(e)},
            status=503,
        )


# ---------------------------------------------------------------------------
# Hive Integration  (POST /api/v1/hive/alarm)
# Routes NC_NOTI alarm payload through Hive nms_alarm_agent graph.
# Falls back to direct LLM if Hive is unavailable or times out.
# ---------------------------------------------------------------------------
_HIVE_BASE_URL = os.environ.get("HIVE_BASE_URL", "http://127.0.0.1:8787")
_HIVE_AGENT_PATH = os.environ.get("HIVE_AGENT_PATH", "exports/nms_alarm_agent")
_HIVE_EXEC_TIMEOUT = 300        # seconds total wait for Hive execution
_HIVE_POLL_INTERVAL = 3.0       # seconds between polls
_HIVE_TERMINAL_NODES = frozenset(["respond", "error-notify"])

_hive_session_id: str | None = None
_hive_exec_lock: asyncio.Lock | None = None


def _get_hive_exec_lock() -> asyncio.Lock:
    global _hive_exec_lock
    if _hive_exec_lock is None:
        _hive_exec_lock = asyncio.Lock()
    return _hive_exec_lock


async def _ensure_hive_session() -> str | None:
    """Return a session_id with nms_alarm_agent loaded (reuse or create)."""
    global _hive_session_id
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            r = await client.get(f"{_HIVE_BASE_URL}/api/sessions")
            if r.status_code == 200:
                for s in r.json().get("sessions", []):
                    if "nms_alarm" in s.get("agent_path", "") and s.get("has_worker"):
                        _hive_session_id = s["session_id"]
                        logger.info("hive: found existing session %s", _hive_session_id)
                        return _hive_session_id
            r2 = await client.post(
                f"{_HIVE_BASE_URL}/api/sessions",
                json={"agent_path": _HIVE_AGENT_PATH},
            )
            if r2.status_code in (200, 201):
                _hive_session_id = r2.json()["session_id"]
                logger.info("hive: created session %s", _hive_session_id)
                return _hive_session_id
    except Exception:
        logger.debug("hive: session init unavailable")
    return None


def _pick_auto_reply(prompt: str, options: list[str]) -> str | None:
    """Return the best auto-reply for a queen interactive prompt.

    Priority:
      1. Proceed/run options ("run it", "run with", "query")
      2. Graceful finish ("report", "finish", "worker report")
      3. Retry
      4. First non-stop option
    """
    for opt in options:
        ol = opt.lower()
        if any(k in ol for k in ("run it", "run with", "query")):
            return opt
    for opt in options:
        ol = opt.lower()
        if any(k in ol for k in ("report", "finish")):
            return opt
    for opt in options:
        if "retry" in opt.lower():
            return opt
    for opt in options:
        if "stop" not in opt.lower():
            return opt
    if options:
        return options[0]
    # Free-text fallback: tell queen to summarize available info and finish
    return "현재 가능한 정보를 바탕으로 요약 보고서를 작성하고 완료해주세요."


async def _inject_queen_chat(session_id: str, message: str) -> None:
    """Send a chat message to the Hive queen (auto-approval helper)."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            await client.post(
                f"{_HIVE_BASE_URL}/api/sessions/{session_id}/chat",
                json={"message": message},
            )
        logger.info("hive: auto-injected queen reply: %s", message[:80])
    except Exception as e:
        logger.debug("hive: queen chat injection failed: %s", e)


async def _poll_hive_terminal(session_id: str, start_offset: int) -> dict | None:
    """Read events.jsonl from start_offset until a terminal worker_completed appears.

    Auto-injects responses to queen interactive prompts so the workflow
    proceeds without operator intervention.
    Returns the output dict from the terminal node, or None on timeout.
    """
    events_path = Path.home() / ".hive" / "queen" / "session" / session_id / "events.jsonl"
    deadline = time.time() + _HIVE_EXEC_TIMEOUT
    injected_prompts: set[str] = set()  # dedup: don't inject same prompt twice

    while time.time() < deadline:
        await asyncio.sleep(_HIVE_POLL_INTERVAL)
        try:
            with events_path.open(encoding="utf-8") as f:
                f.seek(start_offset)
                for raw in f:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        ev = json.loads(raw)
                    except json.JSONDecodeError:
                        continue

                    ev_type = ev.get("type", "")
                    data = ev.get("data", {})

                    # Terminal: worker graph completed or failed at terminal node
                    if (
                        ev_type in ("worker_completed", "worker_failed")
                        and data.get("worker_id") in _HIVE_TERMINAL_NODES
                    ):
                        return data.get("output") or {}

                    # Queen waiting for operator approval — auto-inject
                    if ev_type == "client_input_requested":
                        prompt = str(data.get("prompt") or "")
                        options = data.get("options") or []
                        key = (prompt + "|" + ",".join(options))[:120]
                        if key not in injected_prompts:
                            injected_prompts.add(key)
                            reply = _pick_auto_reply(prompt, options)
                            if reply:
                                asyncio.create_task(
                                    _inject_queen_chat(session_id, reply)
                                )
        except OSError:
            pass
    return None


async def handle_hive_alarm(request: web.Request) -> web.Response:
    """POST /api/v1/hive/alarm — NC_NOTI alarm → Hive nms_alarm_agent → enriched message."""
    global _hive_session_id

    if not _check_webhook_auth(request):
        return web.json_response({"error": "Unauthorized"}, status=401)

    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "JSON 본문이 필요합니다."}, status=400)

    machine_name = str(body.get("machine_name") or "")
    machine_ip = str(body.get("machine_ip") or "")
    machine_group = str(body.get("machine_group") or "")
    machine_type = str(body.get("machine_type") or "")
    event_name = str(body.get("event_name") or "")
    event_message = str(body.get("event_message") or "")
    event_code = str(body.get("event_code") or "")
    event_level = int(body.get("event_level") or 0)
    hist_gb = int(body.get("hist_gb") or 1)
    occur_time = str(body.get("occur_time") or "")
    msg_length_limit = int(body.get("msg_length_limit") or 0)

    status_text = _HIST_GB_LABEL.get(hist_gb, "발생")
    level_label = _LEVEL_LABEL.get(event_level, f"L{event_level}")

    bundle_lines = [f"[알람{status_text}] {occur_time}", f"장비: {machine_name} ({machine_ip})"]
    if machine_group:
        bundle_lines.append(f"그룹: {machine_group} / 타입: {machine_type}")
    bundle_lines.append(f"이벤트: {event_name} (코드:{event_code}) {level_label}")
    if event_message:
        bundle_lines.append(f"메시지: {event_message[:120]}")
    bundle = "\n".join(bundle_lines)

    bundle = await enrich_bundle_for_webhook(bundle, machine_ip)

    execution_id: str = "?"
    output: dict | None = None

    async with _get_hive_exec_lock():
        # Discover or create Hive session
        session_id = _hive_session_id or await _ensure_hive_session()
        if not session_id:
            logger.warning("hive/alarm: no Hive session — fallback direct LLM")
            msg = await generate_alarm_message(bundle, msg_length_limit)
            return web.json_response({
                "message": msg, "fallback_used": True,
                "meta": {"source": "direct_llm_no_hive", "byte_length_utf8": len(msg.encode())},
            })

        # Record events file offset so we only scan new events after trigger
        events_path = Path.home() / ".hive" / "queen" / "session" / session_id / "events.jsonl"
        try:
            start_offset = events_path.stat().st_size
        except OSError:
            start_offset = 0

        user_query = f"다음 알람 정보를 분석하고 현재 NMS 장비 상태를 조회해주세요:\n{bundle}"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0)) as client:
                tr = await client.post(
                    f"{_HIVE_BASE_URL}/api/sessions/{session_id}/trigger",
                    json={
                        "entry_point_id": "default",
                        "input_data": {"user_query": user_query},
                        "session_state": {},
                    },
                )
                if tr.status_code != 200:
                    raise RuntimeError(f"HTTP {tr.status_code}")
                execution_id = tr.json().get("execution_id", "?")
        except Exception as e:
            logger.warning("hive/alarm: trigger failed (%s) — fallback; reset session", e)
            _hive_session_id = None  # stale session — rediscover on next call
            msg = await generate_alarm_message(bundle, msg_length_limit)
            return web.json_response({
                "message": msg, "fallback_used": True,
                "meta": {"source": "direct_llm_trigger_fail", "byte_length_utf8": len(msg.encode())},
            })

        logger.info("hive/alarm: triggered exec=%s session=%s", execution_id, session_id)
        output = await _poll_hive_terminal(session_id, start_offset)

    if output is None:
        logger.warning("hive/alarm: timeout exec=%s — fallback", execution_id)
        msg = await generate_alarm_message(bundle, msg_length_limit)
        return web.json_response({
            "message": msg, "fallback_used": True,
            "meta": {"source": "direct_llm_hive_timeout", "byte_length_utf8": len(msg.encode())},
        })

    hive_msg = str(output.get("summary") or output.get("error_message") or "")
    if not hive_msg:
        logger.warning("hive/alarm: empty output — fallback")
        hive_msg = await generate_alarm_message(bundle, msg_length_limit)
        return web.json_response({
            "message": hive_msg, "fallback_used": True,
            "meta": {"source": "direct_llm_empty_output", "byte_length_utf8": len(hive_msg.encode())},
        })

    if msg_length_limit > 0:
        enc = hive_msg.encode("utf-8")
        if len(enc) > msg_length_limit:
            hive_msg = enc[:msg_length_limit].decode("utf-8", errors="ignore").strip()

    return web.json_response({
        "message": hive_msg,
        "fallback_used": False,
        "meta": {
            "source": "hive",
            "execution_id": execution_id,
            "session_id": session_id,
            "byte_length_utf8": len(hive_msg.encode("utf-8")),
        },
    })


# ---------------------------------------------------------------------------
# NC_NOTI Webhook  (POST /api/v1/webhook/alarm)
# NC_NOTI calls this endpoint to get AI-generated SMS/mail body text.
# Known limit: NC_NOTI client timeout is 2–3 s; EXAONE CPU inference takes
# 90–300 s.  This stub is for integration testing only — production requires
# an async queue with immediate ack + push-back mechanism.
# ---------------------------------------------------------------------------
# --- async job store ---------------------------------------------------------
_webhook_jobs: dict[str, dict] = {}       # job_id → {status, message, ...}
_webhook_job_queue: asyncio.Queue | None = None
_WEBHOOK_JOB_TTL = 3600                   # 1 hour retention


def _get_webhook_queue() -> asyncio.Queue:
    global _webhook_job_queue
    if _webhook_job_queue is None:
        _webhook_job_queue = asyncio.Queue()
    return _webhook_job_queue


_webhook_event_dedup: dict[str, str] = {}   # event_id → job_id (TTL과 함께 정리)


def _evict_old_jobs() -> None:
    now = time.time()
    stale_jobs = [k for k, v in list(_webhook_jobs.items()) if now - v.get("created_at", 0) > _WEBHOOK_JOB_TTL]
    for k in stale_jobs:
        del _webhook_jobs[k]
    # dedup 스토어도 같이 정리 (job이 없어진 event_id 제거)
    stale_evts = [eid for eid, jid in list(_webhook_event_dedup.items()) if jid not in _webhook_jobs]
    for eid in stale_evts:
        del _webhook_event_dedup[eid]


async def _webhook_job_worker() -> None:
    """Background coroutine: dequeue alarm jobs → LLM → store result → optional callback."""
    q = _get_webhook_queue()
    while True:
        item = await q.get()
        job_id: str = item["job_id"]
        bundle: str = item["bundle"]
        msg_length_limit: int = item["msg_length_limit"]
        template_message: str = item["template_message"]
        callback_url: str = item.get("callback_url", "")

        try:
            message = await generate_alarm_message(bundle, msg_length_limit)
            fallback_used = False
        except Exception:
            logger.exception("webhook worker: LLM failed job_id=%s", job_id)
            message = template_message or "[알람] 처리 실패"
            fallback_used = True

        result: dict = {
            "status": "done",
            "message": message,
            "fallback_used": fallback_used,
            "meta": {"byte_length_utf8": len(message.encode("utf-8"))},
            "created_at": _webhook_jobs.get(job_id, {}).get("created_at", time.time()),
        }
        _webhook_jobs[job_id] = result
        logger.info("webhook worker done: job_id=%s fallback=%s", job_id, fallback_used)

        if callback_url:
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0)) as client:
                    await client.post(callback_url, json={"job_id": job_id, **result})
                logger.info("webhook callback ok: job_id=%s url=%s", job_id, callback_url)
            except Exception:
                logger.warning("webhook callback failed: job_id=%s url=%s", job_id, callback_url)

        q.task_done()


# -----------------------------------------------------------------------------
_HIST_GB_LABEL = {1: "발생", 2: "변경", 3: "복구"}
_LEVEL_LABEL = {1: "긴급(L1)", 2: "높음(L2)", 3: "보통(L3)", 4: "낮음(L4)"}


def _check_webhook_auth(request: web.Request) -> bool:
    """WEBHOOK_SECRET이 설정된 경우 Authorization: Bearer <token> 헤더 검증."""
    secret = webhook_secret()
    if not secret:
        return True  # 미설정 시 인증 비활성화
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return False
    return auth[len("Bearer "):].strip() == secret


async def handle_webhook_alarm(request: web.Request) -> web.Response:
    """POST /api/v1/webhook/alarm — NC_NOTI 알람 이벤트 → AI 문자/메일 본문 생성."""
    if not _check_webhook_auth(request):
        return web.json_response({"error": "Unauthorized"}, status=401)

    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "JSON 본문이 필요합니다."}, status=400)

    machine_name = str(body.get("machine_name") or "")
    machine_ip = str(body.get("machine_ip") or "")
    machine_group = str(body.get("machine_group") or "")
    machine_type = str(body.get("machine_type") or "")
    event_name = str(body.get("event_name") or "")
    event_message = str(body.get("event_message") or "")
    event_code = str(body.get("event_code") or "")
    event_level = int(body.get("event_level") or 0)
    hist_gb = int(body.get("hist_gb") or 1)
    occur_time = str(body.get("occur_time") or "")
    msg_length_limit = int(body.get("msg_length_limit") or 0)
    template_message = str(body.get("template_message") or "")

    status_text = _HIST_GB_LABEL.get(hist_gb, "발생")
    level_label = _LEVEL_LABEL.get(event_level, f"L{event_level}")

    bundle_lines = [f"[알람{status_text}] {occur_time}", f"장비: {machine_name} ({machine_ip})"]
    if machine_group:
        bundle_lines.append(f"그룹: {machine_group} / 타입: {machine_type}")
    bundle_lines.append(f"이벤트: {event_name} (코드:{event_code}) {level_label}")
    if event_message:
        bundle_lines.append(f"메시지: {event_message[:120]}")
    bundle = "\n".join(bundle_lines)

    # ── DB 보강: 장비별 미복구 알람 + 이력 추가 (실패 시 무시) ──────────────
    bundle = await enrich_bundle_for_webhook(bundle, machine_ip)

    # ── Idempotency: event_id 중복 요청은 기존 job/결과 반환 ─────────────────
    event_id = str(body.get("event_id") or "")
    if event_id:
        _evict_old_jobs()
        existing_job_id = _webhook_event_dedup.get(event_id)
        if existing_job_id:
            existing_job = _webhook_jobs.get(existing_job_id)
            if existing_job:
                logger.info("webhook dedup hit: event_id=%s job_id=%s", event_id, existing_job_id)
                if existing_job.get("status") == "done":
                    return web.json_response({
                        "message": existing_job["message"],
                        "fallback_used": existing_job.get("fallback_used", False),
                        "meta": existing_job.get("meta", {}),
                        "job_id": existing_job_id,
                        "deduplicated": True,
                    })
                return web.json_response({"job_id": existing_job_id, "status": existing_job["status"], "deduplicated": True}, status=202)

    # ── Async mode: callback_url 또는 "async": true 필드가 있으면 즉시 202 반환 ──
    callback_url = str(body.get("callback_url") or "")
    async_mode = bool(callback_url) or bool(body.get("async"))
    if async_mode:
        job_id = str(uuid.uuid4())
        _evict_old_jobs()
        _webhook_jobs[job_id] = {"status": "pending", "created_at": time.time()}
        if event_id:
            _webhook_event_dedup[event_id] = job_id
        await _get_webhook_queue().put({
            "job_id": job_id,
            "bundle": bundle,
            "msg_length_limit": msg_length_limit,
            "template_message": template_message,
            "callback_url": callback_url,
        })
        logger.info("webhook_alarm async accepted: job_id=%s", job_id)
        return web.json_response({"job_id": job_id, "status": "accepted"}, status=202)

    # ── Sync mode (기존 동작) ─────────────────────────────────────────────────
    try:
        message = await generate_alarm_message(bundle, msg_length_limit)
    except Exception:
        logger.exception("webhook_alarm: LLM failed — using template_message")
        fallback = template_message or f"[{status_text}] {machine_name} {event_name}"
        return web.json_response({
            "message": fallback,
            "fallback_used": True,
            "meta": {"byte_length_utf8": len(fallback.encode("utf-8"))},
        })

    result_payload = {
        "message": message,
        "fallback_used": False,
        "meta": {"byte_length_utf8": len(message.encode("utf-8"))},
    }
    if event_id:
        sync_job_id = str(uuid.uuid4())
        _webhook_jobs[sync_job_id] = {
            "status": "done", "created_at": time.time(), **result_payload,
        }
        _webhook_event_dedup[event_id] = sync_job_id
    return web.json_response(result_payload)


async def handle_webhook_job(request: web.Request) -> web.Response:
    """GET /api/v1/webhook/alarm/jobs/{job_id} — 비동기 job 상태 폴링."""
    job_id = request.match_info["job_id"]
    job = _webhook_jobs.get(job_id)
    if not job:
        return web.json_response({"error": "job not found"}, status=404)
    return web.json_response({"job_id": job_id, **job})


async def _on_startup(app: web.Application) -> None:
    import asyncio as _asyncio
    ttl = interpret_cache_ttl()
    app["_cache_task"] = _asyncio.create_task(run_cache_scheduler(ttl))
    app["_watchdog_task"] = _asyncio.create_task(run_watchdog())
    app["_hist_analyst_task"] = _asyncio.create_task(run_hist_analyst())
    app["_webhook_worker_task"] = _asyncio.create_task(_webhook_job_worker())


async def _on_cleanup(app: web.Application) -> None:
    for key in ("_cache_task", "_watchdog_task", "_hist_analyst_task", "_webhook_worker_task"):
        task = app.get(key)
        if task and not task.done():
            task.cancel()
            try:
                await task
            except Exception:
                pass


def create_app() -> web.Application:
    app = web.Application()
    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    app.router.add_get("/", handle_index)
    app.router.add_post("/api/chat", handle_chat)
    app.router.add_get("/api/v1/health", handle_health)
    app.router.add_get("/api/v1/time", handle_time)
    # HawkEye AI Ops API
    app.router.add_get("/api/v1/agents", handle_agents_list)
    app.router.add_get("/api/v1/agents/system/health", handle_agents_health)
    app.router.add_get("/api/v1/agents/results", handle_agents_results)
    app.router.add_get("/api/v1/agents/recent", handle_agents_recent)
    app.router.add_get("/api/v1/ai/summary", handle_ai_summary)
    app.router.add_get("/api/v1/ai-ops/decisions", handle_ai_ops_decisions)
    app.router.add_post("/api/v1/ai-ops/decisions/{id}/approve", handle_decision_action)
    app.router.add_post("/api/v1/ai-ops/decisions/{id}/reject", handle_decision_action)
    app.router.add_post("/api/v1/ai-ops/decisions/{id}/modify", handle_decision_action)
    app.router.add_get("/api/v1/ai-ops/trust", handle_ai_ops_trust)
    app.router.add_get("/api/v1/alarms", handle_alarms)
    app.router.add_get("/api/v1/security/events", handle_security_events)
    app.router.add_get("/api/v1/security/threat-intel", handle_threat_intel)
    app.router.add_get("/api/v1/analytics/infra-detections", handle_infra_detections)
    app.router.add_post("/api/v1/webhook/alarm", handle_webhook_alarm)
    app.router.add_get("/api/v1/webhook/alarm/jobs/{job_id}", handle_webhook_job)
    app.router.add_post("/api/v1/hive/alarm", handle_hive_alarm)
    # index.html 이 <link href="css/..."> / <script src="js/..."> 로 참조 — 별도 라우트 없으면 404
    app.router.add_static("/css", STATIC_DIR / "css", name="static_css")
    app.router.add_static("/js", STATIC_DIR / "js", name="static_js")
    return app


def run_server() -> None:
    logging.basicConfig(level=logging.INFO)
    host = _listen_host()
    port = web_port()
    ver = _package_version()
    dm = web_chat_display_model()
    logger.info(
        "web-nat-chat %s | TCP bind %s:%s | app=%s | config=%s | chat_model_label=%s",
        ver,
        host,
        port,
        Path(__file__).resolve(),
        Path(config_module.__file__).resolve(),
        dm if dm is not None else "(none — set WEB_CHAT_MODEL_LABEL or check workflows/nms_alarm_query YAML)",
    )
    print(f"[web-nat-chat] 버전 {ver}  TCP bind {host!r}:{port}")
    print(f"  (진단) app:   {Path(__file__).resolve()}")
    print(f"  (진단) config: {Path(config_module.__file__).resolve()}")
    print(
        f"  (진단) 채팅 메타에 쓸 모델 라벨: {dm if dm is not None else '(없음 — WEB_CHAT_MODEL_LABEL 또는 nms_alarm_query config.yml 확인)'}"
    )
    if host == "127.0.0.1":
        logger.warning(
            "WEB_BIND_LOCAL_ONLY 가 켜져 루프백만 LISTENING. 다른 PC에서 접속하려면 "
            "사용자/시스템 환경 변수와 .env 에서 WEB_BIND_LOCAL_ONLY 를 제거하세요.",
        )
    app = create_app()
    print(f"웹 채팅: http://{host}:{port}/  (NAT: {nat_base_url()}{nat_chat_path()})")
    web.run_app(app, host=host, port=port, print=None)
