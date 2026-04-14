"""
추가 조회 SQL (조치·통보·스냅샷·집계·시스템 이벤트 등).

``docs/테이블 구조.md`` DDL 기준. 컬럼이 현장과 다르면 이 파일 또는 환경변수로 조정.
"""

from __future__ import annotations

import os

from nms_alarm_query.nms_db.sql_templates import _count_equip_type_join_mode
from nms_alarm_query.nms_db.sql_templates import _event_hist
from nms_alarm_query.nms_db.sql_templates import _mch_info
from nms_alarm_query.nms_db.sql_templates import _mch_model_info
from nms_alarm_query.nms_db.sql_templates import _mch_type_column
from nms_alarm_query.nms_db.sql_templates import _mch_ui_info


def _event_schema() -> str:
    return os.environ.get("NMS_EVENT_SCHEMA", "NMC_DB")


def _mch_schema() -> str:
    return os.environ.get("NMS_MCH_SCHEMA", "NMS_DB")


def _event_uact_hist() -> str:
    return f"{_event_schema()}.EVENT_UACT_HIST"


def _uact_info() -> str:
    return f"{_mch_schema()}.EVENT_UACT_INFO"


def _noti_sms_hist() -> str:
    return f"{_event_schema()}.NOTI_SMS_SEND_HIST"


def _noti_mail_hist() -> str:
    return f"{_event_schema()}.NOTI_MAIL_SEND_HIST"


def _noti_sms_req() -> str:
    return f"{_mch_schema()}.NOTI_SMS_SEND_REQ"


def _mch_if_info() -> str:
    return f"{_mch_schema()}.MCH_IF_INFO"


def _mch_if_state() -> str:
    return f"{_mch_schema()}.MCH_IF_STATE"


def _sys_event_hist() -> str:
    return f"{_event_schema()}.SYS_EVENT_HIST"


def _availa_fault_hist() -> str:
    return f"{_event_schema()}.AVAILA_FAULT_HIST"


def _perf_r_mch() -> str:
    return f"{_event_schema()}.PERF_R_MCH"


def _perf_r_if() -> str:
    return f"{_event_schema()}.PERF_R_IF"


# ---------------------------------------------------------------------------
# Hardening: configurable date-column names (Oracle vs MySQL may differ)
# ---------------------------------------------------------------------------

def _sys_event_dt_column() -> str:
    """Timestamp column on SYS_EVENT_HIST.  Default ``REG_DT``.
    Override with ``NMS_SYS_EVENT_DT_COLUMN`` (e.g. ``CREATE_DT``, ``EVENT_DT``)."""
    import re as _re
    c = os.environ.get("NMS_SYS_EVENT_DT_COLUMN", "REG_DT").strip()
    return c if _re.fullmatch(r"[A-Za-z0-9_]+", c) else "REG_DT"


def _perf_mch_dt_column() -> str:
    """Timestamp column on PERF_R_MCH.  Default ``REG_DT``.
    Override with ``NMS_PERF_MCH_DT_COLUMN`` (e.g. ``COLLECT_DT``, ``POLLING_DT``)."""
    import re as _re
    c = os.environ.get("NMS_PERF_MCH_DT_COLUMN", "REG_DT").strip()
    return c if _re.fullmatch(r"[A-Za-z0-9_]+", c) else "REG_DT"


def _perf_if_dt_column() -> str:
    """Timestamp column on PERF_R_IF.  Default ``REG_DT``.
    Override with ``NMS_PERF_IF_DT_COLUMN``."""
    import re as _re
    c = os.environ.get("NMS_PERF_IF_DT_COLUMN", "REG_DT").strip()
    return c if _re.fullmatch(r"[A-Za-z0-9_]+", c) else "REG_DT"


# --- 집계: 최근 7일 vs 그 이전 7일 (EVENT_HIST) ---


def sql_week_compare_critical_mysql() -> str:
    eh = _event_hist()
    return f"""
SELECT
  SUM(CASE WHEN OCCUR_DT >= :w1_start AND OCCUR_DT < :w1_end THEN 1 ELSE 0 END) AS cnt_this_window,
  SUM(CASE WHEN OCCUR_DT >= :w2_start AND OCCUR_DT < :w2_end THEN 1 ELSE 0 END) AS cnt_prev_window
FROM {eh}
WHERE EVENT_LEVEL IN :_event_levels
  AND OCCUR_DT >= :w2_start
  AND OCCUR_DT < :w1_end
"""


def sql_week_compare_critical_oracle() -> str:
    return sql_week_compare_critical_mysql()


# --- 이번 달(시작~현재) 장비 타입별 긴급 건수 (EVENT_HIST + 타입 조인) ---


def _count_by_type_event_hist_parts() -> tuple[str, str, str]:
    """``EVENT_STATE`` 대신 ``EVENT_HIST`` 를 쓰는 타입별 집계."""
    eh = _event_hist()
    mi = _mch_info()
    tc = _mch_type_column()
    mode = _count_equip_type_join_mode()

    if mode == "info":
        expr = f"m.{tc}"
        joins = f"FROM {eh} e INNER JOIN {mi} m ON e.MCH_ID = m.MCH_ID"
        return expr, joins, expr

    if mode == "ui":
        ui = _mch_ui_info()
        expr = f"ui.{tc}"
        joins = (
            f"FROM {eh} e "
            f"INNER JOIN {mi} m ON e.MCH_ID = m.MCH_ID "
            f"INNER JOIN {ui} ui ON m.MCH_ID = ui.MCH_ID"
        )
        return expr, joins, expr

    model = _mch_model_info()
    expr = f"model.{tc}"
    joins = (
        f"FROM {eh} e "
        f"INNER JOIN {mi} m ON e.MCH_ID = m.MCH_ID "
        f"INNER JOIN {model} model ON m.MODEL_ID = model.MODEL_ID"
    )
    return expr, joins, expr


def sql_month_by_type_critical_mysql() -> str:
    expr, joins, group_expr = _count_by_type_event_hist_parts()
    return f"""
SELECT
  {expr} AS equipment_type_cd,
  COUNT(*) AS alarm_count
{joins}
WHERE e.EVENT_LEVEL IN :_event_levels
  AND e.OCCUR_DT >= :month_start
  AND e.OCCUR_DT < :month_end
GROUP BY {group_expr}
ORDER BY alarm_count DESC
LIMIT :max_rows
"""


def sql_month_by_type_critical_oracle() -> str:
    expr, joins, group_expr = _count_by_type_event_hist_parts()
    return f"""
SELECT *
FROM (
  SELECT
    {expr} AS equipment_type_cd,
    COUNT(*) AS alarm_count
  {joins}
  WHERE e.EVENT_LEVEL IN :_event_levels
    AND e.OCCUR_DT >= :month_start
    AND e.OCCUR_DT < :month_end
  GROUP BY {group_expr}
  ORDER BY alarm_count DESC
)
WHERE ROWNUM <= :max_rows
"""


# --- 조치 이력 ---


def sql_event_uact_history_mysql() -> str:
    h = _event_uact_hist()
    u = _uact_info()
    return f"""
SELECT
  h.REG_DT,
  h.EVENT_ID,
  h.UACT_ID,
  h.USER_ID,
  h.MEMO_DESC,
  u.UACT_TYPE
FROM {h} h
LEFT JOIN {u} u ON h.UACT_ID = u.UACT_ID
WHERE h.EVENT_ID = :event_id
ORDER BY h.REG_DT DESC
LIMIT :max_rows
"""


def sql_event_uact_history_oracle() -> str:
    h = _event_uact_hist()
    u = _uact_info()
    return f"""
SELECT * FROM (
  SELECT
    h.REG_DT,
    h.EVENT_ID,
    h.UACT_ID,
    h.USER_ID,
    h.MEMO_DESC,
    u.UACT_TYPE
  FROM {h} h
  LEFT JOIN {u} u ON h.UACT_ID = u.UACT_ID
  WHERE h.EVENT_ID = :event_id
  ORDER BY h.REG_DT DESC
)
WHERE ROWNUM <= :max_rows
"""


# --- 통보 ---


def sql_noti_sms_by_event_mysql() -> str:
    t = _noti_sms_hist()
    return f"""
SELECT
  EVENT_ID, EVENT_GB, USER_ID, USER_NM, DEGREE,
  LEFT(MSG, 500) AS MSG_SHORT, RESULT, SMS_TYPE, REG_DT
FROM {t}
WHERE EVENT_ID = :event_id
ORDER BY REG_DT DESC
LIMIT :max_rows
"""


def sql_noti_sms_by_event_oracle() -> str:
    t = _noti_sms_hist()
    return f"""
SELECT * FROM (
  SELECT
    EVENT_ID, EVENT_GB, USER_ID, USER_NM, DEGREE,
    SUBSTR(MSG, 1, 500) AS MSG_SHORT, RESULT, SMS_TYPE, REG_DT
  FROM {t}
  WHERE EVENT_ID = :event_id
  ORDER BY REG_DT DESC
)
WHERE ROWNUM <= :max_rows
"""


def sql_noti_mail_by_event_mysql() -> str:
    t = _noti_mail_hist()
    return f"""
SELECT REG_DT, EMAIL, USER_ID, USER_NM, TITLE,
  LEFT(BODY, 400) AS BODY_SHORT, RESULT
FROM {t}
WHERE REG_DT >= :window_start
ORDER BY REG_DT DESC
LIMIT :max_rows
"""


def sql_noti_mail_by_event_oracle() -> str:
    t = _noti_mail_hist()
    return f"""
SELECT * FROM (
  SELECT REG_DT, EMAIL, USER_ID, USER_NM, TITLE,
    SUBSTR(BODY, 1, 400) AS BODY_SHORT, RESULT
  FROM {t}
  WHERE REG_DT >= :window_start
  ORDER BY REG_DT DESC
)
WHERE ROWNUM <= :max_rows
"""


def sql_noti_sms_req_by_event_mysql() -> str:
    t = _noti_sms_req()
    return f"""
SELECT SEND_ID, EVENT_ID, MCH_ID, HIST_GB, DEGREE, REQ_STATE,
  RECV_ID, SUCC_YN, REG_DT
FROM {t}
WHERE EVENT_ID = :event_id
ORDER BY REG_DT DESC
LIMIT :max_rows
"""


def sql_noti_sms_req_by_event_oracle() -> str:
    t = _noti_sms_req()
    return f"""
SELECT * FROM (
  SELECT SEND_ID, EVENT_ID, MCH_ID, HIST_GB, DEGREE, REQ_STATE,
    RECV_ID, SUCC_YN, REG_DT
  FROM {t}
  WHERE EVENT_ID = :event_id
  ORDER BY REG_DT DESC
)
WHERE ROWNUM <= :max_rows
"""


# --- 장비 스냅샷 ---


def sql_mch_core_mysql() -> str:
    mi = _mch_info()
    return f"""
SELECT MCH_ID, MCH_IP, MODEL_ID, SYS_NAME
FROM {mi}
WHERE MCH_ID = :mch_id
"""


def sql_mch_core_oracle() -> str:
    return sql_mch_core_mysql()


def sql_mch_ui_row_mysql() -> str:
    ui = _mch_ui_info()
    return f"""
SELECT MCH_ID, MCH_TYPE_CD
FROM {ui}
WHERE MCH_ID = :mch_id
LIMIT 5
"""


def sql_mch_ui_row_oracle() -> str:
    ui = _mch_ui_info()
    return f"""
SELECT * FROM (
  SELECT MCH_ID, MCH_TYPE_CD
  FROM {ui}
  WHERE MCH_ID = :mch_id
)
WHERE ROWNUM <= 5
"""


def sql_mch_if_snapshot_mysql() -> str:
    fi = _mch_if_info()
    fs = _mch_if_state()
    return f"""
SELECT i.IF_ID, i.MCH_ID, i.IF_NM, i.IF_ALIAS,
  s.IF_ADMIN_STATE, s.IF_OPER_STATE
FROM {fi} i
LEFT JOIN {fs} s ON i.IF_ID = s.IF_ID
WHERE i.MCH_ID = :mch_id
ORDER BY i.IF_ID
LIMIT :max_rows
"""


def sql_mch_if_snapshot_oracle() -> str:
    fi = _mch_if_info()
    fs = _mch_if_state()
    return f"""
SELECT * FROM (
  SELECT i.IF_ID, i.MCH_ID, i.IF_NM, i.IF_ALIAS,
    s.IF_ADMIN_STATE, s.IF_OPER_STATE
  FROM {fi} i
  LEFT JOIN {fs} s ON i.IF_ID = s.IF_ID
  WHERE i.MCH_ID = :mch_id
  ORDER BY i.IF_ID
)
WHERE ROWNUM <= :max_rows
"""


# --- 시스템 이벤트 ---


def sql_sys_event_recent_mysql() -> str:
    """SYS_EVENT_HIST 최근 조회.
    날짜 컬럼명은 ``NMS_SYS_EVENT_DT_COLUMN`` 으로 조정 (기본 ``REG_DT``).
    Oracle 에서 해당 컬럼이 ``CREATE_DT`` 또는 ``EVENT_DT`` 이면 env 로 재정의한다."""
    t = _sys_event_hist()
    dt = _sys_event_dt_column()
    return f"""
SELECT SEQ_ID, {dt} AS REG_DT, EVENT_LEVEL, MODULE_NM,
  LEFT(EVENT_MSG, 500) AS EVENT_MSG_SHORT,
  LEFT(ACT_MSG, 300) AS ACT_MSG_SHORT
FROM {t}
WHERE {dt} >= :window_start
ORDER BY {dt} DESC
LIMIT :max_rows
"""


def sql_sys_event_recent_oracle() -> str:
    """Oracle: SYS_EVENT_HIST 최근 조회 (날짜 컬럼 하드닝 포함)."""
    t = _sys_event_hist()
    dt = _sys_event_dt_column()
    return f"""
SELECT * FROM (
  SELECT SEQ_ID, {dt} AS REG_DT, EVENT_LEVEL, MODULE_NM,
    SUBSTR(EVENT_MSG, 1, 500) AS EVENT_MSG_SHORT,
    SUBSTR(ACT_MSG, 1, 300) AS ACT_MSG_SHORT
  FROM {t}
  WHERE {dt} >= :window_start
  ORDER BY {dt} DESC
)
WHERE ROWNUM <= :max_rows
"""


# --- 가동률 장애 이력 ---


def sql_availa_fault_recent_mysql() -> str:
    t = _availa_fault_hist()
    return f"""
SELECT REG_DT, MCH_ID, EVENT_ID, OCCUR_DT, FAULT_TM
FROM {t}
WHERE REG_DT >= :window_start
ORDER BY REG_DT DESC
LIMIT :max_rows
"""


def sql_availa_fault_recent_oracle() -> str:
    t = _availa_fault_hist()
    return f"""
SELECT * FROM (
  SELECT REG_DT, MCH_ID, EVENT_ID, OCCUR_DT, FAULT_TM
  FROM {t}
  WHERE REG_DT >= :window_start
  ORDER BY REG_DT DESC
)
WHERE ROWNUM <= :max_rows
"""


# --- 성능 Raw (장비) ---


def sql_perf_r_mch_recent_mysql() -> str:
    """PERF_R_MCH 최근 성능 Raw.
    날짜 컬럼명은 ``NMS_PERF_MCH_DT_COLUMN`` 으로 조정 (기본 ``REG_DT``).
    Oracle 에서 해당 컬럼이 ``COLLECT_DT`` 또는 ``POLLING_DT`` 이면 env 로 재정의한다."""
    t = _perf_r_mch()
    dt = _perf_mch_dt_column()
    return f"""
SELECT {dt} AS REG_DT, MCH_ID, CPU_USE_PC, MEMORY_USE_PC, RESP_TIME
FROM {t}
WHERE MCH_ID = :mch_id
  AND {dt} >= :window_start
ORDER BY {dt} DESC
LIMIT :max_rows
"""


def sql_perf_r_mch_recent_oracle() -> str:
    """Oracle: PERF_R_MCH 최근 성능 Raw (날짜 컬럼 하드닝 포함)."""
    t = _perf_r_mch()
    dt = _perf_mch_dt_column()
    return f"""
SELECT * FROM (
  SELECT {dt} AS REG_DT, MCH_ID, CPU_USE_PC, MEMORY_USE_PC, RESP_TIME
  FROM {t}
  WHERE MCH_ID = :mch_id
    AND {dt} >= :window_start
  ORDER BY {dt} DESC
)
WHERE ROWNUM <= :max_rows
"""


# --- EVENT_HIST 단건 조회 (연관 분석용) ---


def sql_event_by_id_mysql() -> str:
    """EVENT_ID 로 단건 조회 — 연관 분석(PERF_R_IF 등)의 MCH_ID·OCCUR_DT 확인용."""
    eh = _event_hist()
    return f"""
SELECT EVENT_ID, OCCUR_DT, MCH_ID, EVENT_LEVEL, EVENT_MSG
FROM {eh}
WHERE EVENT_ID = :event_id
"""


def sql_event_by_id_oracle() -> str:
    return sql_event_by_id_mysql()


# --- 인터페이스 성능 Raw (PERF_R_IF) ---


def sql_perf_r_if_by_mch_mysql() -> str:
    """PERF_R_IF: MCH_ID + 시간 창으로 인터페이스 성능 조회.
    날짜 컬럼명은 ``NMS_PERF_IF_DT_COLUMN`` 으로 조정 (기본 ``REG_DT``).
    컬럼 ``UTIL_IN_PC``, ``UTIL_OUT_PC``, ``TRAFFIC_IN``, ``TRAFFIC_OUT`` 이
    실제 스키마와 다르면 이 파일을 수정한다."""
    t = _perf_r_if()
    dt = _perf_if_dt_column()
    return f"""
SELECT {dt} AS REG_DT, MCH_ID, IF_ID,
  UTIL_IN_PC, UTIL_OUT_PC, TRAFFIC_IN, TRAFFIC_OUT
FROM {t}
WHERE MCH_ID = :mch_id
  AND {dt} >= :window_start
  AND {dt} <= :window_end
ORDER BY {dt} DESC
LIMIT :max_rows
"""


def sql_perf_r_if_by_mch_oracle() -> str:
    """Oracle: PERF_R_IF 인터페이스 성능 (날짜 컬럼 하드닝 포함)."""
    t = _perf_r_if()
    dt = _perf_if_dt_column()
    return f"""
SELECT * FROM (
  SELECT {dt} AS REG_DT, MCH_ID, IF_ID,
    UTIL_IN_PC, UTIL_OUT_PC, TRAFFIC_IN, TRAFFIC_OUT
  FROM {t}
  WHERE MCH_ID = :mch_id
    AND {dt} >= :window_start
    AND {dt} <= :window_end
  ORDER BY {dt} DESC
)
WHERE ROWNUM <= :max_rows
"""


def pick_dialect(mysql_sql: str, oracle_sql: str) -> str:
    d = os.environ.get("NMS_SQL_DIALECT", "oracle").lower()
    return mysql_sql if d == "mysql" else oracle_sql
