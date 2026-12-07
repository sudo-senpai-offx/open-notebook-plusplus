"""
Runtime error capture for the verbose Dashboard.

Captures unhandled exceptions to a SurrealDB `runtime_error` table so they
can be reviewed in the Dashboard and shared for debugging. Never raises -
if capture itself fails, it silently swallows.
"""

from __future__ import annotations

import hashlib
import json
import traceback
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

from fastapi import Request

from open_notebook.database.repository import db_connection, repo_query


def _sanitize_params(params: Dict[str, Any]) -> Dict[str, Any]:
    """Redact sensitive fields from request params."""
    sensitive = {"password", "token", "api_key", "authorization", "secret", "key"}
    result: Dict[str, Any] = {}
    for k, v in params.items():
        if any(s in k.lower() for s in sensitive):
            result[k] = "***REDACTED***"
        else:
            result[k] = v
    return result


def _fingerprint(
    exception_type: str, endpoint: str, last_trace_line: str
) -> str:
    """Stable hash for deduplicating identical errors."""
    raw = f"{exception_type}:{endpoint}:{last_trace_line}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _escape_sql_string(value: str) -> str:
    """Escape a string for safe inclusion in SurrealQL."""
    return value.replace("'", "''").replace("\\", "\\\\")


async def capture_error(
    request: Request,
    exc: Exception,
    severity: str = "error",
) -> None:
    """Capture an exception to the runtime_error table.

    Upserts by fingerprint: same error increments count + last_seen_at.
    Never raises - capture failures are silently swallowed.
    """
    try:
        tb_str = traceback.format_exc()
        tb_lines = tb_str.splitlines()
        last_line = tb_lines[-1] if tb_lines else str(exc)
        fp = _fingerprint(type(exc).__name__, request.url.path, last_line)

        # Check for existing error by fingerprint
        existing = await repo_query(
            "SELECT id, count FROM runtime_error WHERE fingerprint = $fp",
            {"fp": fp},
        )

        # Build params dict for the error record
        params: Dict[str, Any] = {}
        try:
            params = dict(request.query_params)
        except Exception:
            params = {}

        if request.method == "POST":
            try:
                body = await request.json()
                if isinstance(body, dict):
                    params.update(body)
            except Exception:
                pass

        params = _sanitize_params(params)
        params_json = json.dumps(params)

        endpoint = _escape_sql_string(request.url.path)
        method = _escape_sql_string(request.method)
        exception_type = _escape_sql_string(type(exc).__name__)
        exception_message = _escape_sql_string(str(exc))
        traceback_escaped = _escape_sql_string(tb_str)
        request_params_json = _escape_sql_string(params_json)
        request_id_val = getattr(request.state, "request_id", None)
        provider_active_val = getattr(request.state, "provider_used", None)
        model_used_val = getattr(request.state, "model_used", None)

        request_id_sql = (
            f"'{_escape_sql_string(str(request_id_val))}'"
            if request_id_val
            else "''"
        )
        provider_active_sql = (
            f"'{_escape_sql_string(str(provider_active_val))}'"
            if provider_active_val
            else "''"
        )
        model_used_sql = (
            f"'{_escape_sql_string(str(model_used_val))}'"
            if model_used_val
            else "''"
        )

        if existing:
            await repo_query(
                "UPDATE runtime_error SET count = count + 1, last_seen_at = time::now() WHERE fingerprint = $fp",
                {"fp": fp},
            )
        else:
            async with db_connection() as conn:
                await conn.query(
                    f"""CREATE runtime_error SET
                        fingerprint = '{fp}',
                        severity = '{severity}',
                        endpoint = '{endpoint}',
                        method = '{method}',
                        exception_type = '{exception_type}',
                        exception_message = '{exception_message}',
                        traceback = '{traceback_escaped}',
                        request_params = '{request_params_json}',
                        request_id = {request_id_sql},
                        provider_active = {provider_active_sql},
                        model_used = {model_used_sql},
                        count = 1,
                        created_at = time::now(),
                        last_seen_at = time::now()"""
                )
    except Exception:
        # Error capture must never fail the primary error path
        pass


async def get_recent_errors(limit: int = 50) -> list[Dict[str, Any]]:
    """Fetch most recent errors for the Dashboard."""
    rows = await repo_query(
        """
        SELECT * FROM runtime_error
        ORDER BY last_seen_at DESC
        LIMIT $limit
        """,
        {"limit": limit},
    )
    return rows or []


async def get_error_detail(error_id: str) -> Optional[Dict[str, Any]]:
    """Fetch a single error by ID."""
    rows = await repo_query(
        "SELECT * FROM runtime_error WHERE id = $id",
        {"id": error_id},
    )
    return rows[0] if rows else None


async def purge_old_errors(days: int = 30) -> int:
    """Purge errors older than N days. Returns count deleted."""
    from datetime import timedelta

    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    result = await repo_query(
        "DELETE FROM runtime_error WHERE created_at < $cutoff",
        {"cutoff": cutoff},
    )
    return len(result) if result else 0
