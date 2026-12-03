"""
Inbox domain models.

Read-only integration hub for captured content from email (Gmail IMAP/OAuth
PKCE), RSS/Atom feeds, bookmarks, and manual captures. Items flow through
the inbox, are triaged (unread -> triaged -> archived/promoted), and can be
promoted into ON++ Source records that immediately run generate_artifacts()
so they are ready for Live Chat, Transformations, Flashcards, and Courses.

Inbox items are deliberately decoupled from social posts (social_post table,
/social router): email is not social, and RSS/Atom/bookmarks have different
provenance and staleness semantics.
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, List, Optional

from pydantic import Field

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.base import ObjectModel


class InboxItem(ObjectModel):
    """
    A single captured inbox item waiting to be triaged or promoted.

    Channels: email (Gmail via IMAP/OAuth PKCE), rss (RSS/Atom feeds),
    bookmark (manual link capture), manual (user-entered capture).
    """

    table_name: ClassVar[str] = "inbox_item"
    nullable_fields: ClassVar[set[str]] = {
        "account_id",
        "sender_or_feed",
        "url",
        "promoted_source_id",
        "received_at",
        "fetched_at",
    }

    channel: str = Field(
        ...,
        description="Capture channel: email | rss | bookmark | manual",
    )
    account_id: Optional[str] = Field(
        None,
        description="Connected account record ID (email account or RSS source), if any",
    )
    external_id: str = Field(
        ...,
        description="Platform/external message or feed entry ID (dedup key with channel)",
    )
    title: str = Field(..., description="Item title / subject / feed entry title")
    sender_or_feed: Optional[str] = Field(
        None,
        description="Sender email address or feed title/URL",
    )
    content: str = Field(..., description="Full item body content")
    url: Optional[str] = Field(
        None, description="Original item URL / permalink, if any"
    )
    status: str = Field(
        "unread",
        description="Triaging lifecycle: unread | triaged | archived | promoted",
    )
    promoted_source_id: Optional[str] = Field(
        None,
        description="ON++ source record ID if this item was promoted to a source",
    )
    received_at: Optional[datetime] = Field(
        None, description="When the item was originally received/published"
    )
    fetched_at: Optional[datetime] = Field(
        None, description="When ON++ fetched this item into the inbox"
    )

    @classmethod
    async def get_by_channel(
        cls, channel: str, limit: int = 50, offset: int = 0
    ) -> List["InboxItem"]:
        """Get inbox items for a channel, newest first."""
        results = await repo_query(
            "SELECT * FROM inbox_item WHERE channel = $channel "
            "ORDER BY received_at DESC LIMIT $limit START $offset",
            {"channel": channel, "limit": limit, "offset": offset},
        )
        return [cls(**row) for row in results] if results else []

    @classmethod
    async def get_untriaged(
        cls, limit: int = 50
    ) -> List["InboxItem"]:
        """Get inbox items not yet triaged (status = unread)."""
        results = await repo_query(
            "SELECT * FROM inbox_item WHERE status = $status "
            "ORDER BY received_at DESC LIMIT $limit",
            {"status": "unread", "limit": limit},
        )
        return [cls(**row) for row in results] if results else []

    @classmethod
    async def get_by_source(cls, source_id: str) -> Optional["InboxItem"]:
        """Get the inbox item linked to an ON++ source."""
        results = await repo_query(
            "SELECT * FROM inbox_item WHERE promoted_source_id = $sid",
            {"sid": ensure_record_id(source_id)},
        )
        return cls(**results[0]) if results else None

    @property
    def is_promoted(self) -> bool:
        """True if this item has been promoted to a Source record."""
        return self.status == "promoted" or self.promoted_source_id is not None
