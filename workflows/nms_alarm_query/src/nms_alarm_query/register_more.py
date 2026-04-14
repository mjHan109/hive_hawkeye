"""
추가 NMS 조회 툴 (집계·조치·통보·스냅샷·시스템·가동률·성능).

``register.py`` 가 로드될 때 함께 임포트되어 ``@register_function`` 이 등록된다.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any

from nat.builder.builder import Builder
from nat.cli.register_workflow import register_function
from nat.data_models.function import FunctionBaseConfig
from pydantic import Field

from nms_alarm_query.nms_db.display import build_pseudo_trace_summary_ko
from nms_alarm_query.nms_db.scope import mch_scope_params as _mch_scope_params
from nms_alarm_query.nms_db.session import rows_to_json_text
from nms_alarm_query.nms_db.session import run_query
from nms_alarm_query.nms_db.sql_extended import pick_dialect
from nms_alarm_query.nms_db.sql_extended import sql_event_by_id_mysql
from nms_alarm_query.nms_db.sql_extended import sql_event_by_id_oracle
from nms_alarm_query.nms_db.sql_extended import sql_noti_mail_by_event_mysql
from nms_alarm_query.nms_db.sql_extended import sql_noti_mail_by_event_oracle
from nms_alarm_query.nms_db.sql_extended import sql_perf_r_if_by_mch_mysql
from nms_alarm_query.nms_db.sql_extended import sql_perf_r_if_by_mch_oracle
from nms_alarm_query.nms_db.sql_templates import pick_recent_critical_keyset_sql
from nms_alarm_query.nms_db.sql_extended import sql_availa_fault_recent_mysql
from nms_alarm_query.nms_db.sql_extended import sql_availa_fault_recent_oracle
from nms_alarm_query.nms_db.sql_extended import sql_event_uact_history_mysql
from nms_alarm_query.nms_db.sql_extended import sql_event_uact_history_oracle
from nms_alarm_query.nms_db.sql_extended import sql_mch_core_mysql
from nms_alarm_query.nms_db.sql_extended import sql_mch_core_oracle
from nms_alarm_query.nms_db.sql_extended import sql_mch_if_snapshot_mysql
from nms_alarm_query.nms_db.sql_extended import sql_mch_if_snapshot_oracle
from nms_alarm_query.nms_db.sql_extended import sql_mch_ui_row_mysql
from nms_alarm_query.nms_db.sql_extended import sql_mch_ui_row_oracle
from nms_alarm_query.nms_db.sql_extended import sql_month_by_type_critical_mysql
from nms_alarm_query.nms_db.sql_extended import sql_month_by_type_critical_oracle
from nms_alarm_query.nms_db.sql_extended import sql_noti_sms_by_event_mysql
from nms_alarm_query.nms_db.sql_extended import sql_noti_sms_by_event_oracle
from nms_alarm_query.nms_db.sql_extended import sql_noti_sms_req_by_event_mysql
from nms_alarm_query.nms_db.sql_extended import sql_noti_sms_req_by_event_oracle
from nms_alarm_query.nms_db.sql_extended import sql_perf_r_mch_recent_mysql
from nms_alarm_query.nms_db.sql_extended import sql_perf_r_mch_recent_oracle
from nms_alarm_query.nms_db.sql_extended import sql_sys_event_recent_mysql
from nms_alarm_query.nms_db.sql_extended import sql_sys_event_recent_oracle
from nms_alarm_query.nms_db.sql_extended import sql_week_compare_critical_mysql
from nms_alarm_query.nms_db.sql_extended import sql_week_compare_critical_oracle
from nms_alarm_query.register import effective_critical_event_level
from nms_alarm_query.register import resolve_event_levels_from_params

logger = logging.getLogger(__name__)


def _parse_json(params_json: str) -> dict[str, Any]:
    raw = (params_json or "").strip()
    if not raw:
        raise ValueError("params_json 이 비었습니다.")
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("JSON 객체여야 합니다.")
        return data
    except json.JSONDecodeError as e:
        raise ValueError(f"JSON 파싱 실패: {e}") from e


# ---------------------------------------------------------------------------
# aggregate_critical_alarms
# ---------------------------------------------------------------------------
class AggregateCriticalAlarmsConfig(FunctionBaseConfig, name="aggregate_critical_alarms"):
    critical_event_level: int = Field(default=1, ge=1, le=99)
    max_rows: int = Field(default=200, ge=1, le=2000)


@register_function(config_type=AggregateCriticalAlarmsConfig)
async def register_aggregate_critical_alarms(
    config: AggregateCriticalAlarmsConfig,
    _builder: Builder,
):
    async def aggregate_critical_alarms(params_json: str) -> str:
        """긴급 이력 집계. params_json: {{"mode":"week_compare"}} 또는 {{"mode":"month_by_type","year":2026,"month":3}}.
        선택: **event_levels** — ``[1,2]`` 등 여러 EVENT_LEVEL (긴급+높음 등, 본 PoC 기본)."""
        raw = (params_json or "").strip()
        data = _parse_json(raw) if raw else {}
        mode = (data.get("mode") or "week_compare").strip().lower()
        levels = resolve_event_levels_from_params(data, config.critical_event_level)
        now = datetime.now(UTC)

        if mode == "week_compare":
            w1_end = now
            w1_start = now - timedelta(days=7)
            w2_end = w1_start
            w2_start = now - timedelta(days=14)
            sql = pick_dialect(sql_week_compare_critical_mysql(), sql_week_compare_critical_oracle())
            params = {
                "_event_levels": levels,
                "w1_start": w1_start,
                "w1_end": w1_end,
                "w2_start": w2_start,
                "w2_end": w2_end,
            }
            rows = run_query(sql, params)
            return rows_to_json_text(rows, truncated=False, kind="analytics_compare")

        if mode == "month_by_type":
            y = int(data.get("year", now.year))
            mo = int(data.get("month", now.month))
            month_start = datetime(y, mo, 1, tzinfo=UTC)
            if mo == 12:
                month_end = datetime(y + 1, 1, 1, tzinfo=UTC)
            else:
                month_end = datetime(y, mo + 1, 1, tzinfo=UTC)
            if month_end > now:
                month_end = now
            sql = pick_dialect(sql_month_by_type_critical_mysql(), sql_month_by_type_critical_oracle())
            params = {
                "_event_levels": levels,
                "month_start": month_start,
                "month_end": month_end,
                "max_rows": config.max_rows,
            }
            rows = run_query(sql, params)
            truncated = len(rows) >= config.max_rows
            extra = {"period": {"year": y, "month": mo}}
            return rows_to_json_text(rows, truncated=truncated, kind="analytics_month_type", extra=extra)

        raise ValueError('mode 는 "week_compare" 또는 "month_by_type" 만 지원합니다.')

    yield aggregate_critical_alarms


# ---------------------------------------------------------------------------
# get_event_uact_history
# ---------------------------------------------------------------------------
class GetEventUactHistoryConfig(FunctionBaseConfig, name="get_event_uact_history"):
    max_rows: int = Field(default=50, ge=1, le=500)


@register_function(config_type=GetEventUactHistoryConfig)
async def register_get_event_uact_history(
    config: GetEventUactHistoryConfig,
    _builder: Builder,
):
    async def get_event_uact_history(params_json: str) -> str:
        """이벤트 조치 이력. params_json: {{"event_id": 123}}."""
        data = _parse_json(params_json)
        if "event_id" not in data:
            raise ValueError("event_id 가 필요합니다.")
        eid = int(data["event_id"])
        sql = pick_dialect(sql_event_uact_history_mysql(), sql_event_uact_history_oracle())
        rows = run_query(sql, {"event_id": eid, "max_rows": config.max_rows})
        truncated = len(rows) >= config.max_rows
        return rows_to_json_text(rows, truncated=truncated, kind="uact_hist")

    yield get_event_uact_history


# ---------------------------------------------------------------------------
# get_notifications_for_event
# ---------------------------------------------------------------------------
class GetNotificationsForEventConfig(FunctionBaseConfig, name="get_notifications_for_event"):
    max_rows: int = Field(default=50, ge=1, le=200)


@register_function(config_type=GetNotificationsForEventConfig)
async def register_get_notifications_for_event(
    config: GetNotificationsForEventConfig,
    _builder: Builder,
):
    async def get_notifications_for_event(params_json: str) -> str:
        """문자 발송 이력 + 통보 요청(동일 EVENT_ID). params_json: {{"event_id": 123}}."""
        data = _parse_json(params_json)
        if "event_id" not in data:
            raise ValueError("event_id 가 필요합니다.")
        eid = int(data["event_id"])
        lim = config.max_rows
        merged: list[dict[str, Any]] = []
        sql_sms = pick_dialect(sql_noti_sms_by_event_mysql(), sql_noti_sms_by_event_oracle())
        for r in run_query(sql_sms, {"event_id": eid, "max_rows": lim}):
            x = dict(r)
            x["_channel"] = "SMS_HIST"
            merged.append(x)
        sql_req = pick_dialect(sql_noti_sms_req_by_event_mysql(), sql_noti_sms_req_by_event_oracle())
        for r in run_query(sql_req, {"event_id": eid, "max_rows": lim}):
            x = dict(r)
            x["_channel"] = "SMS_REQ"
            merged.append(x)
        truncated = len(merged) >= lim * 2
        return rows_to_json_text(merged, truncated=truncated, kind="noti_mixed")

    yield get_notifications_for_event


# ---------------------------------------------------------------------------
# get_mch_snapshot
# ---------------------------------------------------------------------------
class GetMchSnapshotConfig(FunctionBaseConfig, name="get_mch_snapshot"):
    max_rows: int = Field(default=100, ge=1, le=500)


@register_function(config_type=GetMchSnapshotConfig)
async def register_get_mch_snapshot(
    config: GetMchSnapshotConfig,
    _builder: Builder,
):
    async def get_mch_snapshot(params_json: str) -> str:
        """장비 MCH_INFO·MCH_UI_INFO·인터페이스 상태. params_json: {{"mch_id": 1}}."""
        data = _parse_json(params_json)
        if "mch_id" not in data:
            raise ValueError("mch_id 가 필요합니다.")
        mid = int(data["mch_id"])
        rows: list[dict[str, Any]] = []
        for mysql_f, ora_f in (
            (sql_mch_core_mysql, sql_mch_core_oracle),
            (sql_mch_ui_row_mysql, sql_mch_ui_row_oracle),
        ):
            sql = pick_dialect(mysql_f(), ora_f())
            rows.extend(run_query(sql, {"mch_id": mid}))
        sql_if = pick_dialect(sql_mch_if_snapshot_mysql(), sql_mch_if_snapshot_oracle())
        rows.extend(run_query(sql_if, {"mch_id": mid, "max_rows": config.max_rows}))
        return rows_to_json_text(rows, truncated=False, kind="mch_snapshot")

    yield get_mch_snapshot


# ---------------------------------------------------------------------------
# get_sys_events_recent
# ---------------------------------------------------------------------------
class GetSysEventsRecentConfig(FunctionBaseConfig, name="get_sys_events_recent"):
    default_hours: int = Field(default=24, ge=1, le=168)
    max_rows: int = Field(default=80, ge=1, le=500)


@register_function(config_type=GetSysEventsRecentConfig)
async def register_get_sys_events_recent(
    config: GetSysEventsRecentConfig,
    _builder: Builder,
):
    async def get_sys_events_recent(params_json: str) -> str:
        """솔루션 시스템 이벤트. params_json: {{}} 또는 {{"hours":24}}."""
        raw = (params_json or "").strip()
        data = _parse_json(raw) if raw else {}
        hrs = int(data.get("hours", config.default_hours))
        hrs = max(1, min(168, hrs))
        ws = datetime.now(UTC) - timedelta(hours=hrs)
        sql = pick_dialect(sql_sys_event_recent_mysql(), sql_sys_event_recent_oracle())
        rows = run_query(sql, {"window_start": ws, "max_rows": config.max_rows})
        truncated = len(rows) >= config.max_rows
        return rows_to_json_text(rows, truncated=truncated, kind="sys_event")

    yield get_sys_events_recent


# ---------------------------------------------------------------------------
# get_availa_fault_recent
# ---------------------------------------------------------------------------
class GetAvailaFaultRecentConfig(FunctionBaseConfig, name="get_availa_fault_recent"):
    default_hours: int = Field(default=168, ge=1, le=720)
    max_rows: int = Field(default=100, ge=1, le=500)


@register_function(config_type=GetAvailaFaultRecentConfig)
async def register_get_availa_fault_recent(
    config: GetAvailaFaultRecentConfig,
    _builder: Builder,
):
    async def get_availa_fault_recent(params_json: str) -> str:
        """가동률 장애 이력. params_json: {{}} 또는 {{"hours":168}}."""
        raw = (params_json or "").strip()
        data = _parse_json(raw) if raw else {}
        hrs = int(data.get("hours", config.default_hours))
        hrs = max(1, min(720, hrs))
        ws = datetime.now(UTC) - timedelta(hours=hrs)
        sql = pick_dialect(sql_availa_fault_recent_mysql(), sql_availa_fault_recent_oracle())
        rows = run_query(sql, {"window_start": ws, "max_rows": config.max_rows})
        truncated = len(rows) >= config.max_rows
        return rows_to_json_text(rows, truncated=truncated, kind="availa_fault")

    yield get_availa_fault_recent


# ---------------------------------------------------------------------------
# get_perf_mch_recent
# ---------------------------------------------------------------------------
class GetPerfMchRecentConfig(FunctionBaseConfig, name="get_perf_mch_recent"):
    default_hours: int = Field(default=6, ge=1, le=168)
    max_rows: int = Field(default=40, ge=1, le=200)


@register_function(config_type=GetPerfMchRecentConfig)
async def register_get_perf_mch_recent(
    config: GetPerfMchRecentConfig,
    _builder: Builder,
):
    async def get_perf_mch_recent(params_json: str) -> str:
        """장비 성능 Raw (PERF_R_MCH). params_json: {{"mch_id":1,"hours":6}}."""
        data = _parse_json(params_json)
        if "mch_id" not in data:
            raise ValueError("mch_id 가 필요합니다.")
        mid = int(data["mch_id"])
        hrs = int(data.get("hours", config.default_hours))
        hrs = max(1, min(168, hrs))
        ws = datetime.now(UTC) - timedelta(hours=hrs)
        sql = pick_dialect(sql_perf_r_mch_recent_mysql(), sql_perf_r_mch_recent_oracle())
        rows = run_query(sql, {"mch_id": mid, "window_start": ws, "max_rows": config.max_rows})
        truncated = len(rows) >= config.max_rows
        return rows_to_json_text(rows, truncated=truncated, kind="perf_mch")

    yield get_perf_mch_recent


# ---------------------------------------------------------------------------
# get_recent_critical_alarms_keyset
# ---------------------------------------------------------------------------
class GetRecentCriticalAlarmsKeysetConfig(FunctionBaseConfig, name="get_recent_critical_alarms_keyset"):
    critical_event_level: int = Field(default=1, ge=1, le=99)
    default_limit: int = Field(default=10, ge=1, le=200)
    max_limit: int = Field(default=100, ge=1, le=1000)


@register_function(config_type=GetRecentCriticalAlarmsKeysetConfig)
async def register_get_recent_critical_alarms_keyset(
    config: GetRecentCriticalAlarmsKeysetConfig,
    _builder: Builder,
):
    async def get_recent_critical_alarms_keyset(
        hours: int,
        limit: int = 0,
        event_levels: list[int] | None = None,
        cursor_occur_dt: str | None = None,
        cursor_event_id: int | None = None,
    ) -> str:
        """긴급 이벤트 이력 — OFFSET 없이 커서(키셋) 페이징.

        인자는 필드 이름 그대로(``params_json`` 래핑 없음): ``hours`` (필수),
        ``limit`` (선택, 0이면 서버 기본), ``event_levels`` (선택),
        ``cursor_occur_dt`` / ``cursor_event_id`` (이전 응답 pagination 에서 이어 보기).
        """
        data: dict[str, Any] = {"hours": int(hours)}
        if limit > 0:
            data["limit"] = limit
        if event_levels is not None:
            data["event_levels"] = event_levels
        if cursor_occur_dt:
            data["cursor_occur_dt"] = cursor_occur_dt
        if cursor_event_id is not None:
            data["cursor_event_id"] = cursor_event_id
        hrs = max(1, min(24, int(data["hours"])))
        lim = int(data.get("limit", config.default_limit))
        lim = max(1, min(config.max_limit, lim))
        ws = datetime.now(UTC) - timedelta(hours=hrs)
        levels = resolve_event_levels_from_params(data, config.critical_event_level)

        cursor_occur_dt = None
        cursor_event_id = None
        if "cursor_occur_dt" in data and data["cursor_occur_dt"]:
            from datetime import timezone
            raw_dt = str(data["cursor_occur_dt"])
            parsed = datetime.fromisoformat(raw_dt.replace("Z", "+00:00"))
            cursor_occur_dt = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        if "cursor_event_id" in data and data["cursor_event_id"] is not None:
            cursor_event_id = int(data["cursor_event_id"])

        params: dict[str, Any] = {
            "_event_levels": levels,
            "window_start": ws,
            "cursor_occur_dt": cursor_occur_dt,
            "cursor_event_id": cursor_event_id,
            "page_limit": lim,
        }
        params.update(_mch_scope_params())
        sql = pick_recent_critical_keyset_sql()
        rows = run_query(sql, params)
        has_more = len(rows) >= lim

        next_cursor_dt = None
        next_cursor_id = None
        if rows:
            last = rows[-1]
            last_dt = last.get("OCCUR_DT") or last.get("occur_dt")
            last_id = last.get("EVENT_ID") or last.get("event_id")
            if last_dt is not None:
                next_cursor_dt = str(last_dt)
            if last_id is not None:
                next_cursor_id = int(last_id)

        pagination = {
            "kind": "keyset",
            "hours": hrs,
            "limit": lim,
            "has_more": has_more,
            "cursor_occur_dt": next_cursor_dt,
            "cursor_event_id": next_cursor_id,
        }
        return rows_to_json_text(rows, truncated=False, kind="event_hist", extra={"pagination": pagination})

    yield get_recent_critical_alarms_keyset


# ---------------------------------------------------------------------------
# get_corr_if_perf
# ---------------------------------------------------------------------------
class GetCorrIfPerfConfig(FunctionBaseConfig, name="get_corr_if_perf"):
    default_before_minutes: int = Field(default=30, ge=1, le=1440)
    default_after_minutes: int = Field(default=60, ge=1, le=1440)
    max_rows: int = Field(default=120, ge=1, le=1000)


@register_function(config_type=GetCorrIfPerfConfig)
async def register_get_corr_if_perf(
    config: GetCorrIfPerfConfig,
    _builder: Builder,
):
    async def get_corr_if_perf(params_json: str) -> str:
        """알람 시간창 → PERF_R_IF 인터페이스 성능 연관 분석 (읽기 전용).

        event_id 기반:
          params_json: {{"event_id":123}} — EVENT_HIST 에서 MCH_ID·OCCUR_DT 조회 후 시간창 생성.
          선택: {{"event_id":123,"before_minutes":30,"after_minutes":60}}

        mch_id + 명시적 시간창:
          params_json: {{"mch_id":1,"window_start_iso":"2026-03-31T09:00:00","window_end_iso":"2026-03-31T11:00:00"}}
        """
        data = _parse_json(params_json)

        before_min = int(data.get("before_minutes", config.default_before_minutes))
        after_min = int(data.get("after_minutes", config.default_after_minutes))

        if "event_id" in data:
            eid = int(data["event_id"])
            ev_sql = pick_dialect(sql_event_by_id_mysql(), sql_event_by_id_oracle())
            ev_rows = run_query(ev_sql, {"event_id": eid})
            if not ev_rows:
                raise ValueError(f"EVENT_ID {eid} 를 찾을 수 없습니다.")
            er = {k.upper(): v for k, v in ev_rows[0].items()}
            mch_id = int(er["MCH_ID"])
            occur_dt = er["OCCUR_DT"]
            if occur_dt is None:
                raise ValueError(f"EVENT_ID {eid} 의 OCCUR_DT 가 NULL 입니다.")
            if hasattr(occur_dt, "tzinfo") and occur_dt.tzinfo is None:
                occur_dt = occur_dt.replace(tzinfo=UTC)
            window_start = occur_dt - timedelta(minutes=before_min)
            window_end = occur_dt + timedelta(minutes=after_min)
        elif "mch_id" in data and "window_start_iso" in data and "window_end_iso" in data:
            mch_id = int(data["mch_id"])
            window_start = datetime.fromisoformat(str(data["window_start_iso"]).replace("Z", "+00:00"))
            window_end = datetime.fromisoformat(str(data["window_end_iso"]).replace("Z", "+00:00"))
            if window_start.tzinfo is None:
                window_start = window_start.replace(tzinfo=UTC)
            if window_end.tzinfo is None:
                window_end = window_end.replace(tzinfo=UTC)
        else:
            raise ValueError(
                '"event_id" 또는 ("mch_id" + "window_start_iso" + "window_end_iso") 가 필요합니다.'
            )

        sql = pick_dialect(sql_perf_r_if_by_mch_mysql(), sql_perf_r_if_by_mch_oracle())
        rows = run_query(
            sql,
            {
                "mch_id": mch_id,
                "window_start": window_start,
                "window_end": window_end,
                "max_rows": config.max_rows,
            },
        )
        truncated = len(rows) >= config.max_rows
        meta = {
            "mch_id": mch_id,
            "window_start_iso": window_start.isoformat(),
            "window_end_iso": window_end.isoformat(),
        }
        return rows_to_json_text(rows, truncated=truncated, kind="corr_if_perf", extra={"pagination": meta})

    yield get_corr_if_perf


# ---------------------------------------------------------------------------
# get_mail_send_history
# ---------------------------------------------------------------------------
class GetMailSendHistoryConfig(FunctionBaseConfig, name="get_mail_send_history"):
    default_hours: int = Field(default=24, ge=1, le=720)
    max_rows: int = Field(default=100, ge=1, le=1000)


@register_function(config_type=GetMailSendHistoryConfig)
async def register_get_mail_send_history(
    config: GetMailSendHistoryConfig,
    _builder: Builder,
):
    async def get_mail_send_history(params_json: str) -> str:
        """메일 발송 이력 (NOTI_MAIL_SEND_HIST) — 시간 범위 기반 (EVENT_ID 없음).
        params_json: {{}} 또는 {{"hours":24}}."""
        raw = (params_json or "").strip()
        data = _parse_json(raw) if raw else {}
        hrs = int(data.get("hours", config.default_hours))
        hrs = max(1, min(720, hrs))
        ws = datetime.now(UTC) - timedelta(hours=hrs)
        sql = pick_dialect(sql_noti_mail_by_event_mysql(), sql_noti_mail_by_event_oracle())
        rows = run_query(sql, {"window_start": ws, "max_rows": config.max_rows})
        truncated = len(rows) >= config.max_rows
        return rows_to_json_text(rows, truncated=truncated, kind="noti_mail")

    yield get_mail_send_history


# ---------------------------------------------------------------------------
# get_nms_log_pseudo_trace
# ---------------------------------------------------------------------------
class GetNmsLogPseudoTraceConfig(FunctionBaseConfig, name="get_nms_log_pseudo_trace"):
    log_root: str = Field(
        default="",
        description="NC_WriteLog 루트 디렉터리 (빈 문자열이면 NMS_LOG_ROOT 환경변수 사용)",
    )
    log_file_globs: list[str] = Field(
        default_factory=list,
        description=(
            "log_root 아래 plain .log 파일 glob 목록 (예: *NC_NOTI*.log). "
            "비어 있으면 NMS_LOG_FILE_GLOBS 환경변수(쉼표 구분) 또는 기본 *NC_NOTI*.log"
        ),
    )
    max_lines_per_file: int = Field(default=200000, ge=1000, le=5000000)
    read_timeout_s: float = Field(default=10.0, ge=1.0, le=120.0)
    default_window_minutes: int = Field(default=15, ge=1, le=1440)


@register_function(config_type=GetNmsLogPseudoTraceConfig)
async def register_get_nms_log_pseudo_trace(
    config: GetNmsLogPseudoTraceConfig,
    _builder: Builder,
):
    async def get_nms_log_pseudo_trace(params_json: str) -> str:
        """NC_WriteLog 파일에서 특정 EventID 의 처리 타임라인(pseudo-trace)을 조회한다 (읽기 전용).

        params_json 필드:
          - event_id (필수): EventID 번호 (문자열 또는 정수)
          - occur_dt (선택): 알람 발생 시각 "YYYY-MM-DD HH:MM:SS.mmm"; window_start 없을 때 ±window_minutes 창 계산
          - window_start (선택): 검색 시작 "YYYY-MM-DD HH:MM:SS.mmm" (occur_dt 보다 우선)
          - window_end (선택): 검색 종료 (없으면 window_start + default_window_minutes)
          - window_minutes (선택): 창 크기(분), 기본 설정값 사용

        예 (occur_dt 기반): {{"event_id": "18", "occur_dt": "2026-04-01 14:30:21.047", "window_minutes": 15}}
        예 (명시 창): {{"event_id": "18", "window_start": "2026-04-01 14:30:00.000", "window_end": "2026-04-01 14:35:00.000"}}
        """
        import json as _json

        from nms_alarm_query.nms_log.parser import scan_log_trace

        data = _parse_json(params_json)
        if "event_id" not in data:
            raise ValueError("event_id 가 필요합니다.")

        eid = str(data["event_id"]).strip()
        win_min = int(data.get("window_minutes", config.default_window_minutes))
        win_min = max(1, min(1440, win_min))

        def _to_dt(s: str) -> datetime:
            for fmt in (
                "%Y-%m-%d %H:%M:%S.%f",
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S.%f",
                "%Y-%m-%dT%H:%M:%S",
            ):
                try:
                    return datetime.strptime(s.strip(), fmt)
                except ValueError:
                    continue
            raise ValueError(f"날짜 형식을 인식할 수 없습니다: {s!r}")

        if "window_start" in data and data["window_start"]:
            ws = _to_dt(str(data["window_start"]))
            we = _to_dt(str(data["window_end"])) if data.get("window_end") else ws + timedelta(minutes=win_min)
        elif "occur_dt" in data and data["occur_dt"]:
            odt = _to_dt(str(data["occur_dt"]))
            ws = odt - timedelta(minutes=win_min)
            we = odt + timedelta(minutes=win_min)
        else:
            raise ValueError("window_start 또는 occur_dt 가 필요합니다.")

        root = config.log_root or None
        globs = config.log_file_globs if config.log_file_globs else None

        trace = scan_log_trace(
            event_id=eid,
            window_start=ws,
            window_end=we,
            log_root=root,
            file_globs=globs,
            max_lines=config.max_lines_per_file,
            timeout_s=config.read_timeout_s,
        )

        summary = build_pseudo_trace_summary_ko(trace)
        payload: dict[str, Any] = {"summary_ko": summary, **trace}
        return _json.dumps(payload, ensure_ascii=False, default=str)

    yield get_nms_log_pseudo_trace
