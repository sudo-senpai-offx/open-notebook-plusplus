"""
Runtime error capture API for the verbose Dashboard.

Endpoints:
- GET /api/errors - list recent errors
- GET /api/errors/{error_id} - get error detail
- POST /api/errors/capture - client-side error capture
- POST /api/errors/purge - purge old errors
"""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

import json

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from open_notebook.errors.capture import (
    capture_error,
    get_error_detail,
    get_recent_errors,
    purge_old_errors,
)
from open_notebook.database.repository import repo_create, repo_query

router = APIRouter(prefix="/errors", tags=["errors"])


class ErrorResponse(BaseModel):
    id: str
    fingerprint: str
    severity: str
    endpoint: str
    method: str
    exception_type: str
    exception_message: str
    traceback: Optional[str] = None
    request_params: Optional[str] = None
    request_id: Optional[str] = None
    provider_active: Optional[str] = None
    model_used: Optional[str] = None
    created_at: Optional[str] = None
    last_seen_at: Optional[str] = None
    count: Optional[int] = None


class ErrorCaptureRequest(BaseModel):
    exception_type: str
    exception_message: str
    traceback: Optional[str] = None
    endpoint: Optional[str] = None
    method: Optional[str] = "POST"
    severity: Optional[str] = "error"
    request_params: Optional[Dict[str, Any]] = None
    provider_active: Optional[str] = None
    model_used: Optional[str] = None
    client_route: Optional[str] = None
    client_action: Optional[str] = None


@router.get("", response_model=List[ErrorResponse])
async def list_errors(limit: int = Query(default=50, le=200)):
    """Get recent runtime errors for the Dashboard."""
    rows = await get_recent_errors(limit=limit)
    return [
        ErrorResponse(
            id=str(r.get("id", "")),
            fingerprint=r.get("fingerprint", ""),
            severity=r.get("severity", ""),
            endpoint=r.get("endpoint", ""),
            method=r.get("method", ""),
            exception_type=r.get("exception_type", ""),
            exception_message=r.get("exception_message", ""),
            traceback=r.get("traceback"),
            request_params=r.get("request_params"),
            request_id=r.get("request_id"),
            provider_active=r.get("provider_active"),
            model_used=r.get("model_used"),
            created_at=str(r.get("created_at", "")) if r.get("created_at") else None,
            last_seen_at=str(r.get("last_seen_at", "")) if r.get("last_seen_at") else None,
            count=r.get("count"),
        )
        for r in rows
    ]


@router.get("/{error_id}", response_model=ErrorResponse)
async def get_error(error_id: str):
    """Get a single error detail."""
    row = await get_error_detail(error_id)
    if not row:
        raise HTTPException(status_code=404, detail="Error not found")
    return ErrorResponse(
        id=str(row.get("id", "")),
        fingerprint=row.get("fingerprint", ""),
        severity=row.get("severity", ""),
        endpoint=row.get("endpoint", ""),
        method=row.get("method", ""),
        exception_type=row.get("exception_type", ""),
        exception_message=row.get("exception_message", ""),
        traceback=row.get("traceback"),
        request_params=row.get("request_params"),
        request_id=row.get("request_id"),
        provider_active=row.get("provider_active"),
        model_used=row.get("model_used"),
        created_at=str(row.get("created_at", "")) if row.get("created_at") else None,
        last_seen_at=str(row.get("last_seen_at", "")) if row.get("last_seen_at") else None,
        count=row.get("count"),
    )


@router.post("/capture")
async def capture_client_error(request: Request, body: ErrorCaptureRequest):
    """Client-side error capture endpoint for frontend errors."""
    from open_notebook.errors.capture import _fingerprint, _sanitize_params
    from open_notebook.database.repository import repo_create, repo_query

    try:
        fp = _fingerprint(
            body.exception_type,
            body.endpoint or "unknown",
            body.traceback.splitlines()[-1] if body.traceback else str(body.exception_message),
        )

        existing = await repo_query(
            "SELECT id, count FROM runtime_error WHERE fingerprint = $fp",
            {"fp": fp},
        )

        now = datetime.now(timezone.utc)

        if existing:
            await repo_query(
                "UPDATE runtime_error SET count = count + 1, last_seen_at = time::now() WHERE fingerprint = $fp",
                {"fp": fp},
            )
        else:
            await repo_create("runtime_error", {
                "fingerprint": fp,
                "severity": body.severity or "error",
                "endpoint": body.endpoint or "unknown",
                "method": body.method or "POST",
                "exception_type": body.exception_type,
                "exception_message": body.exception_message,
                "traceback": body.traceback or "",
                "request_params": json.dumps(_sanitize_params(body.request_params or {})),
                "request_id": body.client_route or "",
                "provider_active": body.provider_active or "",
                "model_used": body.model_used or "",
                "count": 1,
                "created_at": now,
                "last_seen_at": now,
            })

        return {"status": "captured", "fingerprint": fp}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/purge")
async def purge_errors(days: int = Query(default=30, ge=1, le=365)):
    """Purge errors older than N days."""
    count = await purge_old_errors(days=days)
    return {"purged": count}
