"""DB 세션: 연결 문자열은 환경변수 `NMS_DATABASE_URL`만 사용 (설정 파일에 비밀 미기입)."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import bindparam as _sa_bindparam
from sqlalchemy import create_engine
from sqlalchemy import text
from sqlalchemy.engine import Engine

from nms_alarm_query.nms_db.display import build_tool_payload

_ENV_DATABASE_URL = "NMS_DATABASE_URL"


def _load_env_file() -> None:
    """패키지 루트 상위 ``workflows/nms_alarm_query/.env`` 가 있으면 로드 (이미 설정된 키는 덮어쓰지 않음)."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    # session.py: .../src/nms_alarm_query/nms_db/session.py → parents[3] = workflows/nms_alarm_query
    env_path = Path(__file__).resolve().parents[3] / ".env"
    if env_path.is_file():
        load_dotenv(env_path, override=False)


_load_env_file()


def _normalize_database_url(url: str) -> str:
    """줄바꿈·따옴표·`:3306'/db` 같은 흔한 .env 오타를 보정."""
    u = url.strip().strip("'\"")
    # 호스트:포트와 경로 사이에 잘못 들어간 따옴표 (예: ...:3306'/nms_db)
    u = re.sub(r":(\d{1,5})'/", r":\1/", u)
    return u


_engine: Engine | None = None


def get_engine() -> Engine:
    """SQLAlchemy 엔진 (프로세스당 한 번 생성 후 재사용). URL 예: ``oracle+oracledb://...``, ``mysql+pymysql://...``."""
    global _engine
    if _engine is None:
        url = _normalize_database_url(os.environ.get(_ENV_DATABASE_URL, ""))
        if not url:
            msg = (
                f"환경변수 {_ENV_DATABASE_URL} 가 설정되어 있어야 합니다. "
                "예: oracle+oracledb://user:pass@host:1521/?service_name=ORCL"
            )
            raise RuntimeError(msg)
        _engine = create_engine(url, pool_pre_ping=True)
    return _engine


def run_query(
    sql: str,
    params: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """읽기 전용 쿼리 실행 → 행을 dict 리스트로 반환.

    list/tuple 값의 파라미터(예: ``_scope_mch_ids``)는 ``IN :param`` 에
    사용할 수 있도록 expanding bindparam 으로 자동 처리한다.
    """
    engine = get_engine()
    bind_params = dict(params or {})
    stmt = text(sql)
    for key, val in bind_params.items():
        if isinstance(val, (list, tuple)):
            stmt = stmt.bindparams(_sa_bindparam(key, expanding=True))
    with engine.connect() as conn:
        result = conn.execute(stmt, bind_params)
        rows = [dict(row._mapping) for row in result]
    return rows


def rows_to_json_text(
    rows: list[dict[str, Any]],
    *,
    truncated: bool,
    kind: str = "auto",
    extra: dict[str, Any] | None = None,
) -> str:
    """LLM/에이전트에 넘길 문자열(JSON). ``summary_ko`` 에 읽기 쉬운 한국어 한 줄 요약을 넣는다."""
    payload = build_tool_payload(rows, truncated=truncated, kind=kind, extra=extra)  # type: ignore[arg-type]
    return json.dumps(payload, ensure_ascii=False, default=str, indent=2)
