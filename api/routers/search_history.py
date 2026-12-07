"""Notebook-Scoped Search & Ask History API (P1-1).

Reads from the `saved_search` and `ask_history` tables (migrations 77/78)
which have `notebook_id` fields. No domain models exist for these tables,
so queries go through repo_query directly.
"""

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
from datetime import datetime

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.exceptions import NotFoundError, OpenNotebookError

router = APIRouter()


class SearchHistoryItem(BaseModel):
    id: str
    notebook_id: Optional[str] = None
    query: str
    results_count: int = 0
    created: Optional[str] = None


class SearchHistoryListResponse(BaseModel):
    items: List[SearchHistoryItem]
    total: int


@router.get("/search/history", response_model=SearchHistoryListResponse)
async def list_search_history(
    notebook_id: Optional[str] = Query(
        None, description="Filter by notebook ID (omitted = global)"
    ),
    limit: int = Query(20, ge=1, le=100, description="Max items to return"),
):
    """List search history entries, optionally scoped to a notebook.

    Reads from `saved_search` table. When notebook_id is provided, only
    searches saved within that notebook are returned.
    """
    try:
        if notebook_id:
            # Verify the notebook exists
            rows = await repo_query(
                "SELECT id FROM notebook WHERE id = $nid",
                {"nid": ensure_record_id(notebook_id)},
            )
            if not rows:
                raise HTTPException(status_code=404, detail="Notebook not found")

        where_clause = "WHERE notebook_id = $nid" if notebook_id else ""
        params: Dict[str, Any] = {"limit": limit}
        if notebook_id:
            params["nid"] = ensure_record_id(notebook_id)

        rows = await repo_query(
            f"""
            SELECT id, notebook_id, query, results_count, created
            FROM saved_search
            {where_clause}
            ORDER BY created DESC
            LIMIT $limit
            """,
            params,
        ) or []

        items = [
            SearchHistoryItem(
                id=str(r.get("id") or ""),
                notebook_id=str(r.get("notebook_id") or "") if r.get("notebook_id") else None,
                query=str(r.get("query") or ""),
                results_count=int(r.get("results_count") or 0),
                created=str(r.get("created") or "") if r.get("created") else None,
            )
            for r in rows
        ]

        return SearchHistoryListResponse(items=items, total=len(items))
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error listing search history: {e}")
        raise HTTPException(status_code=500, detail="Error listing search history")


class AskHistoryItem(BaseModel):
    id: str
    notebook_id: Optional[str] = None
    question: str
    answer_summary: Optional[str] = None
    created: Optional[str] = None


class AskHistoryListResponse(BaseModel):
    items: List[AskHistoryItem]
    total: int


@router.get("/ask/history", response_model=AskHistoryListResponse)
async def list_ask_history(
    notebook_id: Optional[str] = Query(
        None, description="Filter by notebook ID (omitted = global)"
    ),
    limit: int = Query(20, ge=1, le=100, description="Max items to return"),
):
    """List Ask history entries, optionally scoped to a notebook.

    Reads from `ask_history` table. When notebook_id is provided, only
    Ask queries run within that notebook's scope are returned.
    """
    try:
        if notebook_id:
            rows = await repo_query(
                "SELECT id FROM notebook WHERE id = $nid",
                {"nid": ensure_record_id(notebook_id)},
            )
            if not rows:
                raise HTTPException(status_code=404, detail="Notebook not found")

        where_clause = "WHERE notebook_id = $nid" if notebook_id else ""
        params: Dict[str, Any] = {"limit": limit}
        if notebook_id:
            params["nid"] = ensure_record_id(notebook_id)

        rows = await repo_query(
            f"""
            SELECT id, notebook_id, question, answer_summary, created
            FROM ask_history
            {where_clause}
            ORDER BY created DESC
            LIMIT $limit
            """,
            params,
        ) or []

        items = [
            AskHistoryItem(
                id=str(r.get("id") or ""),
                notebook_id=str(r.get("notebook_id") or "") if r.get("notebook_id") else None,
                question=str(r.get("question") or ""),
                answer_summary=str(r.get("answer_summary") or "") if r.get("answer_summary") else None,
                created=str(r.get("created") or "") if r.get("created") else None,
            )
            for r in rows
        ]

        return AskHistoryListResponse(items=items, total=len(items))
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error listing ask history: {e}")
        raise HTTPException(status_code=500, detail="Error listing ask history")
