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
import json
import os
import time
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
#
# NOTE: In incognito/Lightpanda sessions, Google AI Mode starts in a fresh
# temporary state by default — there is no "Temporary thread" toggle to activate.
# The "New thread" button is the closest equivalent: clicking it ensures a clean
# conversation with no prior context. This selector is best-effort; if the button
# is not found, activation is skipped and the session proceeds as-is.
TEMPORARY_THREAD_TOGGLE_SELECTOR = (
    'button[aria-label="New thread"]'
    ", button.L9tyXb"
    ", button.UTNPFf"
    ', [aria-label*="Temporary thread"]'
    ", [data-temporary-thread]"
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

    def _get_session_state(self, session_id: Optional[str]) -> Dict[str, Any]:
        """Return (creating if needed) the rolling-history state for a session.

        Keyed by session_id (not notebook_id) so two chat sessions on the
        same notebook don't share provider history.
        """
        if not session_id:
            session_id = "__default__"
        if session_id not in self._session_state:
            self._session_state[session_id] = {
                "last_used_at": None,
                "history_text": "",
            }
        return self._session_state[session_id]

    def _compact_rolling_history(
        self,
        session_id: Optional[str],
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

        # Default TTL to 4h if not supplied — ensures time-based compaction
        # fires even when the caller doesn't pass session_ttl_hours.
        if session_ttl_hours is None:
            session_ttl_hours = 4

        session_state = self._get_session_state(session_id)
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
                f"Google AI Mode rolling history compacted for session "
                f"{session_id or '__default__'}: "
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
                wrapper_url,
                message,
                session_id,
                thinking_enabled,
                ref_file_ids,
                timeout,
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

        Note: cdp_url is accepted for API compatibility; Lightpanda is
        spawned per-request (spawn model). The cdp_url flag in
        ProcessingFlags gates whether this path is attempted at all.
        """
        browser = None
        session = None

        try:
            from lightpanda.browser import Browser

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
                asyncio.to_thread(self._activate_temporary_thread, session),
                timeout=min(5.0, timeout),
            )

            # Step 5: Apply rolling history compaction.
            session_state = self._get_session_state(session_id)
            compacted_history = self._compact_rolling_history(
                session_id=session_id,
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

            # Step 6: Fill the search box and submit via JavaScript (evaluate bypasses
            # Lightpanda's internal selector engine, which can raise NodeNotFound
            # on selectors that work fine in raw page JavaScript).
            #
            # Uses the React native setter pattern: framework-controlled inputs
            # track state internally, so setting .value directly won't update
            # React's internal state. The native setter bypasses the framework
            # wrapper so the input change is registered, then a synthetic input
            # event notifies React of the change.
            fill_script = (
                "(function() {"
                "  var ta = document.querySelector('textarea[placeholder=\"Ask anything\"]');"
                "  if (!ta) return false;"
                "  var nativeSetter = Object.getOwnPropertyDescriptor("
                "      HTMLTextAreaElement.prototype, 'value').set;"
                "  nativeSetter.call(ta, " + json.dumps(full_prompt) + ");"
                "  ta.dispatchEvent(new Event('input', { bubbles: true }));"
                "  return true;"
                "})();"
            )
            fill_result = await asyncio.wait_for(
                asyncio.to_thread(
                    session.evaluate,
                    script=fill_script,
                ),
                timeout=timeout,
            )
            if not fill_result:
                return ProviderSendResult(
                    ok=False,
                    error=(
                        "Textarea not found — Google AI Mode DOM may have changed. "
                        'Expected textarea[placeholder="Ask anything"].'
                    ),
                    used_provider=self.provider_id,
                )

            # Step 7: Click the Send button via JavaScript.
            click_script = (
                "(function() {"
                "  var btn = document.querySelector('button[aria-label=\"Send\"]');"
                "  if (!btn) return false;"
                "  btn.click();"
                "  return true;"
                "})();"
            )
            click_result = await asyncio.wait_for(
                asyncio.to_thread(
                    session.evaluate,
                    script=click_script,
                ),
                timeout=timeout,
            )
            if not click_result:
                return ProviderSendResult(
                    ok=False,
                    error=(
                        "Send button not found — Google AI Mode DOM may have changed. "
                        'Expected button[aria-label="Send"].'
                    ),
                    used_provider=self.provider_id,
                )

            # Wait for AI Mode response to appear using evaluate-based polling
            # (session.wait_for_selector uses Lightpanda's selector engine which
            # can raise NodeNotFound — evaluate with raw JS avoids that).
            #
            # NOTE: '[role="article"], main article' is an ASSUMED selector.
            # It has NOT been verified against the live AI Mode DOM. If this
            # returns empty after polling, inspect the answer container in
            # Chrome incognito and update this selector.
            response_selector_script = (
                "(function() {"
                "  var sel = document.querySelector('[role=\"article\"], main article');"
                "  return sel ? sel.innerText : '';"
                "})();"
            )
            deadline = time.time() + timeout
            response_text = ""
            selector_ever_found = False
            while time.time() < deadline:
                response_text = await asyncio.wait_for(
                    asyncio.to_thread(
                        session.evaluate,
                        script=response_selector_script,
                    ),
                    timeout=min(2.0, deadline - time.time()),
                )
                if response_text and response_text.strip():
                    selector_ever_found = True
                    break
                await asyncio.sleep(0.5)

            if not response_text or not response_text.strip():
                if selector_ever_found:
                    return ProviderSendResult(
                        ok=False,
                        error=(
                            "Response selector found element but returned empty text. "
                            "AI Mode may have returned an empty answer."
                        ),
                        used_provider=self.provider_id,
                    )
                return ProviderSendResult(
                    ok=False,
                    error=(
                        "Response selector '[role=\"article\"], main article' "
                        "never matched — Google AI Mode DOM may have changed. "
                        "Inspect the answer container in Chrome incognito and "
                        "update the response_selector_script."
                    ),
                    used_provider=self.provider_id,
                )

            # Update session state: mark last_used_at and store history.
            session_state["last_used_at"] = datetime.now(timezone.utc)
            session_state["history_text"] = compacted_history + (
                f"\nUser: {message}\nAssistant: {response_text}"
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
            logger.error(
                "lightpanda package not installed. Install with: pip install lightpanda"
            )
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

        Uses session.evaluate() (raw JavaScript) instead of session.query_selector()
        because Lightpanda's internal selector engine can raise NodeNotFound.
        """
        try:
            script = (
                "(function() {"
                "  var selectors = " + json.dumps(CAPTCHA_SELECTORS) + ";"
                "  for (var i = 0; i < selectors.length; i++) {"
                "    try {"
                "      if (document.querySelector(selectors[i])) return true;"
                "    } catch (e) { continue; }"
                "  }"
                "  return false;"
                "})();"
            )
            result = session.evaluate(script=script)
            return bool(result)
        except Exception:  # noqa: BLE001
            pass
        return False

    @staticmethod
    def _activate_temporary_thread(session: Any) -> None:
        """Activate the Temporary Thread toggle on Google AI Mode.

        Tries several selector strategies to find and click the toggle.
        If the toggle is not found, this is a best-effort operation — the
        session may still be a regular (non-temporary) thread.

        Uses session.evaluate() (raw JavaScript in page context) instead of
        session.query_selector() because Lightpanda's internal selector engine
        can raise NodeNotFound on selectors that work fine in raw page JS.
        """
        try:
            selectors = [
                s.strip()
                for s in TEMPORARY_THREAD_TOGGLE_SELECTOR.split(",")
                if s.strip()
            ]
            click_script = (
                "(function() {"
                "  var selectors = " + json.dumps(selectors) + ";"
                "  for (var i = 0; i < selectors.length; i++) {"
                "    try {"
                "      var el = document.querySelector(selectors[i]);"
                "      if (el) { el.click(); return true; }"
                "    } catch (e) { continue; }"
                "  }"
                "  return false;"
                "})();"
            )
            result = session.evaluate(script=click_script)
            if result:
                logger.debug("Activated Temporary Thread toggle via evaluate")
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
