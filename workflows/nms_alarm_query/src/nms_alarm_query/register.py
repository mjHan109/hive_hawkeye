"""
NeMo Agent Toolkit 등록: NMS 알람 조회 툴(본 모듈 + ``register_more``).

툴 이름(= 설정 ``_type``)은 파일·로그에서 그대로 식별 가능하도록 길게 유지한다.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any
from datetime import UTC
from datetime import datetime
from datetime import timedelta

from nat.builder.builder import Builder
from nat.cli.register_workflow import register_function
from nat.data_models.function import FunctionBaseConfig
from pydantic import Field

from nms_alarm_query.nms_db.scope import mch_scope_params as _mch_scope_params
from nms_alarm_query.nms_db.session import rows_to_json_text
from nms_alarm_query.nms_db.session import run_query
from nms_alarm_query.nms_db.sql_templates import pick_count_by_type_sql
from nms_alarm_query.nms_db.sql_templates import pick_count_recent_critical_sql
from nms_alarm_query.nms_db.sql_templates import pick_recent_critical_per_mch_sql
from nms_alarm_query.nms_db.sql_templates import pick_recent_critical_sql
from nms_alarm_query.nms_db.sql_templates import pick_unrecovered_sql

logger = logging.getLogger(__name__)

# 본 워크플로 기본 EVENT_LEVEL 코드 (config.yml·프롬프트와 동일하게 유지; 타 현장이면 전부 조정)
SITE_EVENT_LEVEL_URGENT = 1
SITE_EVENT_LEVEL_HIGH = 2


def clamp_hours(hours: int) -> int:
    """요청 시각 창: 1~24시간."""
    return max(1, min(24, int(hours)))


def compute_window_start_utc(hours: int) -> datetime:
    """EVENT_HIST 조회 하한 시각 (UTC)."""
    h = clamp_hours(hours)
    return datetime.now(UTC) - timedelta(hours=h)


def _scalar_total_count(rows: list[dict[str, Any]]) -> int:
    """COUNT(*) 한 행에서 건수 정수 추출 (Oracle/MySQL 컬럼 대소문자 차이 허용)."""
    if not rows:
        return 0
    r = rows[0]
    for k in ("total_count", "TOTAL_COUNT"):
        if k in r:
            return int(r[k])
    return int(next(iter(r.values())))


def effective_critical_event_level(config_level: int) -> int:
    """``config.yml`` 의 ``critical_event_level`` 보다 ``NMS_CRITICAL_EVENT_LEVEL`` 이 있으면 우선.

    DB·현장마다 코드가 다를 수 있어, 결과가 비면 ``NMS_CRITICAL_EVENT_LEVEL``·``config.yml``·실제 ``EVENT_LEVEL`` 분포를 맞출 것.
    """
    raw = os.environ.get("NMS_CRITICAL_EVENT_LEVEL", "").strip()
    if not raw:
        return config_level
    return int(raw)


def resolve_event_levels_from_params(
    data: dict | None,
    config_level: int,
    default_levels: list[int] | None = None,
) -> list[int]:
    """params_json 의 ``event_levels``(정수 배열)로 조회 레벨을 지정하거나, 없으면 설정·환경의 단일 레벨 1개.

    예: 긴급·높음을 함께 보려면 본 PoC 기본 ``[1, 2]`` (타 현장이면 코드에 맞게).
    ``default_levels`` 가 설정돼 있으면 런타임 미지정 시 그 값을 기본으로 사용한다.
    """
    if data and data.get("event_levels") is not None:
        raw = data["event_levels"]
        if not isinstance(raw, list) or len(raw) == 0:
            raise ValueError(
                "event_levels 는 비어 있지 않은 정수 배열이어야 합니다. 예: "
                f'{{"hours":24,"event_levels":[{SITE_EVENT_LEVEL_URGENT},{SITE_EVENT_LEVEL_HIGH}]}}'
            )
        levels = sorted({int(x) for x in raw})
        if len(levels) > 32:
            raise ValueError("event_levels 는 최대 32개까지 지정할 수 있습니다.")
        for lv in levels:
            if lv < 1 or lv > 99:
                raise ValueError(f"EVENT_LEVEL 은 1~99 범위여야 합니다: {lv}")
        return list(levels)
    if default_levels:
        return sorted({int(x) for x in default_levels})
    return [effective_critical_event_level(config_level)]


# ---------------------------------------------------------------------------
# 1) get_recent_critical_alarms
# ---------------------------------------------------------------------------
class GetRecentCriticalAlarmsConfig(FunctionBaseConfig, name="get_recent_critical_alarms"):
    """최근 N시간 긴급 이벤트 이력 (페이지네이션). 기본 단일 레벨은 긴급=1."""

    critical_event_level: int = Field(
        default=1, ge=1, le=99, description="단일 레벨 조회 시 긴급 EVENT_LEVEL (본 PoC: 1)"
    )
    default_event_levels: list[int] | None = Field(
        default=None,
        description="LLM이 event_levels를 지정하지 않을 때 사용할 기본 레벨 목록. 예: [1, 2] (긴급+높음). None이면 critical_event_level 단일값 사용.",
    )
    default_limit: int = Field(default=10, ge=1, le=500, description="한 번에 반환할 행 수 기본값")
    max_limit: int = Field(default=100, ge=1, le=5000, description="한 번에 요청 가능한 최대 행 수")
    max_offset: int = Field(default=10000, ge=0, le=500000, description="OFFSET 상한 (악용 방지)")


@register_function(config_type=GetRecentCriticalAlarmsConfig)
async def register_get_recent_critical_alarms(
    config: GetRecentCriticalAlarmsConfig,
    _builder: Builder,
):
    """등록: ``get_recent_critical_alarms`` 툴."""

    async def get_recent_critical_alarms(
        hours: int = 24,
        event_levels: list[int] | None = None,
        offset: int = 0,
        limit: int = 0,
    ) -> str:
        """지난 N시간(1~24) 긴급 이벤트 이력을 조회한다.

        네이티브 툴 호출 시 인자는 **필드 이름 그대로** 한 객체로 넘긴다(``params_json`` 래핑 없음).
        - ``hours`` (필수): 조회 기간(시간).
        - ``event_levels`` (선택): EVENT_LEVEL 코드 목록. 긴급+높음이면 ``[1, 2]`` (본 배포 기본).
        - ``offset``, ``limit`` (선택): 페이지네이션. ``limit`` 이 0이면 서버 기본 페이지 크기.

        예: ``{{"hours": 24, "event_levels": [1, 2]}}``, ``{{"hours": 24, "offset": 10, "limit": 10}}``

        반환: JSON 문자열(summary_ko, rows, pagination).
        """
        data: dict[str, Any] = {
            "hours": int(hours),
            "offset": int(offset),
            "limit": int(limit),
        }
        if event_levels is not None:
            data["event_levels"] = event_levels
        h = clamp_hours(int(hours))
        ws = compute_window_start_utc(h)
        levels = resolve_event_levels_from_params(data, config.critical_event_level, config.default_event_levels)
        base_params: dict[str, Any] = {"_event_levels": levels, "window_start": ws}
        base_params.update(_mch_scope_params())  # no-op when NMS_SCOPE_MCH_ID is unset

        off = max(0, min(config.max_offset, int(offset)))
        lim = int(limit) if int(limit) > 0 else config.default_limit
        lim = max(1, min(config.max_limit, lim))

        count_sql = pick_count_recent_critical_sql()
        data_sql = pick_recent_critical_sql()
        try:
            count_rows = run_query(count_sql, base_params)
            total = _scalar_total_count(count_rows)
            params = {
                **base_params,
                "page_offset": off,
                "page_limit": lim,
            }
            rows = run_query(data_sql, params)
        except Exception:
            logger.exception("get_recent_critical_alarms failed")
            raise

        has_more = off + len(rows) < total
        pagination = {
            "hours": h,
            "total_count": total,
            "offset": off,
            "limit": lim,
            "has_more": has_more,
        }
        extra = {"pagination": pagination}
        return rows_to_json_text(rows, truncated=False, kind="event_hist", extra=extra)

    yield get_recent_critical_alarms


# ---------------------------------------------------------------------------
# 1b) get_recent_critical_alarms_per_mch — 장비별 최신 긴급 이력 상위 N건
# ---------------------------------------------------------------------------
class GetRecentCriticalAlarmsPerMchConfig(FunctionBaseConfig, name="get_recent_critical_alarms_per_mch"):
    """시간 창 안에서 MCH_ID 마다 최신 긴급 이력을 최대 N건씩 (윈도우 함수)."""

    critical_event_level: int = Field(default=1, ge=1, le=99)
    default_per_mch_limit: int = Field(default=10, ge=1, le=100)
    max_per_mch_limit: int = Field(default=100, ge=1, le=500)


@register_function(config_type=GetRecentCriticalAlarmsPerMchConfig)
async def register_get_recent_critical_alarms_per_mch(
    config: GetRecentCriticalAlarmsPerMchConfig,
    _builder: Builder,
):
    """등록: ``get_recent_critical_alarms_per_mch`` — 장비별 상위 N건 (전체 시간순 10건과 다름)."""

    async def get_recent_critical_alarms_per_mch(
        hours: int,
        per_mch_limit: int = 0,
        event_levels: list[int] | None = None,
    ) -> str:
        """지난 N시간(1~24) 구간에서 **장비(MCH_ID)마다** 최신 긴급 이력을 최대 N건씩 조회한다.

        ``get_recent_critical_alarms`` 는 전체를 시간순으로 자를 뿐, 한 장비의 이만 나오는 것이 아니다.
        **장비별로 각각 10건 보여줘**·**목록** 같은 요청에는 본 툴을 쓴다. 답변에는 **이벤트 행**
        (ID·시각·메시지 등)를 나열하고, 장비당 **건수만** 적는 집계 형태로 줄이지 않는다(집계만 요청할 때만 예외).

        인자는 필드 이름 그대로: ``hours`` (필수), ``per_mch_limit`` (선택, 0이면 서버 기본),
        ``event_levels`` (선택, 예: 긴급+높음 ``[1, 2]``).
        """
        data: dict[str, Any] = {"hours": int(hours), "per_mch_limit": int(per_mch_limit)}
        if event_levels is not None:
            data["event_levels"] = event_levels
        lim = int(per_mch_limit)
        h = clamp_hours(int(hours))
        ws = compute_window_start_utc(h)
        levels = resolve_event_levels_from_params(data, config.critical_event_level)
        base_params: dict[str, Any] = {"_event_levels": levels, "window_start": ws}
        base_params.update(_mch_scope_params())

        per_lim = lim if lim > 0 else config.default_per_mch_limit
        per_lim = max(1, min(config.max_per_mch_limit, per_lim))
        params = {**base_params, "per_mch_limit": per_lim}

        sql = pick_recent_critical_per_mch_sql()
        try:
            rows = run_query(sql, params)
        except Exception:
            logger.exception("get_recent_critical_alarms_per_mch failed")
            raise

        pagination = {
            "kind": "per_mch",
            "hours": h,
            "per_mch_limit": per_lim,
        }
        extra = {"pagination": pagination}
        return rows_to_json_text(rows, truncated=False, kind="event_hist", extra=extra)

    yield get_recent_critical_alarms_per_mch


# ---------------------------------------------------------------------------
# 2) list_unrecovered_critical_alarms
# ---------------------------------------------------------------------------
class ListUnrecoveredCriticalAlarmsConfig(FunctionBaseConfig, name="list_unrecovered_critical_alarms"):
    """미복구 현재 알람(EVENT_STATE)."""

    critical_event_level: int = Field(default=1, ge=1, le=99)
    max_rows: int = Field(default=500, ge=1, le=5000)


@register_function(config_type=ListUnrecoveredCriticalAlarmsConfig)
async def register_list_unrecovered_critical_alarms(
    config: ListUnrecoveredCriticalAlarmsConfig,
    _builder: Builder,
):
    """등록: ``list_unrecovered_critical_alarms`` 툴."""

    async def list_unrecovered_critical_alarms(unused: str = "") -> str:
        """현재 미복구 상태인 알람 중 긴급 레벨만 조회한다 (EVENT_STATE).

        Args:
            unused: NAT 단일 인자 제약용. 값은 무시한다(빈 문자열 가능).

        Returns:
            JSON 문자열: rows, row_count, truncated.
        """
        sql = pick_unrecovered_sql()
        params = {
            "_event_levels": [effective_critical_event_level(config.critical_event_level)],
            "max_rows": config.max_rows,
        }
        try:
            rows = run_query(sql, params)
        except Exception:
            logger.exception("list_unrecovered_critical_alarms failed")
            raise
        truncated = len(rows) >= config.max_rows
        return rows_to_json_text(rows, truncated=truncated, kind="event_state")

    yield list_unrecovered_critical_alarms


# ---------------------------------------------------------------------------
# 3) count_critical_alarms_by_equipment_type
# ---------------------------------------------------------------------------
class CountCriticalAlarmsByEquipmentTypeConfig(FunctionBaseConfig, name="count_critical_alarms_by_equipment_type"):
    """장비 타입별 긴급 알람 건수."""

    critical_event_level: int = Field(default=1, ge=1, le=99)
    max_rows: int = Field(
        default=200,
        ge=1,
        le=2000,
        description="GROUP BY 결과 최대 행 수(타입 종류 상한)",
    )


@register_function(config_type=CountCriticalAlarmsByEquipmentTypeConfig)
async def register_count_critical_alarms_by_equipment_type(
    config: CountCriticalAlarmsByEquipmentTypeConfig,
    _builder: Builder,
):
    """등록: ``count_critical_alarms_by_equipment_type`` 툴."""

    async def count_critical_alarms_by_equipment_type(unused: str = "") -> str:
        """미복구 긴급 알람을 장비 타입 코드별로 건수 집계한다 (MCH_INFO 컬럼명은 ``NMS_MCH_TYPE_COLUMN``).

        Args:
            unused: NAT 단일 인자 제약용. 값은 무시한다(빈 문자열 가능).

        Returns:
            JSON 문자열: equipment_type_cd, alarm_count 행 목록.
        """
        sql = pick_count_by_type_sql()
        params = {
            "_event_levels": [effective_critical_event_level(config.critical_event_level)],
            "max_rows": config.max_rows,
        }
        try:
            rows = run_query(sql, params)
        except Exception:
            logger.exception("count_critical_alarms_by_equipment_type failed")
            raise
        truncated = len(rows) >= config.max_rows
        return rows_to_json_text(rows, truncated=truncated, kind="count_by_type")

    yield count_critical_alarms_by_equipment_type


# 추가 툴: register_more 모듈에서 @register_function 등록
import nms_alarm_query.register_more  # noqa: E402,F401
