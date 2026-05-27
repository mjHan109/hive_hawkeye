"""Interpretation Tier: NMS keyword detection → DB bundle → analysis LLM (1 call).

Handles NMS queries not caught by Fast Path.
- DB 3-query bundle fetched by code (no parameter hallucination)
- 1 LLM call: short English system prompt + compact bundle + question
- Calls analyze LLM directly (bypasses NAT ReAct)
- Returns None on failure / non-NMS queries → caller falls through to NAT
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any

import httpx

from web_nat_chat.config import analyze_llm_base_url, analyze_llm_model_name, nat_chat_temperature

# RAG retrieve — optional; silently disabled if store not built yet
_RAG_PATH = Path(__file__).resolve().parents[4] / "scripts" / "rag"
if str(_RAG_PATH) not in sys.path:
    sys.path.insert(0, str(_RAG_PATH))
try:
    from retrieve import get_context as _rag_get_context  # type: ignore[import]
    _RAG_AVAILABLE = True
except ImportError:
    _RAG_AVAILABLE = False

    def _rag_get_context(query: str, top_k: int = 3) -> str:  # type: ignore[misc]
        return ""

logger = logging.getLogger(__name__)

# EXAONE 서버가 parallel=1이므로 동시 LLM 요청이 500을 유발 — 직렬화
_LLM_LOCK: asyncio.Lock | None = None


def _get_llm_lock() -> asyncio.Lock:
    global _LLM_LOCK
    if _LLM_LOCK is None:
        _LLM_LOCK = asyncio.Lock()
    return _LLM_LOCK


# ── NMS 쿼리 감지 키워드 ─────────────────────────────────────────────────────
# Fast Path의 _HOURS_RE 패턴 미감지 + 이 키워드 포함 → 해석 티어로 진입
# app.py의 _HISTORY_KEYWORDS/_COUNT_KEYWORDS(라우팅용)와 목적이 다름 (진입 감지용)
_NMS_KEYWORDS = frozenset([
    "알람", "이력", "집계", "장비", "미복구", "이상", "현황",
    "긴급", "높음", "레벨", "타입", "포트", "다운", "이벤트",
    "발생", "요약", "분석", "상황", "건수", "장애",
])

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
    "없으면 '담당자 확인 요망'으로 조치 방향을 명시하세요.\n"
    "9. 답변 마지막에 반드시 다음 형식으로 권장 조치를 출력하세요 (알람이 없으면 생략):\n"
    "[권장 조치]\n"
    "1. (즉시 확인할 장비/포트/링크)\n"
    "2. (운영 절차 — 백업 경로 전환, 재시작 등)\n"
    "3. (에스컬레이션 또는 모니터링 지속 여부)\n"
    "각 항목은 번들에 있는 실제 장비명·이벤트코드 기반으로 작성하세요. 없는 정보를 만들지 마세요."
)


_ACTIONS_RE = re.compile(
    r"\[권장\s*조치\]\s*\n((?:\d+\..+\n?)+)",
    re.MULTILINE,
)

# 컴팩트 번들 상한 (DB 건수) — 프롬프트 토큰 최소화
_BUNDLE_HIST_LIMIT = 2      # 이력 최근 N건
_BUNDLE_COUNT_LIMIT = 3     # 타입별 집계 상위 N타입
_BUNDLE_CTX_LIMIT = 5       # 미복구 + 영문 이벤트코드 컨텍스트


def _is_nms_query(text: str) -> bool:
    return any(k in text for k in _NMS_KEYWORDS)


def _fmt_ts_short(v: Any) -> str:
    """YYYY-MM-DD HH:MM:SS → MM-DD HH:MM (한 칸 압축)."""
    s = str(v or "")
    if len(s) >= 16 and s[4] == "-":
        return s[5:16]
    return s[:11]


def _compact_event_msg(msg: str | None) -> str:
    """이벤트 메시지를 ~20자로 압축."""
    if not msg:
        return ""
    m = str(msg).strip()
    # 이용률 이벤트 압축
    u = re.search(r"이용률.*?현재\[([0-9.]+)%\].*?기준\[([0-9.]+)%\]", m)
    if u:
        return f"이용률{u.group(1)}%(기준{u.group(2)}%초과)"
    # 응답시간 이벤트 압축
    r2 = re.search(r"응답.*?현재\[([0-9.]+ms)\]", m)
    if r2:
        return f"응답시간{r2.group(1)}초과"
    # 포트 다운
    if "포트 다운" in m or "Port Down" in m.lower():
        return "포트다운"
    # 서비스 포트 다운
    if "서비스 포트" in m:
        return "서비스포트다운"
    return m[:25]


def _build_compact_bundle(
    rows_hist: list[dict],
    rows_cnt: list[dict],
    rows_ctx: list[dict],
    hours: int = 24,
) -> str:
    """3종 DB 결과를 컴팩트 텍스트 번들로 조합한다.
    rows_ctx: EVENT_STATE + EVENT_CD_INFO + V_MCH_INFO JOIN 행 (영문 필드 포함).
    """
    parts: list[str] = []

    # 이력
    if rows_hist:
        items = []
        for r in rows_hist:
            lvl = r.get("EVENT_LEVEL", "?")
            mch = r.get("MCH_ID", "?")
            ts = _fmt_ts_short(r.get("OCCUR_DT"))
            msg = _compact_event_msg(r.get("EVENT_MSG"))
            items.append(f"L{lvl} 장{mch} {ts} {msg}")
        parts.append(f"[이력{hours}h {len(rows_hist)}건] " + " | ".join(items))
    else:
        parts.append(f"[이력{hours}h] 없음")

    # 타입별 집계
    if rows_cnt:
        cnt_parts = [
            f"{r.get('equipment_type_cd', '?')}={r.get('alarm_count', 0)}"
            for r in rows_cnt
        ]
        parts.append("[타입집계] " + " ".join(cnt_parts))
    else:
        parts.append("[타입집계] 없음")

    # 미복구 알람 + 영문 이벤트코드 컨텍스트
    if rows_ctx:
        alarm_items = []
        seen_codes: dict[str, tuple[str, str]] = {}  # cd_id → (CD_NM_EN, UACT_MSG_EN)
        for r in rows_ctx:
            lvl = r.get("EVENT_LEVEL", "?")
            mch = r.get("MCH_NM") or r.get("MCH_IP") or r.get("MCH_ID", "?")
            ts = _fmt_ts_short(r.get("LAST_OCCUR_DT"))
            cd = str(r.get("EVENT_CD") or "?")
            en_nm = str(r.get("CD_NM_EN") or _compact_event_msg(r.get("EVENT_MSG")))
            alarm_items.append(f"L{lvl} {mch} {en_nm}({cd}) {ts}")
            if cd not in seen_codes:
                act = str(r.get("UACT_MSG_EN") or "").strip()
                seen_codes[cd] = (en_nm, act)
        parts.append(f"[Active {len(rows_ctx)}] " + " | ".join(alarm_items))
        if seen_codes:
            rem_parts = [
                f"{cd} {nm}: {act[:80]}" if act else f"{cd} {nm}"
                for cd, (nm, act) in seen_codes.items()
            ]
            parts.append("[Remediation] " + " | ".join(rem_parts))
    else:
        parts.append("[Active] none")

    return "\n".join(parts)


def _fetch_bundle_compact() -> tuple[str, int]:
    """동기: 3종 DB 조회 → 컴팩트 번들 문자열, 총 DB 행 수."""
    from nms_alarm_query.nms_db.scope import mch_scope_params
    from nms_alarm_query.nms_db.session import run_query
    from nms_alarm_query.nms_db.sql_templates import (
        pick_count_by_type_sql,
        pick_event_context_sql,
        pick_recent_critical_sql,
    )
    from nms_alarm_query.register import compute_window_start_utc

    scope = mch_scope_params()
    ws = compute_window_start_utc(24)
    event_levels = [1, 2]

    rows_hist = run_query(
        pick_recent_critical_sql(),
        {"_event_levels": event_levels, "window_start": ws,
         "page_offset": 0, "page_limit": _BUNDLE_HIST_LIMIT, **scope},
    )
    rows_cnt = run_query(
        pick_count_by_type_sql(),
        {"_event_levels": event_levels, "max_rows": _BUNDLE_COUNT_LIMIT},
    )
    rows_ctx = run_query(
        pick_event_context_sql(),
        {"_event_levels": event_levels, "max_rows": _BUNDLE_CTX_LIMIT, **scope},
    )

    total_rows = len(rows_hist) + len(rows_cnt) + len(rows_ctx)
    bundle = _build_compact_bundle(rows_hist, rows_cnt, rows_ctx, hours=24)
    return bundle, total_rows


def _fetch_device_context_sync(machine_ip: str) -> str:
    """MCH_IP 기준으로 장비 미복구 알람 + 최근 24h 이력을 조회해 번들 보충 텍스트 반환.

    DB 조회 실패 시 빈 문자열 반환 (webhook 처리 중단 없음).
    """
    from nms_alarm_query.nms_db.session import get_engine
    from sqlalchemy import text as _text
    from datetime import datetime, timedelta, timezone

    if not machine_ip:
        return ""

    try:
        engine = get_engine()
        window_start = datetime.now(timezone.utc) - timedelta(hours=24)

        with engine.connect() as conn:
            # 미복구 알람 (EVENT_STATE)
            active_rows = conn.execute(_text("""
                SELECT es.EVENT_LEVEL, es.EVENT_CD, es.EVENT_MSG, es.LAST_OCCUR_DT,
                       ec.CD_NM_EN
                FROM NMC_DB.EVENT_STATE es
                LEFT JOIN NMS_DB.EVENT_CD_INFO ec ON es.EVENT_CD = ec.CD_ID
                WHERE es.MCH_IP = :ip AND es.EVENT_LEVEL > 0
                ORDER BY es.EVENT_LEVEL ASC, es.LAST_OCCUR_DT DESC
                LIMIT 3
            """), {"ip": machine_ip}).fetchall()

            # 최근 이력 (EVENT_HIST)
            hist_rows = conn.execute(_text("""
                SELECT EVENT_LEVEL, EVENT_CD, EVENT_MSG, OCCUR_DT
                FROM NMC_DB.EVENT_HIST
                WHERE MCH_IP = :ip AND EVENT_LEVEL IN (1, 2)
                  AND OCCUR_DT >= :ws
                ORDER BY OCCUR_DT DESC
                LIMIT 3
            """), {"ip": machine_ip, "ws": window_start}).fetchall()

        parts: list[str] = []
        if active_rows:
            items = [
                f"L{r[0]} {r[4] or r[2] or r[1]}({r[1]}) {_fmt_ts_short(r[3])}"
                for r in active_rows
            ]
            parts.append("[장비Active] " + " | ".join(items))
        if hist_rows:
            items = [
                f"L{r[0]} {_compact_event_msg(r[2])}({r[1]}) {_fmt_ts_short(r[3])}"
                for r in hist_rows
            ]
            parts.append(f"[장비이력24h {len(hist_rows)}건] " + " | ".join(items))
        return "\n".join(parts)
    except Exception:
        logger.debug("_fetch_device_context_sync failed for ip=%s", machine_ip)
        return ""


async def enrich_bundle_for_webhook(bundle: str, machine_ip: str) -> str:
    """webhook 번들에 장비별 DB 컨텍스트를 비동기로 보충한다."""
    loop = asyncio.get_event_loop()
    ctx = await loop.run_in_executor(None, _fetch_device_context_sync, machine_ip)
    if ctx:
        return bundle + "\n" + ctx
    return bundle


def _annotate_bundle(bundle: str) -> str:
    """이력 라인을 분석해 코드-사이드 [패턴]/[근본원인] 힌트를 번들 끝에 추가한다.

    두 가지 이력 포맷 모두 지원:
      - DB 번들: "L{lvl} 장{mch} {ts} {msg}"  (장 접두어 있음)
      - 시나리오:  "L{lvl} {hostname} {ts} {msg}" (장 접두어 없음)
    """
    annotations: list[str] = []
    lines = bundle.splitlines()
    hist_line = next((ln for ln in lines if ln.startswith("[이력")), "")
    active_line = next((ln for ln in lines if ln.startswith("[Active")), "")

    has_root_cause = "[ROOT CAUSE]" in bundle

    # ── ROOT CAUSE 장비명 추출 → [근본원인] 주석 ────────────────────────────
    if has_root_cause:
        for segment in active_line.split("|"):
            if "[ROOT CAUSE]" in segment:
                rc_m = re.search(r"L\d+\s+(\S+)\(", segment)
                if rc_m:
                    annotations.append(f"[근본원인] {rc_m.group(1)} — 근본 원인 장비")
                break

    # ── [예외시간] → [패턴] 예외시간 주석 ──────────────────────────────────
    if "[예외시간]" in bundle:
        annotations.append("[패턴] 예외시간")

    if hist_line and "없음" not in hist_line:
        devices = re.findall(r"L\d+\s+(?:장)?(\S+)", hist_line)
        unique_devices = list(dict.fromkeys(devices))

        # ── 등급 악화: 같은 장비에서 레벨 번호 감소 (L2→L1 = 심각도 상승) — 1순위 ──
        grade_escalation = False
        if not has_root_cause:
            level_items = re.findall(r"L(\d+)\s+(?:장)?(\S+)", hist_line)
            device_levels: dict[str, list[int]] = {}
            for lvl, dev in level_items:
                device_levels.setdefault(dev, []).append(int(lvl))
            for dev, levels in device_levels.items():
                if len(levels) >= 2 and all(
                    levels[i] > levels[i + 1] for i in range(len(levels) - 1)
                ):
                    seq = "→".join(f"L{l}" for l in levels)
                    annotations.append(f"[패턴] 악화 — 장애 등급 {seq} ({dev})")
                    grade_escalation = True
                    break

        # ── 이용률 수치 추세 — 2순위 (등급 악화·ROOT CAUSE 없을 때) ──────────
        util_trend = False
        if not grade_escalation and not has_root_cause:
            pcts = [
                float(m)
                for m in re.findall(r"이용률\s*(?:초과\()?(\d+(?:\.\d+)?)%", hist_line)
            ]
            if len(pcts) >= 2:
                seq = "%→".join(str(int(p)) if p == int(p) else str(p) for p in pcts) + "%"
                if all(pcts[i] < pcts[i + 1] for i in range(len(pcts) - 1)):
                    annotations.append(f"[패턴] 악화 — 이용률 {seq}")
                    util_trend = True
                elif all(pcts[i] > pcts[i + 1] for i in range(len(pcts) - 1)):
                    annotations.append(f"[패턴] 개선 — 이용률 {seq}")
                    util_trend = True

        # ── 동일 장비 / 산발 — 등급 악화·이용률 추세·ROOT CAUSE 없을 때만 ─────
        if not grade_escalation and not util_trend and not has_root_cause:
            if len(devices) >= 2 and len(unique_devices) == 1:
                annotations.append(f"[패턴] 동일 장비 집중 발생 ({unique_devices[0]})")
            elif len(unique_devices) >= 3:
                annotations.append(f"[패턴] 산발 ({len(unique_devices)}대 분산)")

    if not annotations:
        return bundle
    return bundle + "\n" + "\n".join(annotations)


_SMS_SYSTEM_PROMPT = (
    "당신은 NMS 알람 SMS 문자메시지 작성 전문가입니다. "
    "규칙: ①별표·샵·대시 등 마크다운 기호 사용 절대 금지. "
    "②한 문장 또는 두 문장 이내. "
    "③장비명, 이벤트명, 발생/변경/복구 상태 반드시 포함. "
    "예시: 'IDC_CORE_RTR_1(10.1.1.1) CPU이용률초과 발생. 긴급 조치 필요.'"
)


async def generate_alarm_message(bundle: str, msg_length_limit: int = 0) -> str:
    """NC_NOTI 알람 이벤트 번들 → SMS/메일 본문 문자열 생성."""
    base = analyze_llm_base_url()
    model = analyze_llm_model_name()
    url = f"{base}/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _SMS_SYSTEM_PROMPT},
            {"role": "user", "content": bundle},
        ],
        "temperature": 0,
        "max_tokens": 120,
    }
    async with _get_llm_lock():
        async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            body = resp.json()
    text = body["choices"][0]["message"]["content"].strip()
    # 마크다운 기호 제거 (모델이 규칙을 무시할 경우 방어)
    text = re.sub(r"[*#`]", "", text).strip()
    if msg_length_limit > 0:
        encoded = text.encode("utf-8")
        if len(encoded) > msg_length_limit:
            text = encoded[:msg_length_limit].decode("utf-8", errors="ignore").strip()
    return text


def parse_actions(text: str) -> list[str]:
    """Extract recommended actions from LLM reply containing [권장 조치] section."""
    m = _ACTIONS_RE.search(text)
    if not m:
        return []
    raw = m.group(1)
    actions = []
    for line in raw.splitlines():
        line = re.sub(r"^\d+\.\s*", "", line).strip()
        if line:
            actions.append(line)
    return actions


async def _llm_interpret(user_text: str, bundle: str) -> str:
    """POST to analysis LLM directly (bypasses NAT ReAct). English response."""
    base = analyze_llm_base_url()
    model = analyze_llm_model_name()
    url = f"{base}/chat/completions"
    temp = nat_chat_temperature()

    annotated = _annotate_bundle(bundle)

    # RAG: 이벤트코드/장비명 관련 참조 문서를 컨텍스트 앞에 주입 (없으면 빈 문자열)
    rag_ctx = _rag_get_context(user_text, top_k=3)
    if rag_ctx:
        logger.info("RAG context injected (%d chars)", len(rag_ctx))

    user_msg = f"{rag_ctx}{annotated}\n\n[Question] {user_text}" if rag_ctx else f"{annotated}\n\n[Question] {user_text}"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        "temperature": temp,
        "max_tokens": 500,
    }

    async with _get_llm_lock():
        async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            body = resp.json()

    usage = body.get("usage", {})
    logger.info(
        "interpret-tier LLM ok: prompt_tokens=%s completion_tokens=%s",
        usage.get("prompt_tokens"),
        usage.get("completion_tokens"),
    )
    return body["choices"][0]["message"]["content"]


async def try_interpret_tier(text: str) -> str | None:
    """NMS 키워드 감지 시 DB 번들 + LLM 해석 반환. 비NMS·실패 시 None (NAT fall-through)."""
    if not _is_nms_query(text):
        logger.debug("interpret-tier miss (no NMS keyword): %s", text[:60])
        return None

    loop = asyncio.get_event_loop()
    try:
        bundle, total_rows = await loop.run_in_executor(None, _fetch_bundle_compact)
    except Exception:
        logger.exception("interpret-tier DB bundle error — falling through")
        return None

    logger.info("interpret-tier bundle: total_rows=%s text=%s", total_rows, text[:60])

    try:
        reply = await _llm_interpret(text, bundle)
        return reply
    except Exception:
        logger.exception("interpret-tier LLM error — falling through")
        return None
