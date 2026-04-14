"""NMS DB 접속 및 고정 SQL (동적 SQL 없음)."""

from nms_alarm_query.nms_db.session import get_engine
from nms_alarm_query.nms_db.session import run_query

__all__ = ["get_engine", "run_query"]
