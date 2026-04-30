"""aiohttp: 정적 UI + POST /api/chat → NAT."""

from __future__ import annotations

import importlib.metadata
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path

import httpx
from aiohttp import web

from web_nat_chat import config as config_module
from web_nat_chat.config import error_log_root
from web_nat_chat.config import interpret_cache_ttl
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
from web_nat_chat.interpret import try_interpret_tier
from web_nat_chat.interpret_cache import get_cached_summary, run_cache_scheduler
from web_nat_chat.phi3_router import phi3_route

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
                return web.json_response({"reply": it_reply, "meta": {"elapsed_ms": it_ms, "model": "phi3+analyze"}})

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
        return web.json_response({"reply": it_reply, "meta": {"elapsed_ms": it_ms, "model": "interpret"}})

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


async def _on_startup(app: web.Application) -> None:
    import asyncio as _asyncio
    ttl = interpret_cache_ttl()
    task = _asyncio.create_task(run_cache_scheduler(ttl))
    app["_cache_task"] = task


async def _on_cleanup(app: web.Application) -> None:
    task = app.get("_cache_task")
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
