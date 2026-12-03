"""
Inbox API router (Commit 12).

Decouples email/RSS/bookmark capture from the social feed (/social):
- GET    /inbox/items             list inbox items (channel/status filter)
- POST   /inbox/items/{id}/status triage status transition
- POST   /inbox/items/{id}/promote promote an inbox item to a Source + generate_artifacts
- POST   /inbox/sync/gmail        sync a Gmail account into inbox_item
- POST   /inbox/sync/rss          sync an RSS/Atom feed into inbox_item

Gmail accounts and synced messages live here, not under /social, keeping
/social strictly for social platforms (Pinterest, Instagram, TikTok, etc.).
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from open_notebook.exceptions import (
    ExternalServiceError,
    InvalidInputError,
    NotFoundError,
)
from open_notebook.services.inbox_service import InboxService

router = APIRouter(prefix="/inbox", tags=["inbox"])


# ─── Request/Response models ──────────────────────────────────────


class InboxItemResponse(BaseModel):
    id: str
    channel: str
    account_id: Optional[str] = None
    external_id: str
    title: str
    sender_or_feed: Optional[str] = None
    content: str
    url: Optional[str] = None
    status: str
    promoted_source_id: Optional[str] = None
    received_at: Optional[str] = None
    fetched_at: Optional[str] = None
    created: Optional[str] = None
    updated: Optional[str] = None
    is_promoted: bool = False


class StatusUpdateRequest(BaseModel):
    status: str = Field(
        ..., description="Triaging lifecycle: unread | triaged | archived | promoted"
    )


class PromoteResponse(BaseModel):
    source_id: str
    item_id: str
    message: str


class SyncGmailRequest(BaseModel):
    account_id: str = Field(..., description="Connected Gmail social_account record ID")
    limit: int = Field(50, ge=1, le=200, description="Max messages to fetch")


class SyncRssRequest(BaseModel):
    feed_url: str = Field(..., description="RSS/Atom feed URL")
    account_id: Optional[str] = Field(None, description="Optional linked account ID")
    limit: int = Field(50, ge=1, le=200, description="Max entries to fetch")


class SyncResponse(BaseModel):
    channel: str
    fetched_count: int
    message: str


# ─── Items ─────────────────────────────────────────────────────────


@router.get("/items", response_model=List[InboxItemResponse])
async def list_inbox_items(
    channel: Optional[str] = Query(
        None, description="Filter by channel: email | rss | bookmark | manual"
    ),
    status: Optional[str] = Query(
        None, description="Filter by status: unread | triaged | archived | promoted"
    ),
    limit: int = Query(50, ge=1, le=200, description="Max items to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
):
    """List inbox items, optionally filtered by channel and status."""
    items = await InboxService.list_items(
        channel=channel, status=status, limit=limit, offset=offset
    )
    return [
        InboxItemResponse(
            id=str(i.id),
            channel=i.channel,
            account_id=i.account_id,
            external_id=i.external_id,
            title=i.title,
            sender_or_feed=i.sender_or_feed,
            content=i.content,
            url=i.url,
            status=i.status,
            promoted_source_id=i.promoted_source_id,
            received_at=i.received_at.isoformat() if i.received_at else None,
            fetched_at=i.fetched_at.isoformat() if i.fetched_at else None,
            created=i.created.isoformat() if i.created else None,
            updated=i.updated.isoformat() if i.updated else None,
            is_promoted=i.is_promoted,
        )
        for i in items
    ]


@router.post("/items/{item_id}/status", response_model=InboxItemResponse)
async def update_inbox_status(item_id: str, request: StatusUpdateRequest):
    """Transition the triage status of an inbox item."""
    try:
        item = await InboxService.update_status(item_id, request.status)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Inbox item not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger = __import__("loguru").logger
        logger.error(f"Status update failed for {item_id}: {e}")
        raise HTTPException(status_code=500, detail="Status update failed")

    return InboxItemResponse(
        id=str(item.id),
        channel=item.channel,
        account_id=item.account_id,
        external_id=item.external_id,
        title=item.title,
        sender_or_feed=item.sender_or_feed,
        content=item.content,
        url=item.url,
        status=item.status,
        promoted_source_id=item.promoted_source_id,
        received_at=item.received_at.isoformat() if item.received_at else None,
        fetched_at=item.fetched_at.isoformat() if item.fetched_at else None,
        created=item.created.isoformat() if item.created else None,
        updated=item.updated.isoformat() if item.updated else None,
        is_promoted=item.is_promoted,
    )


@router.post("/items/{item_id}/promote", response_model=PromoteResponse)
async def promote_inbox_item(item_id: str, notebook_id: Optional[str] = Query(None)):
    """Promote an inbox item to an ON++ Source record.

    Creates the Source, immediately runs generate_artifacts() so the source
    has raw/dense_facts/hierarchical_summary ready for chat, flashcards,
    and courses, and sets source.last_synced_at.
    """
    try:
        result = await InboxService.promote_inbox_item(
            item_id, notebook_id=notebook_id
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Inbox item not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ExternalServiceError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger = __import__("loguru").logger
        logger.error(f"Promotion failed for {item_id}: {e}")
        raise HTTPException(status_code=500, detail="Promotion failed")

    return PromoteResponse(**result)


# ─── Connectors ───────────────────────────────────────────────────


@router.post("/sync/gmail", response_model=SyncResponse)
async def sync_gmail(request: SyncGmailRequest):
    """Fetch recent Gmail messages for a connected account into inbox_item.

    Decoupled from /social: Gmail messages surface under /api/inbox.
    """
    try:
        items = await InboxService.sync_gmail_account(
            request.account_id, limit=request.limit
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Gmail account not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ExternalServiceError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger = __import__("loguru").logger
        logger.error(f"Gmail sync failed: {e}")
        raise HTTPException(status_code=500, detail="Gmail sync failed")

    return SyncResponse(
        channel="email",
        fetched_count=len(items),
        message=f"Fetched {len(items)} new Gmail messages",
    )


@router.post("/sync/rss", response_model=SyncResponse)
async def sync_rss(request: SyncRssRequest):
    """Fetch an RSS/Atom feed and upsert entries into inbox_item.

    Dedupes on (channel="rss", external_id) so repeated syncs never
    duplicate entries. Zero API key required.
    """
    try:
        items = await InboxService.sync_rss_feed(
            request.feed_url, account_id=request.account_id
        )
    except ExternalServiceError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger = __import__("loguru").logger
        logger.error(f"RSS sync failed: {e}")
        raise HTTPException(status_code=500, detail="RSS sync failed")

    return SyncResponse(
        channel="rss",
        fetched_count=len(items),
        message=f"Fetched {len(items)} new RSS items",
    )
