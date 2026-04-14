"""Env-based scope filter for MCH_ID and DEPT (read-only helpers).

Environment variables
---------------------
NMS_SCOPE_MCH_ID
    Comma-separated MCH_ID integers to restrict all MCH-aware queries.
    Example: ``NMS_SCOPE_MCH_ID=101,102,105``
    Leave unset (or empty) to disable scope filtering (all equipment visible).

NMS_SCOPE_DEPT
    Department/organization code.  Informational — queries that join
    MCH_INFO can optionally filter on this value via the column named
    by ``NMS_SCOPE_DEPT_COLUMN``.  SQL injection of DEPT scope is
    schema-dependent and must be wired up per-query.
    Example: ``NMS_SCOPE_DEPT=CORE_NET``

NMS_SCOPE_DEPT_COLUMN
    Column name on MCH_INFO (or MCH_UI_INFO) that holds the department
    code.  Default: ``DEPT_CD``.
"""

from __future__ import annotations

import os
import re

_ENV_SCOPE_MCH_ID = "NMS_SCOPE_MCH_ID"
_ENV_SCOPE_DEPT = "NMS_SCOPE_DEPT"
_ENV_SCOPE_DEPT_COL = "NMS_SCOPE_DEPT_COLUMN"


def get_scope_mch_ids() -> list[int] | None:
    """Return list of MCH_IDs from ``NMS_SCOPE_MCH_ID``, or ``None`` if unset."""
    raw = os.environ.get(_ENV_SCOPE_MCH_ID, "").strip()
    if not raw:
        return None
    try:
        ids = [int(x.strip()) for x in raw.split(",") if x.strip()]
        return ids or None
    except ValueError:
        return None


def get_scope_dept() -> str | None:
    """Return DEPT scope string from ``NMS_SCOPE_DEPT``, or ``None`` if unset."""
    return os.environ.get(_ENV_SCOPE_DEPT, "").strip() or None


def get_scope_dept_column() -> str:
    """Column name for department code on MCH_INFO (default ``DEPT_CD``)."""
    c = os.environ.get(_ENV_SCOPE_DEPT_COL, "DEPT_CD").strip()
    if not re.fullmatch(r"[A-Za-z0-9_]+", c):
        return "DEPT_CD"
    return c


def scope_is_active() -> bool:
    """Return ``True`` if any scope filter is configured."""
    return bool(get_scope_mch_ids() or get_scope_dept())


def mch_scope_where(*, alias: str = "") -> str:
    """Return ``' AND {alias.}MCH_ID IN :_scope_mch_ids'`` if MCH scope is active, else ``''``.

    Embed this into WHERE clauses *before* any LIMIT / OFFSET / FETCH clause
    so the scope is applied prior to pagination.

    Example::

        sql = f\"\"\"
        SELECT ...
        FROM {table}
        WHERE OCCUR_DT >= :window_start{mch_scope_where(alias='e')}
        ORDER BY ...
        \"\"\"
    """
    ids = get_scope_mch_ids()
    if not ids:
        return ""
    prefix = f"{alias}." if alias else ""
    return f" AND {prefix}MCH_ID IN :_scope_mch_ids"


def mch_scope_params() -> dict:
    """Return ``{_scope_mch_ids: [...]}`` if MCH scope is active, else ``{}``."""
    ids = get_scope_mch_ids()
    return {"_scope_mch_ids": ids} if ids else {}
