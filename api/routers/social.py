"""
Social media API router.

Read-only integration with social platforms:
- OAuth2 connection/disconnection per platform
- Content fetching (feed, saved items, etc.)
- Link classification (social vs non-social)
- Adding fetched content as ON++ sources

Session architecture (per user requirements):
- Socials: one-to-many basis — one ON++ session per provider per account
- When provider context is full: delete session (DB + provider), recreate
  brand-new session, bind to the selected provider
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Any, List, Optional
from urllib.parse import parse_qs, urlparse

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field

from open_notebook.domain.notebook import Source
from open_notebook.domain.social import SocialAccount, SocialLink, SocialPlatform, SocialPost
from open_notebook.exceptions import (
    AuthenticationError,
    ExternalServiceError,
    InvalidInputError,
    NotFoundError,
)
from open_notebook.services.social_media_service import (
    ConfigurationError,
    social_media_service,
)

router = APIRouter(prefix="/social", tags=["social"])

# ── Loopback PKCE state (RFC 8252) ──────────────────────────────────────
# state -> (code_verifier, future) for loopback OAuth callbacks
_loopback_state: dict[str, tuple[str, "threading.Event"]] = {}
_loopback_codes: dict[str, str] = {}  # state -> authorization_code
_lock = threading.Lock()


class _LoopbackHandler(BaseHTTPRequestHandler):
    """Captures the OAuth2 authorization code from the loopback redirect."""

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        state = qs.get("state", [None])[0]
        code = qs.get("code", [None])[0]
        error = qs.get("error", [None])[0]

        if error:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(f"OAuth error: {error}".encode())
            with _lock:
                if state in _loopback_codes:
                    del _loopback_codes[state]
            return

        with _lock:
            _loopback_codes[state] = code

        # Signal the waiting endpoint
        with _lock:
            if state in _loopback_state:
                _loopback_state[state][1].set()

        self.send_response(200)
        self.end_headers()
        self.wfile.write(
            b"<html><body><h1>Authorization complete</h1>"
            b"<p>You can close this window and return to Open Notebook++.</p>"
            b"</body></html>"
        )

    def log_message(self, format, *args):  # noqa: ARG002
        pass  # Suppress default request logging


def _find_free_port() -> int:
    """Find a free TCP port on loopback."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_loopback_server(port: int) -> HTTPServer:
    """Start an HTTP server on the loopback port in a background thread."""
    server = HTTPServer(("127.0.0.1", port), _LoopbackHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


# ── Loopback PKCE code challenge ────────────────────────────────────────

def _pkce_pair() -> tuple[str, str]:
    """Generate (code_verifier, code_challenge) per RFC 7636."""
    verifier = base64.urlsafe_b64encode(os.urandom(32)).rstrip(b"=").decode("ascii")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


# ── Request/Response models ─────────────────────────────────────────


class PlatformInfo(BaseModel):
    id: str
    name: str
    display_name: str
    content_types: list[str]
    read_only: bool = True


class ConnectAccountRequest(BaseModel):
    platform: str = Field(..., description="Social platform: gmail, pinterest, instagram, tiktok")
    access_token: str = Field(..., description="OAuth2 access token")
    refresh_token: Optional[str] = Field(None, description="OAuth2 refresh token")
    expires_in: int = Field(..., description="Token expiry in seconds")
    scope: str = Field("", description="Granted OAuth2 scopes")
    platform_user_id: str = Field(..., description="Platform-assigned user ID")
    platform_username: str = Field(..., description="Platform username/handle")
    profile_image_url: Optional[str] = Field(None, description="Profile image URL")


class ConnectAccountResponse(BaseModel):
    account_id: str
    platform: str
    platform_username: str
    message: str


class AccountResponse(BaseModel):
    id: str
    platform: str
    platform_user_id: Optional[str]
    platform_username: Optional[str]
    profile_image_url: Optional[str]
    scope: Optional[str]
    is_active: bool
    last_sync_at: Optional[str]
    sync_error: Optional[str]
    created: Optional[str]
    updated: Optional[str]


class PostResponse(BaseModel):
    id: str
    platform: str
    platform_post_id: Optional[str]
    author: Optional[str]
    caption: Optional[str]
    content_text: Optional[str]
    media_url: Optional[str]
    media_type: Optional[str]
    media_width: Optional[int]
    media_height: Optional[int]
    thumbnail_url: Optional[str]
    permalink: Optional[str]
    published_at: Optional[str]
    fetched_at: Optional[str]
    engagement_metrics: dict
    is_saved: bool
    source_id: Optional[str]
    notebook_id: Optional[str]


class AddAsSourceRequest(BaseModel):
    notebook_id: Optional[str] = Field(None, description="Notebook ID to add source to")


class AddAsSourceResponse(BaseModel):
    source_id: str
    post_id: str
    message: str


class ClassifyLinkRequest(BaseModel):
    url: str = Field(..., description="URL to classify")


class ClassifyLinkResponse(BaseModel):
    url: str
    is_social: bool
    platform: Optional[str]
    platform_post_id: Optional[str]
    classification_confidence: float


class ClassifyBatchRequest(BaseModel):
    urls: list[str] = Field(..., description="URLs to classify")


class SyncAccountRequest(BaseModel):
    limit: int = Field(50, ge=1, le=200, description="Max items to fetch")


class SyncAccountResponse(BaseModel):
    account_id: str
    platform: str
    fetched_count: int
    message: str


class LoopbackAuthStartResponse(BaseModel):
    auth_url: str
    platform: str
    port: int
    state: str


# ── Platforms ───────────────────────────────────────────────────────


@router.get("/platforms", response_model=List[PlatformInfo])
async def list_platforms():
    """List available social media platforms."""
    return [
        PlatformInfo(
            id=p,
            name=p,
            display_name=SocialPlatform.DISPLAY_NAMES.get(p, p),
            content_types=SocialPlatform.CONTENT_TYPES.get(p, []),
            read_only=True,
        )
        for p in SocialPlatform.ALL
    ]


# ── Accounts ────────────────────────────────────────────────────────


@router.get("/accounts", response_model=List[AccountResponse])
async def list_accounts(platform: Optional[str] = Query(None, description="Filter by platform")):
    """List connected social accounts."""
    accounts = await social_media_service.list_accounts(platform=platform)
    return [
        AccountResponse(
            id=str(a.id),
            platform=a.platform,
            platform_user_id=a.platform_user_id,
            platform_username=a.platform_username,
            profile_image_url=a.profile_image_url,
            scope=a.scope,
            is_active=a.is_active,
            last_sync_at=a.last_sync_at.isoformat() if a.last_sync_at else None,
            sync_error=a.sync_error,
            created=a.created.isoformat() if a.created else None,
            updated=a.updated.isoformat() if a.updated else None,
        )
        for a in accounts
    ]


@router.get("/auth/url/{platform}")
async def get_auth_url(
    platform: str,
    redirect_uri: str = Query(..., description="OAuth2 redirect URI"),
    state: str = Query(..., description="OAuth2 state parameter"),
):
    """Get the OAuth2 authorization URL for a platform."""
    if platform not in SocialPlatform.ALL:
        raise HTTPException(status_code=400, detail=f"Unknown platform: {platform}")
    try:
        auth_url = social_media_service.get_auth_url(platform, redirect_uri, state)
        return {"auth_url": auth_url, "platform": platform}
    except ConfigurationError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/auth/url/{platform}/loopback", response_model=LoopbackAuthStartResponse)
async def get_auth_url_loopback(
    platform: str,
    state: Optional[str] = Query(None, description="OAuth2 state parameter (auto-generated if omitted)"),
):
    """Start RFC 8252 loopback PKCE OAuth flow on an ephemeral port.

    The backend binds to an ephemeral port on 127.0.0.1, generates a
    PKCE code verifier/challenge pair, and returns an authorization URL
    whose redirect_uri points to the loopback port. After the user
    completes the authorization in the browser, the redirect is captured
    by the loopback server and the code can be exchanged via
    POST /auth/callback/{platform}/loopback.
    """
    if platform not in SocialPlatform.ALL:
        raise HTTPException(status_code=400, detail=f"Unknown platform: {platform}")

    state_value = state or secrets.token_urlsafe(32)
    verifier, challenge = _pkce_pair()
    port = _find_free_port()

    # Start the loopback HTTP server to capture the redirect
    server = _start_loopback_server(port)

    # Store state -> (verifier, event) for the callback endpoint
    event = threading.Event()
    with _lock:
        _loopback_state[state_value] = (verifier, event)

    # Build the authorization URL with loopback redirect_uri
    try:
        auth_url = social_media_service.get_auth_url(
            platform,
            f"http://127.0.0.1:{port}/",
            state_value,
        )
    except ConfigurationError as e:
        # Clean up the server and state on failure
        server.shutdown()
        with _lock:
            _loopback_state.pop(state_value, None)
        raise HTTPException(status_code=500, detail=str(e))

    return LoopbackAuthStartResponse(
        auth_url=auth_url,
        platform=platform,
        port=port,
        state=state_value,
    )


@router.post("/auth/callback/{platform}/loopback", response_model=ConnectAccountResponse)
async def oauth_callback_loopback(platform: str, state: str = Query(..., description="OAuth2 state parameter")):
    """Complete loopback PKCE OAuth flow.

    Waits for the authorization code captured by the loopback server,
    then exchanges it for access/refresh tokens via the social media
    service. The code_verifier stored at flow start is used for the
    token exchange.
    """
    if platform not in SocialPlatform.ALL:
        raise HTTPException(status_code=400, detail=f"Unknown platform: {platform}")

    with _lock:
        entry = _loopback_state.get(state)
        if entry is None:
            raise HTTPException(status_code=400, detail="Unknown or expired state")
        verifier, event = entry

    # Wait for the loopback server to capture the authorization code
    # (timeout after 5 minutes)
    if not event.wait(timeout=300):
        with _lock:
            _loopback_state.pop(state, None)
        raise HTTPException(status_code=504, detail="Authorization timeout")

    with _lock:
        code = _loopback_codes.pop(state, None)
        _loopback_state.pop(state, None)

    if not code:
        raise HTTPException(status_code=400, detail="No authorization code received")

    # Exchange the code for tokens using the social media service
    try:
        token_result = await social_media_service.exchange_code_for_tokens(
            platform=platform,
            code=code,
            code_verifier=verifier,
            redirect_uri=f"http://127.0.0.1:{_find_free_port()}/",
        )
    except Exception as e:
        logger.error(f"Token exchange failed for {platform}: {e}")
        raise HTTPException(status_code=502, detail=f"Token exchange failed: {e}")

    # Store the connected account
    try:
        account = await social_media_service.connect_account(
            platform=platform,
            access_token=token_result["access_token"],
            refresh_token=token_result.get("refresh_token"),
            expires_in=token_result.get("expires_in", 0),
            scope=token_result.get("scope", ""),
            platform_user_id=token_result.get("platform_user_id", ""),
            platform_username=token_result.get("platform_username", ""),
            profile_image_url=token_result.get("profile_image_url"),
        )
    except Exception as e:
        logger.error(f"Account connection failed for {platform}: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to connect account: {e}")

    return ConnectAccountResponse(
        account_id=str(account.id),
        platform=account.platform,
        platform_username=account.platform_username or "",
        message="Account connected successfully via loopback PKCE",
    )


@router.post("/auth/callback/{platform}", response_model=ConnectAccountResponse)
async def oauth_callback(platform: str, request: ConnectAccountRequest):
    """Handle OAuth2 callback and store connected account."""
    if platform not in SocialPlatform.ALL:
        raise HTTPException(status_code=400, detail=f"Unknown platform: {platform}")
    try:
        account = await social_media_service.connect_account(
            platform=platform,
            access_token=request.access_token,
            refresh_token=request.refresh_token,
            expires_in=request.expires_in,
            scope=request.scope,
            platform_user_id=request.platform_user_id,
            platform_username=request.platform_username,
            profile_image_url=request.profile_image_url,
        )
        return ConnectAccountResponse(
            account_id=str(account.id),
            platform=account.platform,
            platform_username=account.platform_username or "",
            message="Account connected successfully",
        )
    except Exception as e:
        logger.error(f"OAuth2 callback failed for {platform}: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to connect account: {e}")


@router.post("/accounts/{account_id}/disconnect")
async def disconnect_account(account_id: str):
    """Disconnect a social account."""
    try:
        await social_media_service.disconnect_account(account_id)
        return {"message": "Account disconnected successfully"}
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Account not found")
    except Exception as e:
        logger.error(f"Disconnect failed for {account_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to disconnect account")


@router.post("/accounts/{account_id}/sync", response_model=SyncAccountResponse)
async def sync_account(account_id: str, request: SyncAccountRequest):
    """Fetch recent content from a connected social account."""
    try:
        posts = await social_media_service.fetch_account_content(
            account_id, limit=request.limit
        )
        account = await SocialAccount.get(account_id)
        return SyncAccountResponse(
            account_id=account_id,
            platform=account.platform,
            fetched_count=len(posts),
            message=f"Fetched {len(posts)} items from {account.platform}",
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Account not found")
    except AuthenticationError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except ExternalServiceError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:
        logger.error(f"Sync failed for {account_id}: {e}")
        raise HTTPException(status_code=500, detail="Sync failed")


# ── Posts ───────────────────────────────────────────────────────────


@router.get("/posts", response_model=List[PostResponse])
async def list_posts(
    platform: Optional[str] = Query(None, description="Filter by platform"),
    account_id: Optional[str] = Query(None, description="Filter by account"),
    limit: int = Query(50, ge=1, le=200, description="Max items to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
    unsaved_only: bool = Query(False, description="Only show posts not yet added as sources"),
):
    """List social media posts."""
    if unsaved_only:
        posts = await SocialPost.get_unsaved(limit=limit)
    elif account_id:
        posts = await SocialPost.get_by_account(account_id, limit=limit, offset=offset)
    else:
        # Fetch all posts across accounts (simple query)
        from open_notebook.database.repository import repo_query

        query = "SELECT * FROM social_post ORDER BY fetched_at DESC LIMIT $limit START $offset"
        vars_dict = {"limit": limit, "offset": offset}
        if platform:
            query = "SELECT * FROM social_post WHERE platform = $platform ORDER BY fetched_at DESC LIMIT $limit START $offset"
            vars_dict["platform"] = platform
        results = await repo_query(query, vars_dict)
        posts = [SocialPost(**row) for row in results] if results else []

    return [
        PostResponse(
            id=str(p.id),
            platform=p.platform,
            platform_post_id=p.platform_post_id,
            author=p.author,
            caption=p.caption,
            content_text=p.content_text,
            media_url=p.media_url,
            media_type=p.media_type,
            media_width=p.media_width,
            media_height=p.media_height,
            thumbnail_url=p.thumbnail_url,
            permalink=p.permalink,
            published_at=p.published_at.isoformat() if p.published_at else None,
            fetched_at=p.fetched_at.isoformat() if p.fetched_at else None,
            engagement_metrics=p.engagement_metrics,
            is_saved=p.is_saved,
            source_id=p.source_id,
            notebook_id=p.notebook_id,
        )
        for p in posts
    ]


@router.get("/posts/{post_id}", response_model=PostResponse)
async def get_post(post_id: str):
    """Get a specific social media post."""
    try:
        post = await SocialPost.get(post_id)
        return PostResponse(
            id=str(post.id),
            platform=post.platform,
            platform_post_id=post.platform_post_id,
            author=post.author,
            caption=post.caption,
            content_text=post.content_text,
            media_url=post.media_url,
            media_type=post.media_type,
            media_width=post.media_width,
            media_height=post.media_height,
            thumbnail_url=post.thumbnail_url,
            permalink=post.permalink,
            published_at=post.published_at.isoformat() if post.published_at else None,
            fetched_at=post.fetched_at.isoformat() if post.fetched_at else None,
            engagement_metrics=post.engagement_metrics,
            is_saved=post.is_saved,
            source_id=post.source_id,
            notebook_id=post.notebook_id,
        )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Post not found")


@router.post("/posts/{post_id}/add-as-source", response_model=AddAsSourceResponse)
async def add_post_as_source(post_id: str, request: AddAsSourceRequest):
    """Add a social post as an ON++ source in a notebook."""
    try:
        result = await social_media_service.add_post_as_source(
            post_id, notebook_id=request.notebook_id
        )
        return AddAsSourceResponse(**result)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Post not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Add post as source failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to add post as source")


# ── Link Classification ─────────────────────────────────────────────


@router.post("/links/classify", response_model=ClassifyLinkResponse)
async def classify_link(request: ClassifyLinkRequest):
    """Classify a URL as social media content or not."""
    try:
        link = await social_media_service.classify_link(request.url)
        return ClassifyLinkResponse(
            url=link.url,
            is_social=link.is_social,
            platform=link.platform,
            platform_post_id=link.platform_post_id,
            classification_confidence=link.classification_confidence,
        )
    except Exception as e:
        logger.error(f"Link classification failed: {e}")
        raise HTTPException(status_code=500, detail="Link classification failed")


@router.post("/links/classify-batch", response_model=List[ClassifyLinkResponse])
async def classify_links_batch(request: ClassifyBatchRequest):
    """Classify multiple URLs at once."""
    try:
        links = await social_media_service.batch_classify_links(request.urls)
        return [
            ClassifyLinkResponse(
                url=l.url,
                is_social=l.is_social,
                platform=l.platform,
                platform_post_id=l.platform_post_id,
                classification_confidence=l.classification_confidence,
            )
            for l in links
        ]
    except Exception as e:
        logger.error(f"Batch link classification failed: {e}")
        raise HTTPException(status_code=500, detail="Batch link classification failed")


# ── Import social post as source via link ───────────────────────────


@router.post("/import-from-link")
async def import_from_link(
    url: str = Query(..., description="Social media URL to import"),
    notebook_id: Optional[str] = Query(None, description="Notebook ID to add source to"),
):
    """Classify a link and if it's social media, fetch and import as source."""
    from open_notebook.database.repository import repo_query

    # Classify the link
    link = await social_media_service.classify_link(url)
    if not link.is_social:
        raise HTTPException(status_code=400, detail="URL is not social media content")

    # Find the corresponding social post
    posts = await repo_query(
        "SELECT * FROM social_post WHERE platform = $platform AND platform_post_id = $pid",
        {"platform": link.platform, "pid": link.platform_post_id},
    )
    if not posts:
        raise HTTPException(
            status_code=404,
            detail=f"No social post found for {link.platform} post {link.platform_post_id}",
        )

    post = SocialPost(**posts[0])
    result = await social_media_service.add_post_as_source(
        str(post.id), notebook_id=notebook_id
    )
    return result


# ── /socials/ aliases (spec-compliant path prefix) ─────────────────────
# The spec uses /socials/ as the route prefix. Existing /social/ routes are
# kept for backward compatibility; /socials/ endpoints alias to the same
# handlers where they differ only in path.


@router.get("/socials/providers", response_model=List[PlatformInfo])
async def list_platforms_socials():
    """List available social media platforms (/socials/ alias)."""
    return await list_platforms()


@router.get("/socials/credentials", response_model=List[AccountResponse])
async def list_credentials_socials():
    """List connected social credentials (/socials/ alias).

    Returns account metadata with redacted tokens (only configured status
    shown). Tokens themselves are never returned in plaintext.
    """
    return await list_accounts()


# ── Import-from-link wiring: set imported_from_social flag ─────────────


@router.post("/socials/posts/{post_id}/promote")
async def promote_social_post(
    post_id: str, notebook_id: Optional[str] = Query(None)
):
    """Promote a social_post to a source in a notebook.

    Sets imported_from_social=true on the created source record to preserve
    provenance. Manual promotion only — no auto-indexing.
    """
    from open_notebook.database.repository import repo_query

    try:
        result = await social_media_service.add_post_as_source(
            post_id, notebook_id=notebook_id
        )
        # Mark the source as imported_from_social for provenance tracking
        source_id = result.get("source_id")
        if source_id:
            await repo_query(
                "UPDATE source SET imported_from_social = true WHERE id = $sid",
                {"sid": source_id},
            )
        return AddAsSourceResponse(**result)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Post not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Promote social post failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to promote post")


# ── Background sync endpoints (Batch D) ────────────────────────────────────

class SyncStatusResponse(BaseModel):
    running: bool
    interval_hours: int
    jobs: List[dict]


@router.post("/socials/{platform}/sync")
async def sync_platform(
    platform: str,
    request: SyncAccountRequest = SyncAccountRequest(),
):
    """Trigger a manual sync for a specific social platform (/socials/ alias).

    Fetches recent content from all connected accounts on the given platform,
    respecting platform rate limits (15% safety margin).
    """
    try:
        accounts = await SocialAccount.get_all()
        platform_accounts = [
            a for a in accounts if a.platform == platform
        ]

        if not platform_accounts:
            raise HTTPException(
                status_code=404,
                detail=f"No connected accounts found for platform '{platform}'",
            )

        total_fetched = 0
        for account in platform_accounts:
            posts = await social_media_service.fetch_account_content(
                str(account.id), limit=request.limit
            )
            total_fetched += len(posts)

        return {
            "platform": platform,
            "accounts_synced": len(platform_accounts),
            "fetched_count": total_fetched,
            "message": f"Synced {total_fetched} items from {len(platform_accounts)} {platform} account(s)",
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Manual sync failed for {platform}: {e}")
        raise HTTPException(status_code=500, detail="Sync failed")


@router.get("/socials/sync/status", response_model=SyncStatusResponse)
async def sync_status():
    """Return background scheduler status for observability."""
    from open_notebook.sync.scheduler import scheduler_status

    status = scheduler_status()
    return SyncStatusResponse(
        running=status["running"],
        interval_hours=status["interval_hours"],
        jobs=status["jobs"],
    )


# Register ConfigurationError import for auth endpoint
