"""알람 조회 결과를 사용자·에이전트가 읽기 쉬운 한국어 요약으로 보조한다."""

from __future__ import annotations

import re
from typing import Any
from typing import Literal

Kind = Literal[
    "auto",
    "event_hist",
    "event_state",
    "count_by_type",
    "analytics_compare",
    "analytics_month_type",
    "uact_hist",
    "noti_mixed",
    "noti_mail",
    "mch_snapshot",
    "sys_event",
    "availa_fault",
    "perf_mch",
    "corr_if_perf",
]


def refine_event_msg(msg: str | None) -> str:
    """DB 원문 메시지를 짧고 읽기 쉽게 (휴리스틱, 미매칭 시 원문 유지)."""
    if not msg:
        return ""
    m = str(msg).strip()

    # 이용률: "이용률 입력(%) 이벤트:현재[x%] 기준[y%][초과]" → 한 줄 요약
    u = re.search(
        r"이용률\s*입력\(%\)\s*이벤트:\s*현재\[([0-9.]+)%\]\s*기준\[([0-9.]+)%\]\[초과\]",
        m,
    )
    if u:
        return f"이용률 {u.group(1)}% (기준 {u.group(2)}% 초과)"

    u2 = re.search(
        r"이용률\s*입력\(%\)\s*이벤트:\s*현재\[([0-9.]+)%\]\s*기준\[([0-9.]+)%\]",
        m,
    )
    if u2:
        return f"이용률 {u2.group(1)}% (기준 {u2.group(2)}%)"

    # 공백 과다 축소
    m = re.sub(r"\s+", " ", m)
    return m


def _fmt_dt(v: Any) -> str:
    if v is None:
        return ""
    s = str(v)
    if len(s) >= 19 and s[4] == "-" and s[10] == " ":
        return s[:19]
    return s


def _detect_kind(rows: list[dict[str, Any]]) -> Kind:
    if not rows:
        return "event_hist"
    k = rows[0].keys()
    if "equipment_type_cd" in k and "alarm_count" in k:
        return "count_by_type"
    if "FIRST_OCCUR_DT" in k or "LAST_OCCUR_DT" in k:
        return "event_state"
    return "event_hist"


def _line_event_hist(r: dict[str, Any], idx: int) -> str:
    eid = r.get("EVENT_ID", "")
    occ = _fmt_dt(r.get("OCCUR_DT"))
    dest = r.get("DEST_NM") or r.get("DEST_ID", "")
    lvl = r.get("EVENT_LEVEL", "")
    mch = r.get("MCH_ID", "")
    msg = refine_event_msg(r.get("EVENT_MSG"))
    dest_s = f"{dest}" if dest != "" else "—"
    return f"{idx}. **[{eid}]** {occ}  \n   · 장비: `{mch}`  · 위치: {dest_s}  · 레벨: **{lvl}**  \n   · {msg}"


def _line_event_state(r: dict[str, Any], idx: int) -> str:
    eid = r.get("EVENT_ID", "")
    first_d = _fmt_dt(r.get("FIRST_OCCUR_DT"))
    last_d = _fmt_dt(r.get("LAST_OCCUR_DT"))
    dest = r.get("DEST_NM") or r.get("DEST_ID", "")
    lvl = r.get("EVENT_LEVEL", "")
    mch = r.get("MCH_IP") or r.get("MCH_ID", "")
    msg = refine_event_msg(r.get("EVENT_MSG"))
    dest_s = f"{dest}" if dest != "" else "—"
    return (
        f"{idx}. **[{eid}]** 미복구  \n"
        f"   · 최초 {first_d} → 최종 {last_d}  \n"
        f"   · {dest_s} · `{mch}` · 레벨 **{lvl}**  \n"
        f"   · {msg}"
    )


def _line_count(r: dict[str, Any], idx: int) -> str:
    t = r.get("equipment_type_cd", "")
    n = r.get("alarm_count", "")
    return f"{idx}. 타입 코드 **`{t}`** → **{n}건**"


def build_summary_ko(
    rows: list[dict[str, Any]],
    *,
    truncated: bool,
    kind: Kind = "auto",
    page: dict[str, Any] | None = None,
) -> str:
    """표·콘솔용 한국어 블록 (에이전트가 최종 답변에 활용하기 쉬운 형태).

    ``page`` 는 ``get_recent_critical_alarms`` 페이지네이션 메타
    (``hours``, ``total_count``, ``offset``, ``limit``, ``has_more``) 를 담는다.
    """
    k = kind if kind != "auto" else _detect_kind(rows)
    lines: list[str] = []

    n = len(rows)
    if k == "analytics_compare" and n >= 1:
        r0 = rows[0]
        c1 = r0.get("cnt_this_window") or r0.get("CNT_THIS_WINDOW") or 0
        c2 = r0.get("cnt_prev_window") or r0.get("CNT_PREV_WINDOW") or 0
        lines.append("### 긴급 알람 7일 구간 비교")
        lines.append(f"- **최근 7일** 건수: **{c1}건**")
        lines.append(f"- **그 이전 7일** 건수: **{c2}건**")
        lines.append("")
        lines.append("동일 등급·조회 조건 기준 비교입니다.")
    elif k == "analytics_month_type":
        lines.append("### 이번 달(지정 구간) 장비 타입별 긴급 이력 건수")
        lines.append(f"타입 **{n}개**")
        lines.append("")
        for i, r in enumerate(rows, start=1):
            lines.append(_line_count(r, i))
            lines.append("")
    elif k == "uact_hist":
        lines.append("### 이벤트 조치 이력")
        lines.append(f"**{n}건**")
        lines.append("")
        for i, r in enumerate(rows, start=1):
            memo = (r.get("MEMO_DESC") or "")[:200]
            lines.append(
                f"{i}. {_fmt_dt(r.get('REG_DT'))} · 담당 `{r.get('USER_ID', '')}` · 유형 `{r.get('UACT_TYPE', '')}`  \n"
                f"   · {memo}"
            )
            lines.append("")
    elif k == "noti_mixed":
        lines.append("### 통보 이력 (문자 발송·전송 요청)")
        lines.append(f"총 **{n}건**")
        lines.append("")
        for i, r in enumerate(rows, start=1):
            ch = r.get("_channel", "?")
            one = {k: v for k, v in r.items() if not str(k).startswith("_")}
            lines.append(f"{i}. **[{ch}]** {_fmt_dt(r.get('REG_DT'))} · {str(one)[:420]}")
            lines.append("")
    elif k == "mch_snapshot":
        lines.append("### 장비·인터페이스 스냅샷")
        lines.append(f"**{n}건**")
        lines.append("")
        for i, r in enumerate(rows, start=1):
            parts = [f"{k}={v}" for k, v in list(r.items())[:12] if v is not None and str(v) != ""]
            lines.append(f"{i}. " + " · ".join(parts[:8]))
            lines.append("")
    elif k == "sys_event":
        lines.append("### 시스템(솔루션) 이벤트")
        lines.append(f"**{n}건**")
        lines.append("")
        for i, r in enumerate(rows, start=1):
            lines.append(
                f"{i}. {_fmt_dt(r.get('REG_DT'))} · L{r.get('EVENT_LEVEL')} · `{r.get('MODULE_NM')}`  \n"
                f"   · {(r.get('EVENT_MSG_SHORT') or r.get('EVENT_MSG') or '')[:180]}"
            )
            lines.append("")
    elif k == "availa_fault":
        lines.append("### 가동률·장애 이력")
        lines.append(f"**{n}건**")
        lines.append("")
        for i, r in enumerate(rows, start=1):
            lines.append(
                f"{i}. 장비 `{r.get('MCH_ID')}` · 이벤트 `{r.get('EVENT_ID')}` · "
                f"{_fmt_dt(r.get('REG_DT'))} · 장애시각={r.get('FAULT_TM')}"
            )
            lines.append("")
    elif k == "perf_mch":
        lines.append("### 장비 성능 (최근 구간)")
        lines.append(f"**{n}건**")
        lines.append("")
        for i, r in enumerate(rows, start=1):
            lines.append(
                f"{i}. {_fmt_dt(r.get('REG_DT'))} · CPU%={r.get('CPU_USE_PC')} · "
                f"MEM%={r.get('MEMORY_USE_PC')} · 응답={r.get('RESP_TIME')}"
            )
            lines.append("")
    elif k == "noti_mail":
        lines.append("### 메일 발송 이력")
        lines.append(f"**{n}건**" + (" (상한 도달)" if truncated else ""))
        lines.append("")
        for i, r in enumerate(rows, start=1):
            email = r.get("EMAIL", "")
            user = r.get("USER_NM") or r.get("USER_ID", "")
            title = str(r.get("TITLE", ""))[:60]
            result = r.get("RESULT", "")
            lines.append(
                f"{i}. {_fmt_dt(r.get('REG_DT'))} · `{email}` ({user}) · "
                f"제목: {title} · 결과: **{result}**"
            )
            lines.append("")
    elif k == "corr_if_perf":
        meta = page or {}
        mch = meta.get("mch_id", "?")
        ws_s = str(meta.get("window_start_iso", "?"))[:19]
        we_s = str(meta.get("window_end_iso", "?"))[:19]
        lines.append("### 인터페이스 성능 연관 분석")
        lines.append(f"MCH_ID=`{mch}`, 구간: {ws_s} ~ {we_s}")
        lines.append(f"**{n}건**" + (" (상한 도달)" if truncated else ""))
        lines.append("")
        for i, r in enumerate(rows, start=1):
            util_in = r.get("UTIL_IN_PC", "—")
            util_out = r.get("UTIL_OUT_PC", "—")
            if_id = r.get("IF_ID", "?")
            lines.append(
                f"{i}. {_fmt_dt(r.get('REG_DT'))} · IF_ID={if_id} · "
                f"입력이용률={util_in}% · 출력이용률={util_out}%"
            )
            lines.append("")
    elif k == "count_by_type":
        lines.append("### 장비 타입별 긴급 알람 건수")
        lines.append(f"총 **{n}개** 타입")
        lines.append("")
        for i, r in enumerate(rows, start=1):
            lines.append(_line_count(r, i))
            lines.append("")
    elif k == "event_state":
        lines.append("### 미복구 긴급 알람")
        lines.append(f"조회 **{n}건**")
        lines.append("")
        for i, r in enumerate(rows, start=1):
            lines.append(_line_event_state(r, i))
            lines.append("")
    else:
        # event_hist: 목록 본문 위주. 페이지·커서·구간 안내는 JSON pagination 에만 두고
        # summary_ko 에 넣지 않아 최종 답변에 메타가 반복되지 않게 한다.
        if page and page.get("kind") in ("keyset", "per_mch"):
            if n == 0:
                lines.append("조건에 맞는 긴급 이력이 없습니다.")
            else:
                for i, r in enumerate(rows, start=1):
                    lines.append(_line_event_hist(r, i))
                    lines.append("")
        elif page:
            hrs = page.get("hours", "?")
            total = int(page.get("total_count", 0))
            off = int(page.get("offset", 0))
            if total == 0:
                lines.append(f"지난 **{hrs}시간** 동안 조건에 맞는 긴급 이력이 **없습니다**.")
            elif n == 0:
                lines.append(
                    f"지난 **{hrs}시간** 동안 해당 조건 알람은 **총 {total}건**입니다. "
                    f"이번에 요청한 목록 구간에는 표시할 행이 없습니다."
                )
            else:
                for i, r in enumerate(rows, start=1):
                    lines.append(_line_event_hist(r, off + i))
                    lines.append("")
        else:
            lines.append("### 최근 구간 긴급 알람 이력")
            lines.append(f"표시 **{n}건**" + (" (상한 도달, 일부만)" if truncated else ""))
            lines.append("")
            for i, r in enumerate(rows, start=1):
                lines.append(_line_event_hist(r, i))
                lines.append("")

    if truncated and not page:
        lines.append("---")
        lines.append("> 상한에 도달해 일부만 조회했습니다. 기간을 줄이거나 조건을 좁혀 다시 조회하세요.")

    return "\n".join(lines)


def build_pseudo_trace_summary_ko(trace: dict[str, Any]) -> str:
    """NC_WriteLog pseudo-trace 결과를 에이전트용 한국어 요약 마크다운으로 변환한다."""
    eid = trace.get("event_id", "?")

    if not trace.get("ok"):
        code = trace.get("error_code", "UNKNOWN")
        msg = trace.get("error_message", "알 수 없는 오류")
        return f"### NMS 로그 타임라인 조회 실패\n오류: `{code}` — {msg}"

    steps: list[dict[str, Any]] = trace.get("steps") or []
    total_ms = trace.get("total_span_ms")

    lines: list[str] = []

    if not steps:
        lines.append(f"### NMS 로그 타임라인 (EventID {eid})")
        lines.append("조건에 맞는 로그 라인을 찾지 못했습니다.")
        for c in trace.get("caveats") or []:
            lines.append(f"> {c}")
        return "\n".join(lines)

    span_s = f" | 총 {total_ms:,.0f} ms" if total_ms is not None else ""
    lines.append(f"### NMS 로그 타임라인 (EventID {eid}{span_s})")
    lines.append(f"**{len(steps)}개** 단계")
    lines.append("")
    for s in steps:
        delta_s = f"+{s['delta_ms']} ms" if s.get("delta_ms") is not None else "—"
        lines.append(
            f"{s['order']}. `{s['ts']}` [{s['component']}]  ({delta_s})  \n"
            f"   {s['summary']}"
        )
        lines.append("")

    caveats: list[str] = trace.get("caveats") or []
    if caveats:
        lines.append("---")
        for c in caveats:
            lines.append(f"> {c}")

    return "\n".join(lines)


def build_tool_payload(
    rows: list[dict[str, Any]],
    *,
    truncated: bool,
    kind: Kind = "auto",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """툴 반환용: 요약을 앞에 두어 에이전트가 `summary_ko`를 우선 활용하도록 한다."""
    page = (extra or {}).get("pagination")
    summary = build_summary_ko(rows, truncated=truncated, kind=kind, page=page)
    out: dict[str, Any] = {
        "summary_ko": summary,
        "row_count": len(rows),
        "truncated": truncated,
        "rows": rows,
    }
    if extra:
        out.update(extra)
    return out
