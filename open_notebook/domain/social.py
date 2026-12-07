"""
Social media domain models.

Read-only integration: ON++ fetches content from connected social platforms
(Gmail, Pinterest, Instagram, TikTok) and routes it into ON++'s content
processing pipeline (sources, notebooks, transformations, flashcards, etc.).

Session architecture (per user requirements):
- Socials: one-to-many basis — one ON++ session per provider per account
- When provider context is full: delete session (DB + provider), recreate
  brand-new session, bind to the selected provider
- Fetched content can be added as a source to any notebook
- All ON++ functions apply to social media content
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, ClassVar, Dict, List, Optional

from pydantic import Field, SecretStr

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.base import ObjectModel
from open_notebook.exceptions import InvalidInputError


class SocialPlatform:
    """Social platform constants."""

    GMAIL = "gmail"
    PINTEREST = "pinterest"
    INSTAGRAM = "instagram"
    TIKTOK = "tiktok"

    ALL = [GMAIL, PINTEREST, INSTAGRAM, TIKTOK]

    # Read-only scopes per platform (no posting, no management)
    READ_ONLY_SCOPES: dict[str, list[str]] = {
        GMAIL: [
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.metadata",
        ],
        PINTEREST: [
            "user_accounts:read",
            "user_boards:read",
            "user_web_stories:read",
            "user_web_story_pins:read",
        ],
        INSTAGRAM: [
            "instagram_basic",
            "instagram_content_publish",
            "instagram_manage_insights",
            "instagram_manage_comments",
        ],
        TIKTOK: [
            "user.info.basic",
            "video.list",
            "video.data",
        ],
    }

    # OAuth2 authorization URLs
    AUTH_URLS: dict[str, str] = {
        GMAIL: "https://accounts.google.com/o/oauth2/v2/auth",
        PINTEREST: "https://www.pinterest.com/oauth/",
        INSTAGRAM: "https://api.instagram.com/oauth/authorize",
        TIKTOK: "https://www.tiktok.com/v2/auth/authorize/",
    }

    # OAuth2 token URLs
    TOKEN_URLS: dict[str, str] = {
        GMAIL: "https://oauth2.googleapis.com/token",
        PINTEREST: "https://api.pinterest.com/v5/oauth/access_token",
        INSTAGRAM: "https://api.instagram.com/oauth/access_token",
        TIKTOK: "https://open.tiktokapis.com/v2/oauth/token/",
    }

    # API base URLs
    API_BASE_URLS: dict[str, str] = {
        GMAIL: "https://gmail.googleapis.com/gmail/v1",
        PINTEREST: "https://api.pinterest.com/v5",
        INSTAGRAM: "https://graph.instagram.com/v19.0",
        TIKTOK: "https://open.tiktokapis.com/v2",
    }

    # Display names
    DISPLAY_NAMES: dict[str, str] = {
        GMAIL: "Gmail",
        PINTEREST: "Pinterest",
        INSTAGRAM: "Instagram",
        TIKTOK: "TikTok",
    }

    # Content types supported per platform
    CONTENT_TYPES: dict[str, list[str]] = {
        GMAIL: ["text", "image", "attachment"],
        PINTEREST: ["image", "video", "text"],
        INSTAGRAM: ["image", "video", "text", "story"],
        TIKTOK: ["video", "text"],
    }


class SocialAccount(ObjectModel):
    """
    A connected social media account with OAuth2 credentials.

    One account per platform per user. Stores encrypted OAuth2 tokens
    and platform-specific metadata. Read-only: ON++ never posts or
    modifies content on the platform.
    """

    table_name: ClassVar[str] = "social_account"
    nullable_fields: ClassVar[set[str]] = {
        "refresh_token",
        "access_token",
        "expires_at",
        "platform_user_id",
        "platform_username",
        "profile_image_url",
        "scope",
        "last_sync_at",
        "sync_error",
    }

    platform: str = Field(
        ..., description="Social platform: gmail, pinterest, instagram, tiktok"
    )
    # Encrypted OAuth2 tokens
    access_token: Optional[SecretStr] = Field(
        None, description="Encrypted OAuth2 access token"
    )
    refresh_token: Optional[SecretStr] = Field(
        None, description="Encrypted OAuth2 refresh token"
    )
    expires_at: Optional[datetime] = Field(
        None, description="Access token expiration time"
    )
    # Platform user info (read-only)
    platform_user_id: Optional[str] = Field(
        None, description="Platform-assigned user ID"
    )
    platform_username: Optional[str] = Field(
        None, description="Platform username/handle"
    )
    profile_image_url: Optional[str] = Field(
        None, description="Profile image URL"
    )
    scope: Optional[str] = Field(None, description="Granted OAuth2 scopes")
    # Sync tracking
    last_sync_at: Optional[datetime] = Field(
        None, description="Last successful sync timestamp"
    )
    sync_error: Optional[str] = Field(
        None, description="Last sync error message, if any"
    )
    # Whether this account is active (user can deactivate without deleting)
    is_active: bool = Field(
        True, description="Whether the account connection is active"
    )

    def _prepare_save_data(self) -> Dict[str, Any]:
        data = super()._prepare_save_data()
        # Encrypt tokens before saving
        if data.get("access_token") and isinstance(data["access_token"], SecretStr):
            from open_notebook.utils.encryption import encrypt_value

            data["access_token"] = encrypt_value(
                data["access_token"].get_secret_value()
            )
        if data.get("refresh_token") and isinstance(data["refresh_token"], SecretStr):
            from open_notebook.utils.encryption import encrypt_value

            data["refresh_token"] = encrypt_value(
                data["refresh_token"].get_secret_value()
            )
        return data

    @classmethod
    async def get_by_platform(cls, platform: str) -> List["SocialAccount"]:
        """Get all accounts for a platform."""
        results = await repo_query(
            "SELECT * FROM social_account WHERE platform = $platform ORDER BY created ASC",
            {"platform": platform},
        )
        return [cls(**row) for row in results] if results else []

    @classmethod
    async def get_active_by_platform(cls, platform: str) -> List["SocialAccount"]:
        """Get all active accounts for a platform."""
        results = await repo_query(
            "SELECT * FROM social_account WHERE platform = $platform AND is_active = true ORDER BY created ASC",
            {"platform": platform},
        )
        return [cls(**row) for row in results] if results else []

    def is_token_expired(self) -> bool:
        """Check if the access token is expired (or within 5 min of expiry)."""
        if not self.expires_at:
            return True
        from datetime import timedelta

        buffer = timedelta(minutes=5)
        return self.expires_at <= datetime.now(timezone.utc) + buffer


class SocialPost(ObjectModel):
    """
    A single piece of social media content fetched from a connected account.

    Can be a post, story, reel, video, pin, or email. Content is stored
    read-only and can be added as a source to notebooks.
    """

    table_name: ClassVar[str] = "social_post"
    nullable_fields: ClassVar[set[str]] = {
        "platform_post_id",
        "platform_account_id",
        "author",
        "caption",
        "content_text",
        "media_url",
        "media_type",
        "media_width",
        "media_height",
        "thumbnail_url",
        "permalink",
        "published_at",
        "fetched_at",
        "engagement_metrics",
        "is_saved",
        "source_id",
        "notebook_id",
    }

    platform: str = Field(
        ..., description="Social platform: gmail, pinterest, instagram, tiktok"
    )
    platform_post_id: Optional[str] = Field(
        None, description="Platform-assigned post ID"
    )
    platform_account_id: Optional[str] = Field(
        None, description="Connected account ID (social_account.id)"
    )
    author: Optional[str] = Field(None, description="Post author/sender")
    caption: Optional[str] = Field(None, description="Post caption/description")
    content_text: Optional[str] = Field(
        None, description="Full text content (email body, post text, etc.)"
    )
    media_url: Optional[str] = Field(None, description="Primary media URL")
    media_type: Optional[str] = Field(
        None, description="Media type: image, video, text, story"
    )
    media_width: Optional[int] = Field(None, description="Media width in pixels")
    media_height: Optional[int] = Field(None, description="Media height in pixels")
    thumbnail_url: Optional[str] = Field(None, description="Thumbnail URL")
    permalink: Optional[str] = Field(None, description="Platform permalink URL")
    published_at: Optional[datetime] = Field(
        None, description="When the content was originally published"
    )
    fetched_at: Optional[datetime] = Field(
        None, description="When ON++ fetched this content"
    )
    engagement_metrics: Dict[str, Any] = Field(
        default_factory=dict, description="Likes, comments, shares, etc."
    )
    is_saved: bool = Field(
        False, description="Whether the user saved this on the platform"
    )
    # Link to ON++ source if added as source
    source_id: Optional[str] = Field(
        None, description="ON++ source record ID if added as source"
    )
    notebook_id: Optional[str] = Field(
        None, description="Notebook ID if added as source"
    )

    @classmethod
    async def get_by_account(
        cls, account_id: str, limit: int = 50, offset: int = 0
    ) -> List["SocialPost"]:
        """Get posts for a connected account."""
        results = await repo_query(
            "SELECT * FROM social_post WHERE platform_account_id = $aid "
            "ORDER BY fetched_at DESC LIMIT $limit START $offset",
            {
                "aid": ensure_record_id(account_id),
                "limit": limit,
                "offset": offset,
            },
        )
        return [cls(**row) for row in results] if results else []

    @classmethod
    async def get_unsaved(cls, limit: int = 50) -> List["SocialPost"]:
        """Get posts not yet added as ON++ sources."""
        results = await repo_query(
            "SELECT * FROM social_post WHERE source_id IS NONE "
            "ORDER BY fetched_at DESC LIMIT $limit",
            {"limit": limit},
        )
        return [cls(**row) for row in results] if results else []

    @classmethod
    async def get_by_source(cls, source_id: str) -> Optional["SocialPost"]:
        """Get the social post linked to an ON++ source."""
        results = await repo_query(
            "SELECT * FROM social_post WHERE source_id = $sid",
            {"sid": ensure_record_id(source_id)},
        )
        return cls(**results[0]) if results else None


class SocialLink(ObjectModel):
    """
    Link classification result: whether a URL is social media content.

    Used when users add links via the notebook's "Add from sources" links
    section. Classifies links as social/non-social and extracts platform
    and content type info.
    """

    table_name: ClassVar[str] = "social_link"
    nullable_fields: ClassVar[set[str]] = {
        "platform",
        "platform_post_id",
        "author",
        "caption",
        "media_url",
        "media_type",
        "classification_confidence",
        "classified_at",
    }

    url: str = Field(..., description="The URL to classify")
    is_social: bool = Field(
        False, description="Whether the URL points to social media content"
    )
    platform: Optional[str] = Field(
        None, description="Detected platform: gmail, pinterest, instagram, tiktok"
    )
    platform_post_id: Optional[str] = Field(
        None, description="Detected platform post ID"
    )
    author: Optional[str] = Field(None, description="Detected author")
    caption: Optional[str] = Field(None, description="Detected caption/description")
    media_url: Optional[str] = Field(None, description="Detected media URL")
    media_type: Optional[str] = Field(
        None, description="Detected media type: image, video, text, story"
    )
    classification_confidence: float = Field(
        0.0, description="Classification confidence (0.0-1.0)"
    )
    classified_at: Optional[datetime] = Field(
        None, description="When the link was classified"
    )

    @classmethod
    async def get_by_url(cls, url: str) -> Optional["SocialLink"]:
        """Get cached classification for a URL."""
        results = await repo_query(
            "SELECT * FROM social_link WHERE url = $url",
            {"url": url},
        )
        return cls(**results[0]) if results else None
