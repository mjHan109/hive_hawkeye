"""
고정 SQL 템플릿 (동적 SQL 없음 — 바인드 파라미터만).

- ``NMS_SQL_DIALECT``: ``oracle`` (기본) | ``mysql``
- ``NMS_EVENT_SCHEMA``: 이벤트 테이블 스키마 (기본 ``NMC_DB``)
- ``NMS_MCH_SCHEMA``: 구성 테이블 스키마 (기본 ``NMS_DB``)
- ``NMS_MCH_TYPE_COLUMN``: 장비 타입 코드 컬럼명 (기본 ``MCH_TYPE_CD``). 조인 대상 테이블에 맞게 설정.
- ``NMS_COUNT_EQUIP_TYPE_JOIN``: 타입별 건수 집계 시 조인 경로 — ``model`` (기본, ``MCH_INFO``→``MCH_MODEL_INFO``), ``ui`` (``MCH_UI_INFO``), ``info`` (레거시: ``MCH_INFO`` 단독에 타입 컬럼이 있을 때).
- ``EVENT_STATE`` / ``EVENT_HIST`` 일부 스키마에는 ``EVENT_TIME`` 컬럼이 없음 → SELECT 에서 제외(시각은 ``OCCUR_DT`` / ``LAST_OCCUR_DT`` 등 사용).

컬럼명은 DDL과 다르면 환경변수 또는 이 파일을 수정한다.
"""

from __future__ import annotations

import os
import re

from nms_alarm_query.nms_db.scope import mch_scope_where


def _event_hist() -> str:
    sch = os.environ.get("NMS_EVENT_SCHEMA", "NMC_DB")
    return f"{sch}.EVENT_HIST"


def _event_state() -> str:
    sch = os.environ.get("NMS_EVENT_SCHEMA", "NMC_DB")
    return f"{sch}.EVENT_STATE"


def _mch_info() -> str:
    sch = os.environ.get("NMS_MCH_SCHEMA", "NMS_DB")
    return f"{sch}.MCH_INFO"


def _mch_model_info() -> str:
    sch = os.environ.get("NMS_MCH_SCHEMA", "NMS_DB")
    return f"{sch}.MCH_MODEL_INFO"


def _mch_ui_info() -> str:
    sch = os.environ.get("NMS_MCH_SCHEMA", "NMS_DB")
    return f"{sch}.MCH_UI_INFO"


def _mch_type_column() -> str:
    """``MCH_INFO``에서 장비 타입을 구분하는 컬럼 (DDL 기준). SQL 식별자만 허용."""
    c = os.environ.get("NMS_MCH_TYPE_COLUMN", "MCH_TYPE_CD").strip()
    if not re.fullmatch(r"[A-Za-z0-9_]+", c):
        msg = "NMS_MCH_TYPE_COLUMN must be a single SQL identifier (letters, digits, underscore)"
        raise ValueError(msg)
    return c


def _count_equip_type_join_mode() -> str:
    """``model`` | ``ui`` | ``info`` — ``NMS_COUNT_EQUIP_TYPE_JOIN``."""
    raw = os.environ.get("NMS_COUNT_EQUIP_TYPE_JOIN", "model").strip().lower()
    if raw in ("model", "ui", "info"):
        return raw
    return "model"


def _count_by_type_sql_parts() -> tuple[str, str, str]:
    """타입별 건수 쿼리: (SELECT/GROUP용 컬럼 식, FROM…JOIN 절, GROUP BY 식)."""
    es = _event_state()
    mi = _mch_info()
    tc = _mch_type_column()
    mode = _count_equip_type_join_mode()

    if mode == "info":
        expr = f"m.{tc}"
        joins = f"FROM {es} e INNER JOIN {mi} m ON e.MCH_ID = m.MCH_ID"
        return expr, joins, expr

    if mode == "ui":
        ui = _mch_ui_info()
        expr = f"ui.{tc}"
        joins = (
            f"FROM {es} e "
            f"INNER JOIN {mi} m ON e.MCH_ID = m.MCH_ID "
            f"INNER JOIN {ui} ui ON m.MCH_ID = ui.MCH_ID"
        )
        return expr, joins, expr

    model = _mch_model_info()
    expr = f"model.{tc}"
    joins = (
        f"FROM {es} e "
        f"INNER JOIN {mi} m ON e.MCH_ID = m.MCH_ID "
        f"INNER JOIN {model} model ON m.MODEL_ID = model.MODEL_ID"
    )
    return expr, joins, expr


def sql_count_recent_critical_oracle() -> str:
    """동일 시간 창·레벨 조건의 긴급 이력 건수 (페이지네이션용).
    ``NMS_SCOPE_MCH_ID`` 가 설정되어 있으면 MCH_ID 범위도 함께 적용한다."""
    eh = _event_hist()
    scope = mch_scope_where()
    return f"""
SELECT COUNT(*) AS total_count
FROM {eh}
WHERE EVENT_LEVEL IN :_event_levels
  AND OCCUR_DT >= :window_start{scope}
"""


def sql_count_recent_critical_mysql() -> str:
    """MySQL: 동일."""
    eh = _event_hist()
    scope = mch_scope_where()
    return f"""
SELECT COUNT(*) AS total_count
FROM {eh}
WHERE EVENT_LEVEL IN :_event_levels
  AND OCCUR_DT >= :window_start{scope}
"""


def sql_recent_critical_alarms_oracle() -> str:
    """최근 N시간, 긴급만, 최신순. ``OFFSET``/``FETCH`` (Oracle 12c+). 시각 하한은 ``window_start``.
    ``NMS_SCOPE_MCH_ID`` 설정 시 MCH_ID 범위 필터가 추가된다."""
    eh = _event_hist()
    scope = mch_scope_where()
    return f"""
SELECT
  EVENT_ID,
  OCCUR_DT,
  HIST_GB,
  RECOV_GB,
  MCH_ID,
  EVENT_LEVEL,
  EVENT_TYPE,
  EVENT_CD,
  EVENT_MSG,
  REG_DT
FROM {eh}
WHERE EVENT_LEVEL IN :_event_levels
  AND OCCUR_DT >= :window_start{scope}
ORDER BY OCCUR_DT DESC
OFFSET :page_offset ROWS FETCH NEXT :page_limit ROWS ONLY
"""


def sql_recent_critical_alarms_mysql() -> str:
    """MySQL: ``LIMIT`` / ``OFFSET``."""
    eh = _event_hist()
    scope = mch_scope_where()
    return f"""
SELECT
  EVENT_ID,
  OCCUR_DT,
  HIST_GB,
  RECOV_GB,
  MCH_ID,
  EVENT_LEVEL,
  EVENT_TYPE,
  EVENT_CD,
  EVENT_MSG,
  REG_DT
FROM {eh}
WHERE EVENT_LEVEL IN :_event_levels
  AND OCCUR_DT >= :window_start{scope}
ORDER BY OCCUR_DT DESC
LIMIT :page_limit OFFSET :page_offset
"""


def sql_recent_critical_per_mch_oracle() -> str:
    """장비(MCH_ID)마다 최신 긴급 이력 상위 N건. ``ROW_NUMBER`` (Oracle 12c+)."""
    eh = _event_hist()
    scope = mch_scope_where()
    return f"""
SELECT
  t.EVENT_ID,
  t.OCCUR_DT,
  t.HIST_GB,
  t.RECOV_GB,
  t.MCH_ID,
  t.EVENT_LEVEL,
  t.EVENT_TYPE,
  t.EVENT_CD,
  t.EVENT_MSG,
  t.REG_DT
FROM (
  SELECT
    EVENT_ID,
    OCCUR_DT,
    HIST_GB,
    RECOV_GB,
    MCH_ID,
    EVENT_LEVEL,
    EVENT_TYPE,
    EVENT_CD,
    EVENT_MSG,
    REG_DT,
    ROW_NUMBER() OVER (PARTITION BY MCH_ID ORDER BY OCCUR_DT DESC, EVENT_ID DESC) AS rn
  FROM {eh}
  WHERE EVENT_LEVEL IN :_event_levels
    AND OCCUR_DT >= :window_start{scope}
) t
WHERE t.rn <= :per_mch_limit
ORDER BY t.MCH_ID ASC, t.OCCUR_DT DESC, t.EVENT_ID DESC
"""


def sql_recent_critical_per_mch_mysql() -> str:
    """MySQL 8+ : 동일 (``ROW_NUMBER`` 필요)."""
    return sql_recent_critical_per_mch_oracle()


def sql_recent_critical_alarms_keyset_oracle() -> str:
    """커서(키셋) 페이징 — ``OFFSET`` 없이 ``(OCCUR_DT, EVENT_ID)`` 커서를 사용한다.
    첫 페이지: ``cursor_occur_dt=None``, ``cursor_event_id=None``.
    이후 페이지: 직전 페이지 마지막 행의 값을 넘긴다.
    Oracle 12c+ 필요 (``FETCH NEXT ... ROWS ONLY``).
    """
    eh = _event_hist()
    scope = mch_scope_where()
    return f"""
SELECT
  EVENT_ID,
  OCCUR_DT,
  HIST_GB,
  RECOV_GB,
  MCH_ID,
  EVENT_LEVEL,
  EVENT_TYPE,
  EVENT_CD,
  EVENT_MSG,
  REG_DT
FROM {eh}
WHERE EVENT_LEVEL IN :_event_levels
  AND OCCUR_DT >= :window_start
  AND (
    :cursor_occur_dt IS NULL
    OR OCCUR_DT < :cursor_occur_dt
    OR (OCCUR_DT = :cursor_occur_dt AND EVENT_ID < :cursor_event_id)
  ){scope}
ORDER BY OCCUR_DT DESC, EVENT_ID DESC
FETCH NEXT :page_limit ROWS ONLY
"""


def sql_recent_critical_alarms_keyset_mysql() -> str:
    """MySQL: 커서 페이징."""
    eh = _event_hist()
    scope = mch_scope_where()
    return f"""
SELECT
  EVENT_ID,
  OCCUR_DT,
  HIST_GB,
  RECOV_GB,
  MCH_ID,
  EVENT_LEVEL,
  EVENT_TYPE,
  EVENT_CD,
  EVENT_MSG,
  REG_DT
FROM {eh}
WHERE EVENT_LEVEL IN :_event_levels
  AND OCCUR_DT >= :window_start
  AND (
    :cursor_occur_dt IS NULL
    OR OCCUR_DT < :cursor_occur_dt
    OR (OCCUR_DT = :cursor_occur_dt AND EVENT_ID < :cursor_event_id)
  ){scope}
ORDER BY OCCUR_DT DESC, EVENT_ID DESC
LIMIT :page_limit
"""


def sql_unrecovered_critical_alarms_oracle() -> str:
    """미복구 현재 알람( EVENT_STATE ), 긴급 레벨만."""
    es = _event_state()
    scope = mch_scope_where()
    return f"""
SELECT *
FROM (
  SELECT
    EVENT_ID,
    FIRST_OCCUR_DT,
    LAST_OCCUR_DT,
    MCH_ID,
    MCH_IP,
    DEST_CD,
    DEST_ID,
    DEST_NM,
    EVENT_LEVEL,
    MAX_LEVEL,
    EVENT_TYPE,
    EVENT_CD,
    EVENT_MSG,
    IF_ALIAS
  FROM {es}
  WHERE EVENT_LEVEL IN :_event_levels{scope}
  ORDER BY LAST_OCCUR_DT DESC
)
WHERE ROWNUM <= :max_rows
"""


def sql_unrecovered_critical_alarms_mysql() -> str:
    es = _event_state()
    scope = mch_scope_where()
    return f"""
SELECT
  EVENT_ID,
  FIRST_OCCUR_DT,
  LAST_OCCUR_DT,
  MCH_ID,
  MCH_IP,
  DEST_CD,
  DEST_ID,
  DEST_NM,
  EVENT_LEVEL,
  MAX_LEVEL,
  EVENT_TYPE,
  EVENT_CD,
  EVENT_MSG,
  IF_ALIAS
FROM {es}
WHERE EVENT_LEVEL IN :_event_levels{scope}
ORDER BY LAST_OCCUR_DT DESC
LIMIT :max_rows
"""


def sql_count_by_equipment_type_oracle() -> str:
    """장비 타입 코드별 건수 (``EVENT_STATE`` + ``MCH_INFO`` + 모델/UI 조인 — ``NMS_COUNT_EQUIP_TYPE_JOIN``)."""
    expr, joins, group_expr = _count_by_type_sql_parts()
    return f"""
SELECT *
FROM (
  SELECT
    {expr} AS equipment_type_cd,
    COUNT(*) AS alarm_count
  {joins}
  WHERE e.EVENT_LEVEL IN :_event_levels
  GROUP BY {group_expr}
  ORDER BY alarm_count DESC
)
WHERE ROWNUM <= :max_rows
"""


def sql_count_by_equipment_type_mysql() -> str:
    expr, joins, group_expr = _count_by_type_sql_parts()
    return f"""
SELECT
  {expr} AS equipment_type_cd,
  COUNT(*) AS alarm_count
{joins}
WHERE e.EVENT_LEVEL IN :_event_levels
GROUP BY {group_expr}
ORDER BY alarm_count DESC
LIMIT :max_rows
"""


def pick_recent_critical_sql() -> str:
    d = os.environ.get("NMS_SQL_DIALECT", "oracle").lower()
    return sql_recent_critical_alarms_mysql() if d == "mysql" else sql_recent_critical_alarms_oracle()


def pick_recent_critical_per_mch_sql() -> str:
    d = os.environ.get("NMS_SQL_DIALECT", "oracle").lower()
    return sql_recent_critical_per_mch_mysql() if d == "mysql" else sql_recent_critical_per_mch_oracle()


def pick_recent_critical_keyset_sql() -> str:
    d = os.environ.get("NMS_SQL_DIALECT", "oracle").lower()
    return sql_recent_critical_alarms_keyset_mysql() if d == "mysql" else sql_recent_critical_alarms_keyset_oracle()


def pick_count_recent_critical_sql() -> str:
    d = os.environ.get("NMS_SQL_DIALECT", "oracle").lower()
    return sql_count_recent_critical_mysql() if d == "mysql" else sql_count_recent_critical_oracle()


def pick_unrecovered_sql() -> str:
    d = os.environ.get("NMS_SQL_DIALECT", "oracle").lower()
    return sql_unrecovered_critical_alarms_mysql() if d == "mysql" else sql_unrecovered_critical_alarms_oracle()


def pick_count_by_type_sql() -> str:
    d = os.environ.get("NMS_SQL_DIALECT", "oracle").lower()
    return sql_count_by_equipment_type_mysql() if d == "mysql" else sql_count_by_equipment_type_oracle()


def sql_event_context_mysql() -> str:
    """미복구 알람 + 이벤트코드 영문 메타데이터 JOIN (해석 티어 분석 번들용)."""
    es = _event_state()
    mch_sch = os.environ.get("NMS_MCH_SCHEMA", "NMS_DB")
    scope = mch_scope_where(alias="es")
    return f"""
SELECT
  es.EVENT_ID,
  es.MCH_IP,
  vm.MCH_NM,
  vm.MCH_TYPE_NM,
  es.EVENT_CD,
  es.EVENT_LEVEL,
  es.LAST_OCCUR_DT,
  es.EVENT_MSG,
  ec.CD_NM_EN,
  ec.CD_DESC_EN,
  ec.UACT_MSG_EN,
  et.TYPE_NM_EN
FROM {es} es
LEFT JOIN {mch_sch}.EVENT_CD_INFO ec ON es.EVENT_CD = ec.CD_ID
LEFT JOIN {mch_sch}.EVENT_TYPE_INFO et ON ec.TYPE_ID = et.TYPE_ID
LEFT JOIN {mch_sch}.V_MCH_INFO vm ON es.MCH_ID = vm.MCH_ID
WHERE es.EVENT_LEVEL IN :_event_levels{scope}
ORDER BY es.EVENT_LEVEL ASC, es.LAST_OCCUR_DT DESC
LIMIT :max_rows
"""


def sql_event_context_oracle() -> str:
    es = _event_state()
    mch_sch = os.environ.get("NMS_MCH_SCHEMA", "NMS_DB")
    scope = mch_scope_where(alias="es")
    return f"""
SELECT *
FROM (
  SELECT
    es.EVENT_ID,
    es.MCH_IP,
    vm.MCH_NM,
    vm.MCH_TYPE_NM,
    es.EVENT_CD,
    es.EVENT_LEVEL,
    es.LAST_OCCUR_DT,
    es.EVENT_MSG,
    ec.CD_NM_EN,
    ec.CD_DESC_EN,
    ec.UACT_MSG_EN,
    et.TYPE_NM_EN
  FROM {es} es
  LEFT JOIN {mch_sch}.EVENT_CD_INFO ec ON es.EVENT_CD = ec.CD_ID
  LEFT JOIN {mch_sch}.EVENT_TYPE_INFO et ON ec.TYPE_ID = et.TYPE_ID
  LEFT JOIN {mch_sch}.V_MCH_INFO vm ON es.MCH_ID = vm.MCH_ID
  WHERE es.EVENT_LEVEL IN :_event_levels{scope}
  ORDER BY es.EVENT_LEVEL ASC, es.LAST_OCCUR_DT DESC
)
WHERE ROWNUM <= :max_rows
"""


def pick_event_context_sql() -> str:
    """미복구 알람 + 영문 이벤트코드 메타 JOIN SQL (dialect 자동 선택)."""
    d = os.environ.get("NMS_SQL_DIALECT", "oracle").lower()
    return sql_event_context_mysql() if d == "mysql" else sql_event_context_oracle()
