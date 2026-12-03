"""
Social media service for ON++.

Read-only integration with social platforms:
- OAuth2 connection/disconnection per platform
- Content fetching (feed, saved items, etc.)
- Link classification (social vs non-social)
- Adding fetched content as ON++ sources

Platforms: Gmail, Pinterest, Instagram, TikTok (in priority order).
All integrations are read-only — ON++ never posts or modifies platform content.
"""

from __future__ import annotations

import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode, urlparse

import httpx
from loguru import logger
from pydantic import SecretStr

from open_notebook.database.repository import repo_query
from open_notebook.domain.social import (
    SocialAccount,
    SocialLink,
    SocialPlatform,
    SocialPost,
)
from open_notebook.exceptions import (
    AuthenticationError,
    ExternalServiceError,
    InvalidInputError,
)
from open_notebook.preprocess.artifacts import generate_artifacts
from open_notebook.utils.encryption import decrypt_value


class ConfigurationError(Exception):
    """Raised when required configuration is missing."""
    pass


class SocialMediaService:
    """
    Service for managing social media connections and content fetching.

    Design principles:
    - Read-only: never posts, likes, or modifies platform content
    - OAuth2 with token refresh: access tokens refreshed via refresh_token
    - Per-platform rate limiting respected
    - Content normalized into SocialPost records for ON++ pipeline
    """

    # ── Environment helpers ─────────────────────────────────────────

    @classmethod
    def _get_env(cls, key: str) -> str:
        """Get environment variable or raise ConfigurationError."""
        value = os.getenv(key)
        if not value:
            raise ConfigurationError(
                f"Missing environment variable: {key}"
            )
        return value

    # ── OAuth2 helpers ──────────────────────────────────────────────

    @classmethod
    def generate_csrf_state(cls) -> str:
        """Generate a cryptographically secure CSRF state token for OAuth2.

        Per TikTok/Google best practices: anti-forgery state token prevents
        cross-site request forgery attacks during authorization flows.
        """
        return secrets.token_urlsafe(32)

    @classmethod
    def get_auth_url(
        cls,
        platform: str,
        redirect_uri: str,
        state: str,
    ) -> str:
        """Build the OAuth2 authorization URL for a platform."""
        if platform not in SocialPlatform.ALL:
            raise InvalidInputError(f"Unknown platform: {platform}")

        params: Dict[str, str] = {
            "redirect_uri": redirect_uri,
            "scope": " ".join(SocialPlatform.READ_ONLY_SCOPES[platform]),
            "state": state,
            "response_type": "code",
        }

        if platform == SocialPlatform.GMAIL:
            params.update(
                {
                    "client_id": cls._get_env("GOOGLE_CLIENT_ID"),
                    "access_type": "offline",
                    "prompt": "consent",
                }
            )
        elif platform == SocialPlatform.PINTEREST:
            params.update({"client_id": cls._get_env("PINTEREST_APP_ID")})
        elif platform == SocialPlatform.INSTAGRAM:
            params.update(
                {
                    "client_id": cls._get_env("INSTAGRAM_APP_ID"),
                }
            )
        elif platform == SocialPlatform.TIKTOK:
            params.update(
                {
                    "client_key": cls._get_env("TIKTOK_CLIENT_KEY"),
                }
            )

        return f"{SocialPlatform.AUTH_URLS[platform]}?{urlencode(params)}"

    @classmethod
    async def exchange_code_for_tokens(
        cls,
        platform: str,
        code: str,
        redirect_uri: str,
        code_verifier: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Exchange an OAuth2 authorization code for access/refresh tokens.

        Supports PKCE (RFC 7636): if `code_verifier` is provided, it is sent
        with the token exchange request. Required for loopback PKCE flows
        (RFC 8252) where no client secret is used.
        """
        if platform not in SocialPlatform.ALL:
            raise InvalidInputError(f"Unknown platform: {platform}")

        async with httpx.AsyncClient(timeout=30.0) as client:
            if platform == SocialPlatform.GMAIL:
                data = {
                    "client_id": cls._get_env("GOOGLE_CLIENT_ID"),
                    "client_secret": cls._get_env("GOOGLE_CLIENT_SECRET"),
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri,
                }
                if code_verifier:
                    data["code_verifier"] = code_verifier
            elif platform == SocialPlatform.PINTEREST:
                data = {
                    "client_id": cls._get_env("PINTEREST_APP_ID"),
                    "client_secret": cls._get_env("PINTEREST_APP_SECRET"),
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri,
                }
                if code_verifier:
                    data["code_verifier"] = code_verifier
            elif platform == SocialPlatform.INSTAGRAM:
                data = {
                    "client_id": cls._get_env("INSTAGRAM_APP_ID"),
                    "client_secret": cls._get_env("INSTAGRAM_APP_SECRET"),
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri,
                }
                if code_verifier:
                    data["code_verifier"] = code_verifier
            elif platform == SocialPlatform.TIKTOK:
                data = {
                    "client_key": cls._get_env("TIKTOK_CLIENT_KEY"),
                    "client_secret": cls._get_env("TIKTOK_CLIENT_SECRET"),
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri,
                }
                if code_verifier:
                    data["code_verifier"] = code_verifier
            else:
                raise InvalidInputError(f"Unknown platform: {platform}")

            headers = {"Content-Type": "application/x-www-form-urlencoded"}
            token_url = SocialPlatform.TOKEN_URLS[platform]
            response = await client.post(token_url, data=data, headers=headers)

            if response.status_code >= 400:
                logger.error(
                    f"OAuth2 token exchange failed for {platform}: "
                    f"{response.status_code} {response.text[:200]}"
                )
                raise ExternalServiceError(
                    f"Failed to exchange OAuth2 code for {platform}"
                )

            token_data = response.json()

            # Get platform user info
            user_info = await cls._fetch_platform_user_info(
                platform, token_data.get("access_token", "")
            )

            return {
                "platform": platform,
                "access_token": token_data.get("access_token", ""),
                "refresh_token": token_data.get("refresh_token", ""),
                "expires_in": token_data.get("expires_in", 0),
                "scope": token_data.get("scope", ""),
                "platform_user_id": user_info.get("user_id", ""),
                "platform_username": user_info.get("username", ""),
                "profile_image_url": user_info.get("profile_image_url", ""),
            }

    @classmethod
    async def _fetch_platform_user_info(
        cls, platform: str, access_token: str
    ) -> Dict[str, Any]:
        """Fetch the authenticated user's profile from the platform."""
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                if platform == SocialPlatform.GMAIL:
                    resp = await client.get(
                        "https://www.googleapis.com/oauth2/v2/userinfo",
                        headers={"Authorization": f"Bearer {access_token}"},
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        return {
                            "user_id": data.get("id", ""),
                            "username": data.get("email", ""),
                            "profile_image_url": data.get("picture", ""),
                        }
                elif platform == SocialPlatform.PINTEREST:
                    resp = await client.get(
                        "https://api.pinterest.com/v5/user/account",
                        headers={"Authorization": f"Bearer {access_token}"},
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        return {
                            "user_id": data.get("id", ""),
                            "username": data.get("username", ""),
                            "profile_image_url": data.get("profile_image_url", ""),
                        }
                elif platform == SocialPlatform.INSTAGRAM:
                    resp = await client.get(
                        "https://graph.instagram.com/me",
                        params={
                            "fields": "id,username,profile_picture_url",
                            "access_token": access_token,
                        },
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        return {
                            "user_id": data.get("id", ""),
                            "username": data.get("username", ""),
                            "profile_image_url": data.get("profile_picture_url", ""),
                        }
                elif platform == SocialPlatform.TIKTOK:
                    resp = await client.get(
                        "https://open.tiktokapis.com/v2/user/info/",
                        headers={"Authorization": f"Bearer {access_token}"},
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        user = data.get("data", {}).get("user", {})
                        return {
                            "user_id": user.get("open_id", ""),
                            "username": user.get("display_name", ""),
                            "profile_image_url": user.get("avatar_url", ""),
                        }
        except Exception as e:
            logger.warning(f"Failed to fetch user info for {platform}: {e}")

        return {}

    @classmethod
    async def refresh_access_token(
        cls, account: SocialAccount
    ) -> Optional[Dict[str, Any]]:
        """Refresh an expired access token using the refresh token."""
        if not account.refresh_token:
            return None

        platform = account.platform
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                if platform == SocialPlatform.GMAIL:
                    data = {
                        "client_id": cls._get_env("GOOGLE_CLIENT_ID"),
                        "client_secret": cls._get_env("GOOGLE_CLIENT_SECRET"),
                        "refresh_token": decrypt_value(
                            account.refresh_token.get_secret_value()
                        ),
                        "grant_type": "refresh_token",
                    }
                elif platform == SocialPlatform.PINTEREST:
                    data = {
                        "client_id": cls._get_env("PINTEREST_APP_ID"),
                        "client_secret": cls._get_env("PINTEREST_APP_SECRET"),
                        "refresh_token": decrypt_value(
                            account.refresh_token.get_secret_value()
                        ),
                        "grant_type": "refresh_token",
                    }
                elif platform == SocialPlatform.INSTAGRAM:
                    data = {
                        "client_id": cls._get_env("INSTAGRAM_APP_ID"),
                        "client_secret": cls._get_env("INSTAGRAM_APP_SECRET"),
                        "refresh_token": decrypt_value(
                            account.refresh_token.get_secret_value()
                        ),
                        "grant_type": "refresh_token",
                    }
                elif platform == SocialPlatform.TIKTOK:
                    data = {
                        "client_key": cls._get_env("TIKTOK_CLIENT_KEY"),
                        "client_secret": cls._get_env("TIKTOK_CLIENT_SECRET"),
                        "refresh_token": decrypt_value(
                            account.refresh_token.get_secret_value()
                        ),
                        "grant_type": "refresh_token",
                    }
                else:
                    return None

                headers = {"Content-Type": "application/x-www-form-urlencoded"}
                resp = await client.post(
                    SocialPlatform.TOKEN_URLS[platform],
                    data=data,
                    headers=headers,
                )

                if resp.status_code >= 400:
                    logger.warning(
                        f"Token refresh failed for {platform}: {resp.status_code}"
                    )
                    return None

                token_data = resp.json()
                expires_in = token_data.get("expires_in", 3600)
                expires_at = datetime.now(timezone.utc).replace(
                    microsecond=0
                ) + timedelta(seconds=expires_in)

                # Update account in DB
                account.access_token = SecretStr(
                    token_data.get("access_token", "")
                )
                if token_data.get("refresh_token"):
                    account.refresh_token = SecretStr(token_data["refresh_token"])
                account.expires_at = expires_at
                await account.save()

                return {
                    "access_token": token_data.get("access_token", ""),
                    "expires_at": expires_at.isoformat(),
                }
        except Exception as e:
            logger.error(f"Token refresh error for {platform}: {e}")
            return None

    # ── Account management ──────────────────────────────────────────

    @classmethod
    async def connect_account(
        cls,
        platform: str,
        access_token: str,
        refresh_token: Optional[str],
        expires_in: int,
        scope: str,
        platform_user_id: str,
        platform_username: str,
        profile_image_url: Optional[str],
    ) -> SocialAccount:
        """Create or update a connected social account."""
        # Check if account already exists for this platform+user
        existing = await repo_query(
            "SELECT * FROM social_account WHERE platform = $platform "
            "AND platform_user_id = $uid",
            {"platform": platform, "uid": platform_user_id},
        )

        expires_at = datetime.now(timezone.utc).replace(
            microsecond=0
        ) + timedelta(seconds=expires_in)

        if existing:
            account = SocialAccount(**existing[0])
            account.access_token = SecretStr(access_token)
            if refresh_token:
                account.refresh_token = SecretStr(refresh_token)
            account.expires_at = expires_at
            account.scope = scope
            account.platform_username = platform_username
            account.profile_image_url = profile_image_url
            account.is_active = True
            account.sync_error = None
            await account.save()
            return account
        else:
            account = SocialAccount(
                platform=platform,
                access_token=SecretStr(access_token),
                refresh_token=SecretStr(refresh_token) if refresh_token else None,
                expires_at=expires_at,
                platform_user_id=platform_user_id,
                platform_username=platform_username,
                profile_image_url=profile_image_url,
                scope=scope,
                is_active=True,
            )
            await account.save()
            return account

    @classmethod
    async def disconnect_account(cls, account_id: str) -> bool:
        """Disconnect a social account (soft delete: set is_active=false)."""
        account = await SocialAccount.get(account_id)
        account.is_active = False
        await account.save()
        return True

    @classmethod
    async def list_accounts(cls, platform: Optional[str] = None) -> List[SocialAccount]:
        """List connected accounts, optionally filtered by platform."""
        if platform:
            return await SocialAccount.get_active_by_platform(platform)
        accounts: List[SocialAccount] = []
        for p in SocialPlatform.ALL:
            accounts.extend(await SocialAccount.get_active_by_platform(p))
        return accounts

    # ── Content fetching ────────────────────────────────────────────

    @classmethod
    async def fetch_account_content(
        cls, account_id: str, limit: int = 50
    ) -> List[SocialPost]:
        """Fetch recent content from a connected social account."""

        account = await SocialAccount.get(account_id)
        if not account.is_active:
            raise InvalidInputError(f"Account {account_id} is not active")

        # Refresh token if needed
        if account.is_token_expired():
            refreshed = await cls.refresh_access_token(account)
            if not refreshed:
                account.sync_error = "Token refresh failed"
                await account.save()
                raise AuthenticationError(
                    f"Token refresh failed for {account.platform}"
                )

        platform = account.platform
        access_token = decrypt_value(account.access_token.get_secret_value())

        try:
            if platform == SocialPlatform.GMAIL:
                posts = await cls._fetch_gmail_content(access_token, limit)
            elif platform == SocialPlatform.PINTEREST:
                posts = await cls._fetch_pinterest_content(access_token, limit)
            elif platform == SocialPlatform.INSTAGRAM:
                posts = await cls._fetch_instagram_content(access_token, limit)
            elif platform == SocialPlatform.TIKTOK:
                posts = await cls._fetch_tiktok_content(access_token, limit)
            else:
                raise InvalidInputError(f"Unknown platform: {platform}")

            # Save fetched posts to DB
            saved_posts: List[SocialPost] = []
            for post_data in posts:
                post_data["platform_account_id"] = str(account.id)
                post_data["fetched_at"] = datetime.now(timezone.utc)
                post = SocialPost(**post_data)
                await post.save()
                saved_posts.append(post)

            # Update account sync tracking
            account.last_sync_at = datetime.now(timezone.utc)
            account.sync_error = None
            await account.save()

            return saved_posts
        except Exception as e:
            logger.error(f"Content fetch failed for {platform} account {account_id}: {e}")
            account.sync_error = str(e)
            await account.save()
            raise ExternalServiceError(f"Content fetch failed: {e}")

    # ── Platform-specific fetchers ──────────────────────────────────

    @classmethod
    async def _fetch_gmail_content(
        cls, access_token: str, limit: int
    ) -> List[Dict[str, Any]]:
        """Fetch recent Gmail messages."""
        posts: List[Dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=30.0) as client:
            # List recent messages
            resp = await client.get(
                f"{SocialPlatform.API_BASE_URLS[SocialPlatform.GMAIL]}/users/me/messages",
                headers={"Authorization": f"Bearer {access_token}"},
                params={"maxResults": limit, "labelIds": "INBOX"},
            )
            if resp.status_code != 200:
                return posts

            messages = resp.json().get("messages", [])
            for msg in messages[:limit]:
                # Get full message
                msg_resp = await client.get(
                    f"{SocialPlatform.API_BASE_URLS[SocialPlatform.GMAIL]}/users/me/messages/{msg['id']}",
                    headers={"Authorization": f"Bearer {access_token}"},
                    params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]},
                )
                if msg_resp.status_code != 200:
                    continue

                msg_data = msg_resp.json()
                headers = {
                    h["name"]: h["value"]
                    for h in msg_data.get("payload", {}).get("headers", [])
                }

                # Extract body snippet
                body = msg_data.get("snippet", "")

                posts.append(
                    {
                        "platform": SocialPlatform.GMAIL,
                        "platform_post_id": msg["id"],
                        "author": headers.get("From", ""),
                        "caption": headers.get("Subject", ""),
                        "content_text": body,
                        "media_type": "text",
                        "permalink": f"https://mail.google.com/mail/u/0/#inbox/{msg['id']}",
                        "published_at": cls._parse_gmail_date(headers.get("Date", "")),
                        "engagement_metrics": {},
                        "is_saved": False,
                    }
                )

        return posts

    @classmethod
    async def _fetch_pinterest_content(
        cls, access_token: str, limit: int
    ) -> List[Dict[str, Any]]:
        """Fetch recent Pinterest pins."""
        posts: List[Dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{SocialPlatform.API_BASE_URLS[SocialPlatform.PINTEREST]}/user_accounts/me/pins",
                headers={"Authorization": f"Bearer {access_token}"},
                params={"page_size": limit},
            )
            if resp.status_code != 200:
                return posts

            items = resp.json().get("items", [])
            for item in items:
                media = item.get("media", {})
                media_info = media.get("images", {}).get("orig", {}) or media.get("videos", {})

                posts.append(
                    {
                        "platform": SocialPlatform.PINTEREST,
                        "platform_post_id": item.get("id", ""),
                        "author": item.get("board_name", ""),
                        "caption": item.get("title", ""),
                        "content_text": item.get("description", ""),
                        "media_url": media_info.get("url", ""),
                        "media_type": "image" if "images" in media else "video",
                        "media_width": media_info.get("width"),
                        "media_height": media_info.get("height"),
                        "thumbnail_url": item.get("image", {}).get("original", {}).get("url", ""),
                        "permalink": item.get("link", ""),
                        "published_at": item.get("created_at", ""),
                        "engagement_metrics": {
                            "repins": item.get("aggregated_stats", {}).get("repin_count", 0),
                            "comments": item.get("aggregated_stats", {}).get("comment_count", 0),
                        },
                        "is_saved": True,
                    }
                )

        return posts

    @classmethod
    async def _fetch_instagram_content(
        cls, access_token: str, limit: int
    ) -> List[Dict[str, Any]]:
        """Fetch recent Instagram media."""
        posts: List[Dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{SocialPlatform.API_BASE_URLS[SocialPlatform.INSTAGRAM]}/me/media",
                params={
                    "fields": "id,caption,media_type,media_url,thumbnail_url,permalink,timestamp,like_count,comments_count",
                    "access_token": access_token,
                    "limit": limit,
                },
            )
            if resp.status_code != 200:
                return posts

            items = resp.json().get("data", [])
            for item in items:
                posts.append(
                    {
                        "platform": SocialPlatform.INSTAGRAM,
                        "platform_post_id": item.get("id", ""),
                        "author": "me",
                        "caption": item.get("caption", ""),
                        "content_text": item.get("caption", ""),
                        "media_url": item.get("media_url", ""),
                        "media_type": item.get("media_type", "image").lower(),
                        "thumbnail_url": item.get("thumbnail_url", ""),
                        "permalink": item.get("permalink", ""),
                        "published_at": item.get("timestamp", ""),
                        "engagement_metrics": {
                            "likes": item.get("like_count", 0),
                            "comments": item.get("comments_count", 0),
                        },
                        "is_saved": False,
                    }
                )

        return posts

    @classmethod
    async def _fetch_tiktok_content(
        cls, access_token: str, limit: int
    ) -> List[Dict[str, Any]]:
        """Fetch recent TikTok videos."""
        posts: List[Dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{SocialPlatform.API_BASE_URLS[SocialPlatform.TIKTOK]}/video/list/",
                headers={"Authorization": f"Bearer {access_token}"},
                json={"max_count": limit},
            )
            if resp.status_code != 200:
                return posts

            items = resp.json().get("data", {}).get("videos", [])
            for item in items:
                posts.append(
                    {
                        "platform": SocialPlatform.TIKTOK,
                        "platform_post_id": item.get("id", ""),
                        "author": item.get("username", ""),
                        "caption": item.get("description", ""),
                        "content_text": item.get("description", ""),
                        "media_url": item.get("video_url", ""),
                        "media_type": "video",
                        "thumbnail_url": item.get("cover_image_url", ""),
                        "permalink": f"https://www.tiktok.com/@{item.get('username', '')}/video/{item.get('id', '')}",
                        "published_at": item.get("create_time", ""),
                        "engagement_metrics": {
                            "likes": item.get("like_count", 0),
                            "comments": item.get("comment_count", 0),
                            "shares": item.get("share_count", 0),
                        },
                        "is_saved": False,
                    }
                )

        return posts

    @classmethod
    def _parse_gmail_date(cls, date_str: str) -> Optional[str]:
        """Parse Gmail date header to ISO format."""
        if not date_str:
            return None
        try:
            dt = parsedate_to_datetime(date_str)
            return dt.isoformat()
        except Exception:
            return None

    # ── Link classification ─────────────────────────────────────────

    @classmethod
    async def classify_link(cls, url: str) -> SocialLink:
        """Classify a URL as social media content or not."""
        # Check cache first
        cached = await SocialLink.get_by_url(url)
        if cached:
            return cached

        parsed = urlparse(url)
        domain = parsed.netloc.lower()
        path = parsed.path.lower()

        is_social = False
        platform: Optional[str] = None
        confidence = 0.0
        platform_post_id: Optional[str] = None

        # Gmail detection (mail.google.com)
        if "mail.google.com" in domain:
            is_social = True
            platform = SocialPlatform.GMAIL
            confidence = 0.9
        # Pinterest detection
        elif "pinterest.com" in domain or "pin.it" in domain:
            is_social = True
            platform = SocialPlatform.PINTEREST
            confidence = 0.9
            # Try to extract pin ID from URL
            pin_match = re.search(r"/pin/(\d+)", path)
            if pin_match:
                platform_post_id = pin_match.group(1)
        # Instagram detection
        elif "instagram.com" in domain:
            is_social = True
            platform = SocialPlatform.INSTAGRAM
            confidence = 0.9
            # Try to extract post/reel/story ID
            post_match = re.search(r"/(?:p|reel|stories)/([A-Za-z0-9_-]+)", path)
            if post_match:
                platform_post_id = post_match.group(1)
        # TikTok detection
        elif "tiktok.com" in domain or "vt.tiktok.com" in domain:
            is_social = True
            platform = SocialPlatform.TIKTOK
            confidence = 0.9
            # Try to extract video ID
            video_match = re.search(r"/video/(\d+)", path)
            if video_match:
                platform_post_id = video_match.group(1)

        link = SocialLink(
            url=url,
            is_social=is_social,
            platform=platform,
            platform_post_id=platform_post_id,
            classification_confidence=confidence,
            classified_at=datetime.now(timezone.utc),
        )
        await link.save()
        return link

    @classmethod
    async def batch_classify_links(cls, urls: List[str]) -> List[SocialLink]:
        """Classify multiple URLs at once."""
        results: List[SocialLink] = []
        for url in urls:
            try:
                result = await cls.classify_link(url)
                results.append(result)
            except Exception as e:
                logger.warning(f"Link classification failed for {url}: {e}")
                results.append(
                    SocialLink(
                        url=url,
                        is_social=False,
                        classification_confidence=0.0,
                    )
                )
        return results

    # ── Add social content as ON++ source ───────────────────────────

    @classmethod
    async def add_post_as_source(
        cls, post_id: str, notebook_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Add a social post as an ON++ source in a notebook.

        Creates a Source record with imported_from_social=True and
        last_synced_at set, then immediately runs generate_artifacts()
        so the promoted post has raw/dense_facts/hierarchical_summary
        ready for chat, flashcards, and courses with zero extra LLM calls.
        """

        post = await SocialPost.get(post_id)
        if post.source_id:
            raise InvalidInputError(
                f"Post {post_id} is already linked to source {post.source_id}"
            )

        # Create a source record linking to the social post
        from open_notebook.domain.notebook import Source

        # Build source content from social post
        source_content = f"""
Social Media Content
Platform: {SocialPlatform.DISPLAY_NAMES.get(post.platform, post.platform)}
Author: {post.author or 'Unknown'}
{post.caption or ''}

{post.content_text or ''}

Source: {post.permalink or 'N/A'}
Fetched: {post.fetched_at or 'N/A'}
""".strip()

        now = datetime.now(timezone.utc)
        source = Source(
            name=f"{SocialPlatform.DISPLAY_NAMES.get(post.platform, post.platform)}: {post.caption or post.platform_post_id or 'Untitled'}",
            description=f"Imported from {SocialPlatform.DISPLAY_NAMES.get(post.platform, post.platform)}",
            content=source_content,
            full_text=post.content_text or source_content,
            social_platform=post.platform,
            social_post_id=post.platform_post_id,
            social_permalink=post.permalink,
            social_media_url=post.media_url,
            social_media_type=post.media_type,
            social_engagement_metrics=post.engagement_metrics,
            imported_from_social=True,
            last_synced_at=now,
            metadata={
                "social_post_id": str(post.id),
                "media_url": post.media_url,
                "media_type": post.media_type,
                "engagement_metrics": post.engagement_metrics,
                "source_type": "social_media",
            },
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
                    f"Generated artifacts for promoted social post {post_id} "
                    f"-> source {source.id}: "
                    f"raw={art.raw_char_count}ch, "
                    f"dense_facts={art.dense_facts_char_count}ch, "
                    f"summary={art.summary_char_count}ch"
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    f"Artifact generation failed for promoted social post "
                    f"{post_id}: {exc}"
                )

        # Update the post record
        post.source_id = str(source.id)
        post.notebook_id = notebook_id
        await post.save()

        return {
            "source_id": str(source.id),
            "post_id": str(post.id),
            "message": "Social post added as source successfully",
        }


# Module-level singleton
social_media_service = SocialMediaService()
