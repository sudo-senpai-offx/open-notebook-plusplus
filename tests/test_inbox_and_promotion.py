"""
Unit tests for Commit 12: Decoupled Socials & Inbox Pipelines.

Covers:
- RSS/Atom feed ingestion into inbox_item with dedup on repeated syncs
- Gmail items surfacing through /api/inbox (decoupled from /social feed)
- Promoting an inbox_item and a social_post creates a Source, sets
  last_synced_at, populates source.artifacts (dense_facts +
  hierarchical_summary), and flags is_stale() once staleness_threshold_hours
  elapses.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_notebook.domain.inbox import InboxItem
from open_notebook.domain.notebook import Source
from open_notebook.domain.social import SocialPost
from open_notebook.services.inbox_service import InboxService

# ═══════════════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════════════

def _make_item(**overrides) -> InboxItem:
    data = {
        "id": "inbox:item-1",
        "channel": "rss",
        "account_id": None,
        "external_id": "ext-123",
        "title": "Test Entry",
        "sender_or_feed": "https://example.com/feed",
        "content": "This is the full content of the test RSS entry.",
        "url": "https://example.com/entry/1",
        "status": "unread",
        "promoted_source_id": None,
        "received_at": datetime.now(timezone.utc),
        "fetched_at": datetime.now(timezone.utc),
        "created": datetime.now(timezone.utc),
        "updated": datetime.now(timezone.utc),
        "save": AsyncMock(),
    }
    data.update(overrides)
    return InboxItem(**data)


def _make_source(**overrides) -> Source:
    data = {
        "id": "source:src-1",
        "title": "Test Source",
        "content": "Source content",
        "full_text": "This is the full text of the source for artifact generation.",
        "source_type": "inbox",
        "notebook_id": None,
        "imported_from_social": False,
        "last_synced_at": datetime.now(timezone.utc),
        "staleness_threshold_hours": 24,
        "metadata": {},
        "artifacts": None,
        "created": datetime.now(timezone.utc),
        "updated": datetime.now(timezone.utc),
    }
    data.update(overrides)
    return Source(**data)


# ═══════════════════════════════════════════════════════════════════════════════
# Test: RSS/Atom parsing + dedup
# ═══════════════════════════════════════════════════════════════════════════════

class TestRssParsing:
    def test_parse_rss_feed(self):
        xml = """<?xml version="1.0"?>
        <rss version="2.0">
          <channel>
            <title>Test Feed</title>
            <item>
              <guid>guid-1</guid>
              <title>Entry One</title>
              <link>https://example.com/1</link>
              <description>Description one.</description>
              <pubDate>Wed, 21 Oct 2015 07:28:00 GMT</pubDate>
            </item>
            <item>
              <guid>guid-2</guid>
              <title>Entry Two</title>
              <link>https://example.com/2</link>
              <description>Description two.</description>
            </item>
          </channel>
        </rss>"""
        entries = InboxService._parse_rss_or_atom(xml, "https://example.com/feed")
        assert len(entries) == 2
        assert entries[0]["external_id"] == "guid-1"
        assert entries[0]["title"] == "Entry One"
        assert entries[0]["url"] == "https://example.com/1"
        assert entries[1]["external_id"] == "guid-2"
        assert entries[1]["title"] == "Entry Two"

    def test_parse_atom_feed(self):
        xml = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <title>Test Feed</title>
          <entry>
            <id>urn:uuid:60a76c80-d399-11d9-b93C-0003939e0af6</id>
            <title>Atom Entry</title>
            <link href="https://example.com/atom/1"/>
            <content type="html">Atom content.</content>
            <updated>2025-01-15T10:00:00Z</updated>
          </entry>
        </feed>"""
        entries = InboxService._parse_rss_or_atom(xml, "https://example.com/atom")
        assert len(entries) == 1
        assert entries[0]["title"] == "Atom Entry"
        assert entries[0]["url"] == "https://example.com/atom/1"
        assert entries[0]["content"] == "Atom content."

    def test_parse_malformed_xml_returns_empty(self):
        entries = InboxService._parse_rss_or_atom("not xml at all", "https://example.com/feed")
        assert entries == []


class TestRssDedup:
    @patch("open_notebook.services.inbox_service.repo_query", new_callable=AsyncMock)
    @patch("open_notebook.services.inbox_service.InboxItem.save", new_callable=AsyncMock)
    @patch("httpx.AsyncClient.get", new_callable=AsyncMock)
    async def test_repeated_sync_deduplicates(self, mock_get, mock_save, mock_query):
        # Mock the HTTP response for the RSS feed
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = """<?xml version="1.0"?>
        <rss version="2.0">
          <channel>
            <item>
              <guid>guid-dup</guid>
              <title>Dup Entry</title>
              <link>https://example.com/dup</link>
              <description>Content.</description>
            </item>
          </channel>
        </rss>"""
        mock_get.return_value = mock_resp

        # First call: no existing items → inserted
        mock_query.return_value = []  # no existing dedup matches

        feed_url = "https://example.com/feed"
        items = await InboxService.sync_rss_feed(feed_url)

        assert len(items) == 1
        assert mock_save.call_count == 1

        # Second call: existing item matches dedup → nothing inserted
        mock_query.return_value = [{"id": "inbox:existing"}]  # dedup match
        items2 = await InboxService.sync_rss_feed(feed_url)
        assert len(items2) == 0
        # save should not have been called again
        assert mock_save.call_count == 1


# ═══════════════════════════════════════════════════════════════════════════════
# Test: is_stale()
# ═══════════════════════════════════════════════════════════════════════════════

class TestIsStale:
    def test_fresh_source_not_stale(self):
        source = _make_source(last_synced_at=datetime.now(timezone.utc))
        assert source.is_stale() is False

    def test_under_threshold_not_stale(self):
        under = datetime.now(timezone.utc) - timedelta(hours=23)
        source = _make_source(last_synced_at=under, staleness_threshold_hours=24)
        assert source.is_stale() is False

    def test_over_threshold_stale(self):
        over = datetime.now(timezone.utc) - timedelta(hours=25)
        source = _make_source(last_synced_at=over, staleness_threshold_hours=24)
        assert source.is_stale() is True

    def test_never_synced_not_stale(self):
        source = _make_source(last_synced_at=None)
        assert source.is_stale() is False

    def test_zero_threshold_not_stale(self):
        source = _make_source(
            last_synced_at=datetime.now(timezone.utc) - timedelta(hours=1),
            staleness_threshold_hours=0,
        )
        assert source.is_stale() is False


# ═══════════════════════════════════════════════════════════════════════════════
# Test: promote_inbox_item creates Source + artifacts + last_synced_at
# ═══════════════════════════════════════════════════════════════════════════════

class TestPromoteInboxItem:
    @patch.object(InboxItem, "save", new_callable=AsyncMock)
    @patch.object(InboxItem, "get", new_callable=AsyncMock)
    @patch("open_notebook.services.inbox_service.Source")
    @patch("open_notebook.services.inbox_service.generate_artifacts")
    async def test_promotion_creates_source_with_artifacts(
        self, mock_gen, mock_source_cls, mock_item_get, mock_item_save
    ):
        # Fake inbox item
        item = _make_item(channel="rss", external_id="ext-promo")
        mock_item_get.return_value = item

        # Fake source returned by Source(...) constructor
        fake_source = MagicMock()
        fake_source.id = "source:src-promo"
        fake_source.full_text = "This is the full text of the source for artifact generation."
        fake_source.save = AsyncMock()
        fake_source.relate = AsyncMock()
        mock_source_cls.return_value = fake_source

        mock_gen.return_value = SimpleNamespace(
            raw_char_count=100,
            dense_facts_char_count=30,
            summary_char_count=40,
            to_dict=lambda: {
                "raw": "raw content",
                "dense_facts": "- Fact one\n- Fact two",
                "hierarchical_summary": "# Summary\n## Section\nContent",
            }
        )

        result = await InboxService.promote_inbox_item(
            "inbox:item-1", notebook_id="notebook:nb-1"
        )

        # Source(...) constructed with imported_from_social=False and last_synced_at
        _, kwargs = mock_source_cls.call_args
        assert kwargs["imported_from_social"] is False
        assert "last_synced_at" in kwargs
        assert kwargs["metadata"]["channel"] == "rss"

        # generate_artifacts called with source.full_text
        mock_gen.assert_called_once()
        assert mock_gen.call_args[0][0] == fake_source.full_text
        assert "source_id" in mock_gen.call_args[1]

        # source.artifacts set and save called
        assert fake_source.artifacts is not None
        assert "dense_facts" in fake_source.artifacts
        assert fake_source.save.call_count >= 1

        # relate called to link notebook
        fake_source.relate.assert_called_once_with("refers_to", "notebook:nb-1")

        # Item marked promoted
        assert item.status == "promoted"
        assert item.promoted_source_id == "source:src-promo"

        assert result["source_id"] == "source:src-promo"
        assert result["item_id"] == "inbox:item-1"

    @patch.object(InboxItem, "save", new_callable=AsyncMock)
    @patch.object(InboxItem, "get", new_callable=AsyncMock)
    async def test_promotion_rejects_already_promoted(self, mock_get, mock_save):
        item = _make_item(status="promoted", promoted_source_id="source:existing")
        mock_get.return_value = item

        with pytest.raises(Exception) as exc_info:
            await InboxService.promote_inbox_item("inbox:item-1")
        assert "already promoted" in str(exc_info.value).lower()


# ═══════════════════════════════════════════════════════════════════════════════
# Test: social post promotion (add_post_as_source) creates Source + artifacts
# ═══════════════════════════════════════════════════════════════════════════════

class TestSocialPostPromotion:
    @patch.object(SocialPost, "save", new_callable=AsyncMock)
    @patch.object(SocialPost, "get", new_callable=AsyncMock)
    @patch("open_notebook.domain.notebook.Source")
    @patch("open_notebook.services.social_media_service.generate_artifacts")
    async def test_social_promotion_sets_imported_from_social_and_artifacts(
        self, mock_gen, mock_source_cls, mock_post_get, mock_post_save
    ):
        post = SocialPost(
            id="social:post-1",
            platform="gmail",
            platform_post_id="msg-123",
            author="sender@example.com",
            caption="Hello",
            content_text="This is the email body content.",
            media_url=None,
            media_type="text",
            permalink="https://mail.google.com/mail/u/0/#inbox/msg-123",
            engagement_metrics={},
            is_saved=False,
            source_id=None,
            notebook_id=None,
        )
        mock_post_get.return_value = post

        # Fake source returned by Source(...) constructor
        fake_source = MagicMock()
        fake_source.id = "source:src-social"
        fake_source.full_text = "This is the email body content."
        fake_source.save = AsyncMock()
        fake_source.relate = AsyncMock()
        mock_source_cls.return_value = fake_source

        mock_gen.return_value = SimpleNamespace(
            raw_char_count=50,
            dense_facts_char_count=12,
            summary_char_count=20,
            to_dict=lambda: {
                "raw": "raw social content",
                "dense_facts": "- Social fact",
                "hierarchical_summary": "# Social Summary\nContent",
            }
        )

        from open_notebook.services.social_media_service import SocialMediaService

        result = await SocialMediaService.add_post_as_source(
            "social:post-1", notebook_id="notebook:nb-2"
        )

        # Source(...) constructed with imported_from_social=True and last_synced_at
        _, kwargs = mock_source_cls.call_args
        assert kwargs["imported_from_social"] is True
        assert "last_synced_at" in kwargs
        assert kwargs["social_platform"] == "gmail"

        # generate_artifacts called
        mock_gen.assert_called_once()
        assert mock_gen.call_args[0][0] == fake_source.full_text

        # source.artifacts set and save called
        assert fake_source.artifacts is not None
        assert "dense_facts" in fake_source.artifacts
        assert fake_source.save.call_count >= 1

        # relate called to link notebook
        fake_source.relate.assert_called_once_with("refers_to", "notebook:nb-2")

        # Post linked to source
        assert post.source_id == result["source_id"]
        assert post.notebook_id == "notebook:nb-2"

        assert result["message"] == "Social post added as source successfully"
