"""
Inbox service for decoupled email/RSS/bookmark capture (Commit 12).

Inbox items are deliberately decoupled from social posts (social_post table,
/social router): email is not social, and RSS/Atom/bookmarks have different
provenance and staleness semantics.

Zero-cost connectors:
- Gmail: OAuth PKCE via social_account (platform="gmail"), read-only IMAP-equivalent
  through the Gmail API — no API key beyond the OAuth credentials already used by /social.
- RSS/Atom: plain HTTP GET + xml.etree.ElementTree — no API key, no OAuth.

Promotion: promote_inbox_item() creates a Source record and immediately runs
generate_artifacts() so promoted items are ready for Live Chat, Transformations,
Flashcards, and Course Generation with zero extra LLM calls.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from loguru import logger

from open_notebook.database.repository import repo_query
from open_notebook.domain.inbox import InboxItem
from open_notebook.domain.notebook import Source
from open_notebook.domain.social import SocialAccount, SocialPlatform
from open_notebook.exceptions import (
    ExternalServiceError,
    InvalidInputError,
    NotFoundError,
)
from open_notebook.preprocess.artifacts import generate_artifacts
from open_notebook.utils.encryption import decrypt_value


class InboxService:
    """Service for managing inbox items and zero-cost capture connectors."""

    # ── Item CRUD ──────────────────────────────────────────────────

    @classmethod
    async def list_items(
        cls,
        channel: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[InboxItem]:
        """List inbox items, optionally filtered by channel and status."""
        conditions: List[str] = []
        params: Dict[str, Any] = {"limit": limit, "offset": offset}
        if channel:
            conditions.append("channel = $channel")
            params["channel"] = channel
        if status:
            conditions.append("status = $status")
            params["status"] = status
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        query = (
            f"SELECT * FROM inbox_item {where} "
            f"ORDER BY received_at DESC LIMIT $limit START $offset"
        )
        results = await repo_query(query, params)
        return [InboxItem(**row) for row in results] if results else []

    @classmethod
    async def get_item(cls, item_id: str) -> InboxItem:
        """Get a single inbox item by ID."""
        try:
            return await InboxItem.get(item_id)
        except NotFoundError:
            raise
        except Exception as e:
            logger.error(f"Error fetching inbox item {item_id}: {e}")
            raise ExternalServiceError(f"Failed to fetch inbox item: {e}")

    @classmethod
    async def update_status(cls, item_id: str, status: str) -> InboxItem:
        """Update the triage status of an inbox item."""
        valid = {"unread", "triaged", "archived", "promoted"}
        if status not in valid:
            raise InvalidInputError(f"Invalid status: {status}")
        item = await cls.get_item(item_id)
        item.status = status
        await item.save()
        return item

    # ── Zero-cost connectors ───────────────────────────────────────

    @classmethod
    async def sync_rss_feed(
        cls, feed_url: str, account_id: Optional[str] = None
    ) -> List[InboxItem]:
        """Fetch an RSS/Atom feed and upsert entries into inbox_item.

        Dedupes on (channel="rss", external_id) so repeated syncs never
        duplicate entries. Returns newly inserted items.
        """
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                feed_url,
                headers={"Accept": "application/rss+xml, application/atom+xml"},
            )
            if resp.status_code >= 400:
                raise ExternalServiceError(
                    f"RSS feed fetch failed: HTTP {resp.status_code}"
                )
            content = resp.text

        items = cls._parse_rss_or_atom(content, feed_url)
        inserted: List[InboxItem] = []
        now = datetime.now(timezone.utc)

        for entry in items:
            external_id = entry["external_id"]
            # Dedup check on (channel, external_id)
            existing = await repo_query(
                "SELECT * FROM inbox_item WHERE channel = 'rss' AND external_id = $eid",
                {"eid": external_id},
            )
            if existing:
                continue

            item = InboxItem(
                channel="rss",
                account_id=account_id,
                external_id=external_id,
                title=entry["title"],
                sender_or_feed=feed_url,
                content=entry["content"],
                url=entry.get("url"),
                status="unread",
                received_at=entry.get("received_at"),
                fetched_at=now,
            )
            await item.save()
            inserted.append(item)

        logger.info(
            f"RSS sync {feed_url}: {len(inserted)} new items from {len(items)} total"
        )
        return inserted

    @classmethod
    async def sync_gmail_account(cls, account_id: str, limit: int = 50) -> List[InboxItem]:
        """Fetch recent Gmail messages for a connected account into inbox_item.

        Decoupled from /social: Gmail messages surface under /api/inbox, not
        the social feed. Uses the social_account OAuth credentials (platform=gmail).
        """
        account = await SocialAccount.get(account_id)
        if not account or account.platform != SocialPlatform.GMAIL:
            raise NotFoundError(f"Gmail account {account_id} not found")
        if not account.is_active:
            raise InvalidInputError(f"Gmail account {account_id} is not active")

        # Refresh token if needed
        if account.is_token_expired():
            from open_notebook.services.social_media_service import (
                SocialMediaService,
            )

            refreshed = await SocialMediaService.refresh_access_token(account)
            if not refreshed:
                account.sync_error = "Token refresh failed"
                await account.save()
                raise ExternalServiceError("Gmail token refresh failed")

        access_token = decrypt_value(account.access_token.get_secret_value())
        now = datetime.now(timezone.utc)
        inserted: List[InboxItem] = []

        async with httpx.AsyncClient(timeout=30.0) as client:
            # List recent messages
            resp = await client.get(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages",
                headers={"Authorization": f"Bearer {access_token}"},
                params={"maxResults": limit, "labelIds": "INBOX"},
            )
            if resp.status_code >= 400:
                raise ExternalServiceError(f"Gmail list failed: HTTP {resp.status_code}")

            messages = resp.json().get("messages", [])
            for msg in messages[:limit]:
                msg_id = msg["id"]
                # Dedup on (channel="email", external_id=message id)
                existing = await repo_query(
                    "SELECT * FROM inbox_item WHERE channel = 'email' AND external_id = $eid",
                    {"eid": msg_id},
                )
                if existing:
                    continue

                # Get full message metadata
                msg_resp = await client.get(
                    f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{msg_id}",
                    headers={"Authorization": f"Bearer {access_token}"},
                    params={
                        "format": "metadata",
                        "metadataHeaders": ["From", "Subject", "Date"],
                    },
                )
                if msg_resp.status_code != 200:
                    continue

                msg_data = msg_resp.json()
                headers = {
                    h["name"]: h["value"]
                    for h in msg_data.get("payload", {}).get("headers", [])
                }
                subject = headers.get("Subject", "")
                sender = headers.get("From", "")
                date_str = headers.get("Date", "")
                body = msg_data.get("snippet", "")

                item = InboxItem(
                    channel="email",
                    account_id=account_id,
                    external_id=msg_id,
                    title=subject or "(no subject)",
                    sender_or_feed=sender,
                    content=body,
                    url=f"https://mail.google.com/mail/u/0/#inbox/{msg_id}",
                    status="unread",
                    received_at=datetime.fromisoformat(date_str) if date_str else None,
                    fetched_at=now,
                )
                await item.save()
                inserted.append(item)

        # Update account sync tracking
        account.last_sync_at = now
        account.sync_error = None
        await account.save()

        logger.info(f"Gmail sync {account_id}: {len(inserted)} new items")
        return inserted

    # ── Parsing helpers ────────────────────────────────────────────

    @classmethod
    def _parse_rss_or_atom(
        cls, xml_content: str, feed_url: str
    ) -> List[Dict[str, Any]]:
        """Parse RSS 2.0 or Atom 1.0 into a uniform entry list."""
        entries: List[Dict[str, Any]] = []
        try:
            root = ET.fromstring(xml_content)
        except ET.ParseError as e:
            logger.warning(f"Failed to parse feed {feed_url}: {e}")
            return entries

        tag = root.tag.lower()
        # Strip namespace prefix
        if "}" in tag:
            tag = tag.split("}", 1)[1]

        if tag == "rss":
            channel = root.find("channel")
            if channel is None:
                return entries
            for item in channel.findall("item"):
                entries.append(cls._rss_item_to_entry(item))
        elif tag == "feed":
            # Atom 1.0
            ns = "{http://www.w3.org/2005/Atom}"
            for entry_el in root.findall(f"{ns}entry"):
                entries.append(cls._atom_entry_to_entry(entry_el, ns))

        return entries

    @classmethod
    def _rss_item_to_entry(cls, item_el: ET.Element) -> Dict[str, Any]:
        def text(tag: str) -> str:
            el = item_el.find(tag)
            return el.text.strip() if el is not None and el.text else ""

        title = text("title") or "(no title)"
        link_el = item_el.find("link")
        url = link_el.text.strip() if link_el is not None and link_el.text else None
        desc_el = item_el.find("description")
        content = desc_el.text.strip() if desc_el is not None and desc_el.text else ""
        guid_el = item_el.find("guid")
        external_id = (
            guid_el.text.strip()
            if guid_el is not None and guid_el.text
            else (url or title)
        )
        pub_date = item_el.find("pubDate")
        received_at = None
        if pub_date is not None and pub_date.text:
            try:
                from email.utils import parsedate_to_datetime

                received_at = parsedate_to_datetime(pub_date.text.strip())
            except Exception:
                received_at = None

        return {
            "external_id": external_id,
            "title": title,
            "content": content,
            "url": url,
            "received_at": received_at,
        }

    @classmethod
    def _atom_entry_to_entry(
        cls, entry_el: ET.Element, ns: str
    ) -> Dict[str, Any]:
        def text(tag: str) -> str:
            el = entry_el.find(f"{ns}{tag}")
            return el.text.strip() if el is not None and el.text else ""

        title = text("title") or "(no title)"
        content_el = entry_el.find(f"{ns}content")
        content = (
            content_el.text.strip()
            if content_el is not None and content_el.text
            else text("summary")
        )
        url = None
        for link_el in entry_el.findall(f"{ns}link"):
            if link_el.get("rel") in (None, "alternate") and link_el.get("href"):
                url = link_el.get("href")
                break
        id_el = entry_el.find(f"{ns}id")
        external_id = id_el.text.strip() if id_el is not None and id_el.text else url or title
        updated_el = entry_el.find(f"{ns}updated")
        received_at = None
        if updated_el is not None and updated_el.text:
            try:
                received_at = datetime.fromisoformat(updated_el.text.strip())
            except Exception:
                received_at = None

        return {
            "external_id": external_id,
            "title": title,
            "content": content,
            "url": url,
            "received_at": received_at,
        }

    # ── Promotion ──────────────────────────────────────────────────

    @classmethod
    async def promote_inbox_item(
        cls, item_id: str, notebook_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Promote an inbox item to an ON++ Source record.

        1. Creates a Source record with provenance metadata and links it to
           notebook_id.
        2. Immediately invokes generate_artifacts(source.full_text) and
           persists source.artifacts (raw, dense_facts, hierarchical_summary)
           plus source.last_synced_at = now.
        3. Marks the inbox item as promoted with promoted_source_id set.

        Returns {source_id, item_id, message}.
        """
        item = await cls.get_item(item_id)
        if item.is_promoted:
            raise InvalidInputError(
                f"Inbox item {item_id} is already promoted to source "
                f"{item.promoted_source_id}"
            )

        # Build source content from inbox item
        channel_label = {
            "email": "Email",
            "rss": "RSS Feed",
            "bookmark": "Bookmark",
            "manual": "Manual Capture",
        }.get(item.channel, item.channel)

        received_str = (
            item.received_at.isoformat() if item.received_at else "N/A"
        )
        sender_str = (
            f"Sender/Feed: {item.sender_or_feed}"
            if item.sender_or_feed
            else ""
        )
        source_str = f"Source: {item.url}" if item.url else ""
        source_content = f"""
{channel_label} Content
Channel: {item.channel}
{sender_str}
Received: {received_str}

{item.content}

{source_str}
""".strip()

        source = Source(
            title=item.title,
            content=source_content,
            full_text=item.content,
            notebook_id=notebook_id,
            metadata={
                "inbox_item_id": str(item.id),
                "channel": item.channel,
                "source_type": "inbox",
                "external_id": item.external_id,
                "url": item.url,
                "sender_or_feed": item.sender_or_feed,
            },
            imported_from_social=False,
            last_synced_at=datetime.now(timezone.utc),
        )
        await source.save()

        # Link source to notebook if specified
        if notebook_id:
            await source.relate("refers_to", notebook_id)

        # Generate artifacts immediately (zero-LLM-cost)
        if source.full_text and source.full_text.strip():
            try:
                art = generate_artifacts(
                    source.full_text, source_id=str(source.id)
                )
                source.artifacts = art.to_dict()
                await source.save()
                logger.info(
                    f"Generated artifacts for promoted inbox item {item_id} "
                    f"-> source {source.id}: "
                    f"raw={art.raw_char_count}ch, "
                    f"dense_facts={art.dense_facts_char_count}ch, "
                    f"summary={art.summary_char_count}ch"
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    f"Artifact generation failed for promoted inbox item "
                    f"{item_id}: {exc}"
                )

        # Mark item promoted
        item.status = "promoted"
        item.promoted_source_id = str(source.id)
        await item.save()

        return {
            "source_id": str(source.id),
            "item_id": str(item.id),
            "message": "Inbox item promoted to source successfully",
        }

    @classmethod
    async def mark_source_synced(cls, source_id: str) -> None:
        """Update a Source's last_synced_at after a successful re-sync."""
        source = await Source.get(source_id)
        source.last_synced_at = datetime.now(timezone.utc)
        await source.save()
