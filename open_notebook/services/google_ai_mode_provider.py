"""
Google AI Mode (Gemini 4 Hydrogen) provider implementation.

Supports three integration methods, tried in order:

1. **Temporary Thread CDP** (Lightpanda) — PRIMARY PATH. Launches an isolated
   incognito context, opens https://google.com, activates the Temporary Thread
   toggle, and sends the message. Zero account state pollutes the session.
   Fail-fast CAPTCHA / /sorry/ detection raises ProviderRateLimitOrCaptchaError
   in <1s so routing.py fails over to DeepSeek Web immediately.
2. **Local wrapper URL** (GOOGLE_AI_MODE_URL) — points to a lightweight
   OpenAI-compatible wrapper (e.g. XD06/google-ai-mode). No Playwright/CDP.
3. **Direct Gemini API** (GEMINI_API_KEY) — uses Google's official
   OpenAI-compatible endpoint at
   https://generativelanguage.googleapis.com/v1beta/openai/
   Requires a free Gemini API key from Google AI Studio.

Context feeding: Google AI Mode has a sliding window context (32K free tier),
so older turns drop out when the limit is exceeded. Every Temporary Thread
call wires context_regulator.py rolling history compaction
([hierarchical_summary + last 4 turns + user_query]) so multi-turn chats never
lose context when threads expire or reset.
"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from loguru import logger

from open_notebook.ai.context_regulator import ContextRegulator
from open_notebook.ai.models import ProcessingFlags
from open_notebook.ai.providers import (
    PROVIDER_GOOGLE_AI_MODE,
    BaseProvider,
    ProviderConfig,
    ProviderRateLimitOrCaptchaError,
    ProviderSendResult,
)

# ── Constants ──────────────────────────────────────────────────────────────

# Fail-fast window: if /sorry/ or a CAPTCHA block selector is still present
# after this many seconds, raise immediately instead of waiting out a
# selector timeout.
CAPTCHA_FAIL_FAST_SECONDS = 1.0

# URL path that indicates Google is showing a consent/CAPTCHA interstitial.
SORRY_URL_PATH = "/sorry/"

# DOM selectors that indicate a CAPTCHA or block page.
CAPTCHA_SELECTORS = [
    "#captcha-form",
    ".g-recaptcha",
    "[data-captcha]",
    "#recaptcha",
    ".captcha",
    "iframe[src*='recaptcha']",
    "iframe[src*='captcha']",
]

# Temporary Thread toggle selector on Google AI Mode.
TEMPORARY_THREAD_TOGGLE_SELECTOR = (
    '[aria-label*="Temporary thread"]'
    ', [data-temporary-thread]'
    ', button:has-text("Temporary thread")'
    ', [role="switch"][aria-checked="false"]:near(:text("Temporary"))'
)


class GoogleAIModeProvider(BaseProvider):
    """Google AI Mode provider: Temporary Thread CDP primary path,
    wrapper URL fallback, or direct Gemini API."""

    def __init__(self, config: ProviderConfig):
        super().__init__(PROVIDER_GOOGLE_AI_MODE, config)
        # Per-notebook rolling history state for Temporary Thread sessions.
        # {notebook_id: {"last_used_at": datetime, "history_text": str}}
        self._session_state: Dict[str, Dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Configuration helpers
    # ------------------------------------------------------------------

    async def _get_flags(self) -> ProcessingFlags:
        """Get ProcessingFlags instance (async)."""
        return await ProcessingFlags.get_instance()

    async def _gemini_api_key(self) -> Optional[str]:
        return os.getenv("GEMINI_API_KEY") or (await self._get_flags()).gemini_api_key

    def _gemini_base_url(self) -> str:
        return os.getenv(
            "GEMINI_API_BASE_URL",
            "https://generativelanguage.googleapis.com/v1beta/openai",
        )

    async def _wrapper_url(self) -> Optional[str]:
        return (await self._get_flags()).google_ai_mode_url

    async def _lightpanda_cdp_url(self) -> Optional[str]:
        return (await self._get_flags()).lightpanda_cdp_url

    # ------------------------------------------------------------------
    # Rolling history compaction (context_regulator.py integration)
    # ------------------------------------------------------------------

    def _get_session_state(self, notebook_id: Optional[str]) -> Dict[str, Any]:
        """Return (creating if needed) the rolling-history state for a notebook."""
        if not notebook_id:
            notebook_id = "__default__"
        if notebook_id not in self._session_state:
            self._session_state[notebook_id] = {
                "last_used_at": None,
                "history_text": "",
            }
        return self._session_state[notebook_id]

    def _compact_rolling_history(
        self,
        notebook_id: Optional[str],
        history_text: str,
        hierarchical_summary: Optional[str],
        session_ttl_hours: Optional[int],
    ) -> str:
        """Apply context_regulator.py rolling history compaction.

        Reconstructs:
            [hierarchical_summary.md + last 4 raw turns + new query]

        Returns the compacted history text (unchanged if no compaction needed).
        """
        if not history_text and not hierarchical_summary:
            return history_text

        session_state = self._get_session_state(notebook_id)
        last_used_at = session_state["last_used_at"]

        regulator = ContextRegulator(source_artifacts={})
        compacted, was_compacted = regulator.compact_rolling_history(
            history_text=history_text,
            session_ttl_hours=session_ttl_hours,
            last_used_at=last_used_at,
            hierarchical_summary=hierarchical_summary,
        )

        if was_compacted:
            logger.info(
                f"Google AI Mode rolling history compacted for notebook "
                f"{notebook_id or '__default__'}: "
                f"{len(history_text)} -> {len(compacted)} chars"
            )

        return compacted

    # ------------------------------------------------------------------
    # Availability
    # ------------------------------------------------------------------

    async def is_available(self) -> bool:
        """Google AI Mode is available if any of:
        - A wrapper URL is configured and reachable
        - A Lightpanda CDP server is running and reachable
        - A Gemini API key is set
        """
        flags = await self._get_flags()

        # Option 1: Wrapper URL
        if flags.google_ai_mode_url:
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    resp = await client.get(
                        f"{flags.google_ai_mode_url.rstrip('/')}/health"
                    )
                    if resp.status_code == 200:
                        return True
            except Exception:  # noqa: BLE001
                pass

        # Option 2: Lightpanda CDP server (primary path for Temporary Threads)
        if flags.lightpanda_cdp_url:
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    resp = await client.get(
                        f"{flags.lightpanda_cdp_url.rstrip('/')}/json/protocol"
                    )
                    if resp.status_code == 200:
                        return True
            except Exception:  # noqa: BLE001
                pass

        # Option 3: Direct Gemini API
        return bool(await self._gemini_api_key())

    # ------------------------------------------------------------------
    # Send message
    # ------------------------------------------------------------------

    async def _send_message_impl(
        self,
        message: str,
        *,
        session_id: Optional[str] = None,
        thinking_enabled: bool = False,
        ref_file_ids: Optional[List[str]] = None,
        timeout: float = 120.0,
        model: Optional[str] = None,
        notebook_id: Optional[str] = None,
        pc_fallback: bool = False,
        hierarchical_summary: Optional[str] = None,
        session_ttl_hours: Optional[int] = None,
    ) -> ProviderSendResult:
        """Send a message to Google AI Mode.

        Tries methods in order:
        1. Temporary Thread CDP (Lightpanda) — PRIMARY PATH
        2. Local wrapper URL (GOOGLE_AI_MODE_URL)
        3. Direct Gemini API (GEMINI_API_KEY)

        For the Temporary Thread path, rolling history compaction from
        context_regulator.py is applied on every call.
        """
        # Proactive rate limit check to avoid client bans / ToS violations
        rate_limit_error = await self._check_rate_limit()
        if rate_limit_error:
            return ProviderSendResult(
                ok=False,
                error=rate_limit_error,
                rate_limited=True,
                used_provider=self.provider_id,
            )

        # --- Option 1: Temporary Thread CDP (Lightpanda) — PRIMARY ---
        lightpanda_url = await self._lightpanda_cdp_url()
        if lightpanda_url:
            return await self._send_via_temporary_thread_cdp(
                lightpanda_url,
                message,
                session_id,
                thinking_enabled,
                ref_file_ids,
                timeout,
                notebook_id=notebook_id,
                hierarchical_summary=hierarchical_summary,
                session_ttl_hours=session_ttl_hours,
            )

        # --- Option 2: Local wrapper URL ---
        wrapper_url = await self._wrapper_url()
        if wrapper_url:
            return await self._send_via_wrapper(
                wrapper_url, message, session_id, thinking_enabled,
                ref_file_ids, timeout,
            )

        # --- Option 3: Direct Gemini API ---
        api_key = await self._gemini_api_key()
        if not api_key:
            return ProviderSendResult(
                ok=False,
                error=(
                    "Google AI Mode not configured. "
                    "Set LIGHTPANDA_CDP_URL for Temporary Thread CDP access, "
                    "set GOOGLE_AI_MODE_URL to point to a local wrapper, "
                    "or set GEMINI_API_KEY to use the Gemini API directly."
                ),
                used_provider=self.provider_id,
            )

        return await self._send_via_gemini_api(
            api_key, message, session_id, thinking_enabled, ref_file_ids, timeout, model
        )

    # ------------------------------------------------------------------
    # Temporary Thread CDP path (Lightpanda) — PRIMARY
    # ------------------------------------------------------------------

    async def _send_via_temporary_thread_cdp(
        self,
        cdp_url: str,
        message: str,
        session_id: Optional[str],
        thinking_enabled: bool,
        ref_file_ids: Optional[List[str]],
        timeout: float,
        *,
        notebook_id: Optional[str] = None,
        hierarchical_summary: Optional[str] = None,
        session_ttl_hours: Optional[int] = None,
    ) -> ProviderSendResult:
        """Send via Lightpanda Temporary Thread CDP.

        Flow:
        1. Launch an isolated incognito context.
        2. Navigate to https://google.com.
        3. Fail-fast: check page.url for /sorry/ and CAPTCHA DOM selectors
           within CAPTCHA_FAIL_FAST_SECONDS; raise
           ProviderRateLimitOrCaptchaError if detected.
        4. Activate the Temporary Thread toggle.
        5. Apply rolling history compaction ([hierarchical_summary +
           last 4 turns + user_query]) from context_regulator.py.
        6. Send the message and extract the response.

        Zero account state pollutes the session — Temporary Threads are
        unauthenticated incognito-style chats.
        """
        from lightpanda.browser import Browser

        browser = None
        session = None

        try:
            # Lightpanda spawns its own binary; connect to the CDP server
            # if one is already running, otherwise start a fresh one.
            browser = Browser(
                timeout=timeout,  # Lightpanda uses seconds
                verbose=False,
            )

            # Step 1: Launch an isolated browsing context (Temporary Thread).
            session = browser.new_session()

            # Step 2: Navigate to Google.
            await asyncio.wait_for(
                asyncio.to_thread(
                    session.goto,
                    url="https://www.google.com",
                    wait_until="networkidle",
                    timeout=int(timeout * 1000),
                ),
                timeout=timeout,
            )

            # Step 3: Fail-fast CAPTCHA / /sorry/ detection.
            # Check page URL immediately.
            page_url = getattr(session, "url", "") or ""
            if SORRY_URL_PATH in page_url:
                raise ProviderRateLimitOrCaptchaError(
                    provider_id=self.provider_id,
                    message=(
                        "Google AI Mode CAPTCHA / consent interstitial detected "
                        f"({page_url}). Failing over to DeepSeek Web."
                    ),
                )

            # Check CAPTCHA DOM selectors immediately (no long wait).
            captcha_found = await asyncio.wait_for(
                asyncio.to_thread(self._detect_captcha, session),
                timeout=CAPTCHA_FAIL_FAST_SECONDS,
            )
            if captcha_found:
                raise ProviderRateLimitOrCaptchaError(
                    provider_id=self.provider_id,
                    message=(
                        "Google AI Mode CAPTCHA block detected. "
                        "Failing over to DeepSeek Web."
                    ),
                )

            # Step 4: Activate the Temporary Thread toggle.
            await asyncio.wait_for(
                asyncio.to_thread(
                    self._activate_temporary_thread, session
                ),
                timeout=min(5.0, timeout),
            )

            # Step 5: Apply rolling history compaction.
            session_state = self._get_session_state(notebook_id)
            compacted_history = self._compact_rolling_history(
                notebook_id=notebook_id,
                history_text=session_state["history_text"],
                hierarchical_summary=hierarchical_summary,
                session_ttl_hours=session_ttl_hours,
            )

            # Build the full prompt with compacted history + user query.
            full_prompt = message
            if compacted_history:
                full_prompt = (
                    f"Conversation History (compacted):\n{compacted_history}\n\n"
                    f"User Query: {message}"
                )

            # Step 6: Fill the search box and submit.
            await asyncio.wait_for(
                asyncio.to_thread(
                    session.fill,
                    value=full_prompt,
                    selector='input[name="q"]',
                ),
                timeout=timeout,
            )
            await asyncio.wait_for(
                asyncio.to_thread(
                    session.press, key="Enter", selector='input[name="q"]'
                ),
                timeout=timeout,
            )

            # Wait for AI Mode response to appear.
            await asyncio.wait_for(
                asyncio.to_thread(
                    session.wait_for_selector,
                    selector=".n6owBd, .T286Pc, [data-mstk]",
                    timeout=int(timeout * 1000),
                ),
                timeout=timeout,
            )

            # Extract response as markdown.
            response_text = session.markdown() or ""

            # Update session state: mark last_used_at and store history.
            session_state["last_used_at"] = datetime.now(timezone.utc)
            session_state["history_text"] = compacted_history + (
                f"\nUser: {message}\nAssistant: {response_text}"
                if response_text
                else ""
            )

            if not response_text or not response_text.strip():
                return ProviderSendResult(
                    ok=False,
                    error="Empty response from Google AI Mode Temporary Thread.",
                    used_provider=self.provider_id,
                )

            return ProviderSendResult(
                ok=True,
                response=response_text.strip(),
                session_id=session_id,
                used_provider=self.provider_id,
                ref_file_ids=ref_file_ids or [],
            )

        except ProviderRateLimitOrCaptchaError:
            # Re-raise so routing.py can fail over immediately.
            raise
        except asyncio.TimeoutError as exc:
            logger.error(f"Google AI Mode Temporary Thread timed out: {exc}")
            return ProviderSendResult(
                ok=False,
                error=f"Google AI Mode Temporary Thread timed out: {exc}",
                used_provider=self.provider_id,
            )
        except ImportError:
            logger.error("lightpanda package not installed. Install with: pip install lightpanda")
            return ProviderSendResult(
                ok=False,
                error=(
                    "Lightpanda CDP requires the lightpanda package. "
                    "Install with: pip install lightpanda"
                ),
                used_provider=self.provider_id,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Google AI Mode Temporary Thread failed: {exc}")
            return ProviderSendResult(
                ok=False,
                error=f"Google AI Mode Temporary Thread failed: {exc}",
                used_provider=self.provider_id,
            )
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:  # noqa: BLE001
                    pass
            if browser is not None:
                try:
                    browser.close()
                except Exception:  # noqa: BLE001
                    pass

    @staticmethod
    def _detect_captcha(session: Any) -> bool:
        """Check if any CAPTCHA/block selector is present on the page.

        Returns True if a CAPTCHA indicator is found. This is a synchronous
        check that returns immediately (no waiting for elements to appear).
        """
        try:
            for selector in CAPTCHA_SELECTORS:
                try:
                    element = session.query_selector(selector)
                    if element is not None:
                        return True
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            pass
        return False

    @staticmethod
    def _activate_temporary_thread(session: Any) -> None:
        """Activate the Temporary Thread toggle on Google AI Mode.

        Tries several selector strategies to find and click the toggle.
        If the toggle is not found, this is a best-effort operation — the
        session may still be a regular (non-temporary) thread.
        """
        try:
            for selector in TEMPORARY_THREAD_TOGGLE_SELECTOR.split(","):
                selector = selector.strip()
                if not selector:
                    continue
                try:
                    element = session.query_selector(selector)
                    if element is not None:
                        element.click()
                        logger.debug(
                            f"Activated Temporary Thread toggle: {selector}"
                        )
                        return
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    # Wrapper path (XD06/google-ai-mode or similar)
    # ------------------------------------------------------------------

    async def _send_via_wrapper(
        self,
        ai_mode_url: str,
        message: str,
        session_id: Optional[str],
        thinking_enabled: bool,
        ref_file_ids: Optional[List[str]],
        timeout: float,
    ) -> ProviderSendResult:
        """Send via XD06/google-ai-mode OpenAI-compatible wrapper at /v1/chat/completions."""
        model_name = "google-ai-mode"
        payload: Dict[str, Any] = {
            "model": model_name,
            "messages": [{"role": "user", "content": message}],
            "stream": False,
        }

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                base = ai_mode_url.rstrip("/")
                endpoint = (
                    f"{base}/chat/completions"
                    if base.endswith("/v1")
                    else f"{base}/v1/chat/completions"
                )
                resp = await client.post(endpoint, json=payload)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Google AI Mode wrapper request failed: {exc}")
            return ProviderSendResult(
                ok=False,
                error=f"Google AI Mode wrapper request failed: {exc}",
                used_provider=self.provider_id,
            )

        if resp.status_code == 401:
            return ProviderSendResult(
                ok=False,
                error="Google AI Mode wrapper: cookies expired. Re-export cookies from browser.",
                manual_login_required=True,
                used_provider=self.provider_id,
            )

        if resp.status_code == 429:
            return ProviderSendResult(
                ok=False,
                error="Google AI Mode rate limited. Wait for quota reset.",
                rate_limited=True,
                used_provider=self.provider_id,
            )

        if resp.status_code != 200:
            return ProviderSendResult(
                ok=False,
                error=f"Google AI Mode wrapper returned HTTP {resp.status_code}: {resp.text[:200]}",
                used_provider=self.provider_id,
            )

        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return ProviderSendResult(
                ok=False,
                error=f"Google AI Mode wrapper invalid response: {exc}",
                used_provider=self.provider_id,
            )

        choices = data.get("choices", [])
        if not choices:
            return ProviderSendResult(
                ok=False,
                error="Google AI Mode wrapper returned no choices.",
                used_provider=self.provider_id,
            )

        message_data = choices[0].get("message", {})
        response_text = message_data.get("content", "")

        if not response_text:
            return ProviderSendResult(
                ok=False,
                error="Empty response from Google AI Mode wrapper.",
                used_provider=self.provider_id,
            )

        return ProviderSendResult(
            ok=True,
            response=response_text,
            session_id=session_id,
            used_provider=self.provider_id,
            ref_file_ids=ref_file_ids or [],
        )

    # ------------------------------------------------------------------
    # Direct Gemini API path (OpenAI-compatible)
    # ------------------------------------------------------------------

    async def _send_via_gemini_api(
        self,
        api_key: str,
        message: str,
        session_id: Optional[str],
        thinking_enabled: bool,
        ref_file_ids: Optional[List[str]],
        timeout: float,
        model: Optional[str],
    ) -> ProviderSendResult:
        """Send a message via the Gemini API OpenAI-compatible endpoint."""
        base_url = self._gemini_base_url().rstrip("/")
        model_name = model or "gemini-4-hydrogen"

        payload: Dict[str, Any] = {
            "model": model_name,
            "messages": [{"role": "user", "content": message}],
            "temperature": 0.7,
            "max_tokens": 4096,
        }
        if session_id:
            payload["metadata"] = {"session_id": session_id}

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{base_url}/chat/completions",
                    json=payload,
                    headers=headers,
                )
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Gemini API request failed: {exc}")
            return ProviderSendResult(
                ok=False,
                error=f"Gemini API request failed: {exc}",
                used_provider=self.provider_id,
            )

        if resp.status_code == 429:
            return ProviderSendResult(
                ok=False,
                error="Gemini API rate limited. Wait for quota reset.",
                rate_limited=True,
                used_provider=self.provider_id,
            )

        if resp.status_code == 401:
            return ProviderSendResult(
                ok=False,
                error="Gemini API invalid API key. Check GEMINI_API_KEY.",
                manual_login_required=True,
                used_provider=self.provider_id,
            )

        if resp.status_code != 200:
            return ProviderSendResult(
                ok=False,
                error=f"Gemini API returned HTTP {resp.status_code}: {resp.text[:200]}",
                used_provider=self.provider_id,
            )

        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return ProviderSendResult(
                ok=False,
                error=f"Gemini API invalid response: {exc}",
                used_provider=self.provider_id,
            )

        choices = data.get("choices", [])
        if not choices:
            return ProviderSendResult(
                ok=False,
                error="Gemini API returned no choices.",
                used_provider=self.provider_id,
            )

        message_data = choices[0].get("message", {})
        response_text = message_data.get("content", "")

        if not response_text:
            return ProviderSendResult(
                ok=False,
                error="Empty response from Gemini API.",
                used_provider=self.provider_id,
            )

        return ProviderSendResult(
            ok=True,
            response=response_text,
            session_id=session_id,
            used_provider=self.provider_id,
            ref_file_ids=ref_file_ids or [],
        )

    # ------------------------------------------------------------------
    # Attachments / session
    # ------------------------------------------------------------------

    async def upload_attachment(self, file_path: str) -> Optional[str]:
        """Google AI Mode doesn't support direct file upload via wrapper/CDP.
        Attachments are handled by ON++ preprocessor (text extraction +
        context feeding).
        """
        logger.warning(
            "Google AI Mode does not support direct file upload via wrapper/CDP. "
            "Use ON++ preprocessor for context feeding."
        )
        return None

    async def delete_session(self, session_id: str) -> bool:
        """Delete a Google AI Mode session (best effort — anonymous,
        no server-side delete)."""
        logger.info(
            f"Google AI Mode session deletion is automatic (anonymous): {session_id}"
        )
        return True

    async def get_credentials(self) -> Dict[str, Any]:
        """Return provider-specific credentials for diagnostics."""
        flags = await self._get_flags()
        return {
            "provider": self.provider_id,
            "has_wrapper_url": bool(flags.google_ai_mode_url),
            "has_lightpanda_cdp_url": bool(flags.lightpanda_cdp_url),
            "has_api_key": bool(await self._gemini_api_key()),
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_reply_parts(reply_parts: List[Dict[str, Any]]) -> str:
        """Extract text from Google AI Mode wrapper reply_parts."""
        parts = []
        for part in reply_parts:
            ptype = part.get("type", "")
            if ptype == "paragraph":
                parts.append(part.get("text", ""))
            elif ptype == "heading":
                parts.append(f"# {part.get('text', '')}")
            elif ptype == "list":
                items = part.get("items", [])
                for item in items:
                    parts.append(f"- {item}")
        return "\n".join(parts).strip()
