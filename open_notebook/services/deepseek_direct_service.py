"""DeepSeek-web direct API service — session-cookie based, no browser needed.

Calls chat.deepseek.com's internal web API directly using session credentials
obtained from logging into chat.deepseek.com in a browser.

Requires two tokens from the user's DeepSeek web session:
1. ds_session_id — cookie value from chat.deepseek.com
2. authorization_token — Bearer token from request headers in DevTools

No Chromium, no Playwright, no browser-use — just HTTP requests with the
user's session cookies plus the reverse-engineered ``DeepSeekHashV1``
proof-of-work answer. Works on low-RAM devices (Snapdragon 439, 3 GB RAM),
because the PoW is solved by a small WebAssembly module run through
``wasmtime`` (~0.1 s per challenge).

Flow per message:
1. ``POST /api/v0/chat_session/create`` — one chat session per conversation.
2. ``POST /api/v0/chat/create_pow_challenge`` — challenge for the target path.
3. Solve it, base64-JSON the answer into ``x-ds-pow-response``.
4. ``POST /api/v0/chat/completion`` — SSE stream, reassembled below.

WARNING: This reverse-engineers DeepSeek's web interface and may violate
DeepSeek's Terms of Service. Use at your own risk.
"""

from __future__ import annotations

import base64
import json
import os
from typing import Any, Dict, List, Optional

import requests
from loguru import logger

DEEPSEEK_BASE_URL = "https://chat.deepseek.com"
COMPLETION_PATH = "/api/v0/chat/completion"

# Headers that the DeepSeek web frontend sends with every request.
# Updated to match the live DeepSeek web client (v2.8.0, Chrome 156).
_BASE_HEADERS = {
    "accept": "*/*",
    "accept-encoding": "gzip, deflate, br, zstd",
    "accept-language": "en-US,en;q=0.9,ja;q=0.8,ms;q=0.7,zh-CN;q=0.6,zh-TW;q=0.5,zh;q=0.4",
    "cache-control": "no-cache",
    "content-type": "application/json",
    "origin": DEEPSEEK_BASE_URL,
    "pragma": "no-cache",
    "priority": "u=1, i",
    "referer": DEEPSEEK_BASE_URL + "/",
    "sec-ch-ua": '"Not:A-Brand";v="8", "Chromium";v="156", "Google Chrome";v="156"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Linux"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "x-app-version": "20241129.1",
    "x-client-bundle-id": "com.deepseek.chat",
    "x-client-locale": "en_US",
    "x-client-platform": "web",
    "x-client-timezone-offset": "28800",
    "x-client-version": "2.8.0",
    "user-agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36"
    ),
}


def _device_headers() -> Dict[str, str]:
    """Return device-specific headers that DeepSeek requires.

    The DeepSeek web frontend now sends ``x-device-id`` and may use it
    (along with session cookies) to derive the ``x-hif-dliq`` and
    ``x-hif-leim`` anti-bot tokens. A stable device ID is generated
    once and cached on the instance.
    """
    import uuid

    if not hasattr(_device_headers, "_device_id"):
        _device_headers._device_id = str(uuid.uuid4())  # type: ignore[attr-defined]
    return {
        "x-device-id": _device_headers._device_id,  # type: ignore[attr-defined]
        "x-device-model": "",
    }


def pow_solver_available() -> bool:
    """Return whether this interpreter can solve DeepSeek HashV1 challenges.

    A phone installed without the optional solver looks identical to a
    working one until the first challenge, so the session endpoint asks
    here instead of assuming. Importing the package is the check: the
    registry builds its solvers at import time and the HashV1 solver
    imports ``wasmtime``, so either missing dependency raises ImportError.
    """
    try:
        import deepseek_pow  # noqa: F401
        import wasmtime  # noqa: F401
    except ImportError:
        return False
    return True


def _solve_pow(challenge_data: Dict[str, Any]) -> Optional[str]:
    """Solve a ``DeepSeekHashV1`` challenge and return the header value.

    Returns the base64-encoded JSON body expected in ``x-ds-pow-response``,
    or None when the solver is unavailable or the algorithm is unknown.
    """
    try:
        from deepseek_pow import Challenge, registry
    except ImportError:
        logger.warning(
            "deepseek-pow is not installed; DeepSeek PoW cannot be solved. "
            "Install it with: pip install deepseek-pow wasmtime"
        )
        return None

    algorithm = challenge_data.get("algorithm") or "DeepSeekHashV1"
    try:
        challenge = Challenge(
            algorithm=algorithm,
            challenge=challenge_data["challenge"],
            salt=challenge_data["salt"],
            difficulty=challenge_data["difficulty"],
            expire_at=challenge_data["expire_at"],
            signature=challenge_data.get("signature"),
        )
        solution = registry.get(algorithm).solve(challenge)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"DeepSeek PoW solve failed: {exc}")
        return None

    payload = {
        "algorithm": algorithm,
        "challenge": challenge.challenge,
        "salt": challenge.salt,
        "answer": int(solution.answer),
        "expire_at": challenge.expire_at,
        "signature": challenge.signature,
        "target_path": challenge_data.get("target_path", COMPLETION_PATH),
    }
    return base64.b64encode(json.dumps(payload).encode()).decode()


class DeepSeekDirectService:
    """Direct API client for DeepSeek-web using session credentials."""

    def __init__(
        self,
        ds_session_id: Optional[str] = None,
        authorization_token: Optional[str] = None,
    ):
        self.ds_session_id = ds_session_id
        self.authorization_token = authorization_token
        self._session: Optional[requests.Session] = None
        self._chat_session_id: Optional[str] = None
        # Cache that settings preflight has been called for this session
        self._settings_preflight_done: bool = False

    def _get_session(self) -> requests.Session:
        if self._session is None:
            sess = requests.Session()
            sess.headers.update(_BASE_HEADERS)
            sess.headers.update(_device_headers())
            if self.ds_session_id:
                # A pasted DevTools cookie string ("a=1; b=2") carries more
                # than ds_session_id.
                if "=" in self.ds_session_id:
                    for pair in self.ds_session_id.split(";"):
                        name, _, value = pair.strip().partition("=")
                        if name and value:
                            sess.cookies.set(name.strip(), value.strip())
                else:
                    sess.cookies.set("ds_session_id", self.ds_session_id)
            if self.authorization_token:
                # Strip leading/trailing whitespace — tokens copied from
                # browser DevTools often include accidental spaces
                sess.headers["authorization"] = "Bearer " + self.authorization_token.strip()
            self._session = sess
        return self._session

    def _ensure_chat_session(self, chat_session_id: Optional[str] = None) -> bool:
        """Create or reuse a chat session on DeepSeek's web backend.

        If ``chat_session_id`` is provided, it is reused directly instead of
        creating a new conversation. Otherwise a new session is created and
        stored on this instance.
        """
        if chat_session_id:
            # Strip SurrealDB record ID prefix (e.g. "chat_session:xxx") —
            # DeepSeek-web expects a plain UUID.
            self._chat_session_id = chat_session_id.split(":", 1)[-1] if ":" in chat_session_id else chat_session_id
            return True
        if self._chat_session_id:
            return True
        try:
            sess = self._get_session()
            # DeepSeek requires settings endpoint to be called first
            self._ensure_settings()
            url = f"{DEEPSEEK_BASE_URL}/api/v0/chat_session/create"
            resp = sess.post(url, json={"character_id": None}, timeout=30)
            if resp.status_code == 200:
                data: Dict[str, Any] = resp.json()
                if data.get("code") == 0:
                    biz = (data.get("data") or {}).get("biz_data") or {}
                    chat_session = biz.get("chat_session") or {}
                    self._chat_session_id = chat_session.get("id")
                    if self._chat_session_id:
                        return True
            logger.warning(
                f"Failed to create DeepSeek chat session: HTTP {resp.status_code}"
            )
            return False
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"DeepSeek chat session creation error: {exc}")
            return False

    def _ensure_settings(self, timeout: float = 30.0) -> None:
        """Call the settings endpoint first — DeepSeek requires this before
        PoW challenge or chat session creation will succeed.

        The settings call sets internal state (cookies/tokens) that the
        downstream endpoints depend on. Without it, ``create_pow_challenge``
        returns ``{"code": 40002, "msg": "Missing Token"}``.

        Called once per session instance to avoid redundant HTTP requests.
        """
        if self._settings_preflight_done:
            return
        try:
            sess = self._get_session()
            # Generate a device ID for the ``did`` query parameter
            import uuid
            did = str(uuid.uuid4())
            sess.get(
                f"{DEEPSEEK_BASE_URL}/api/v0/client/settings",
                params={"did": did, "scope": "main"},
                timeout=timeout,
            )
            self._settings_preflight_done = True
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"DeepSeek settings preflight error: {exc}")

    def _pow_header(self, timeout: float = 30.0) -> Optional[str]:
        """Fetch a challenge and return the solved ``x-ds-pow-response``."""
        sess = self._get_session()
        # DeepSeek requires the settings endpoint to be called first
        self._ensure_settings(timeout)
        resp = sess.post(
            f"{DEEPSEEK_BASE_URL}/api/v0/chat/create_pow_challenge",
            json={"target_path": COMPLETION_PATH},
            timeout=timeout,
        )
        if resp.status_code != 200:
            logger.warning(f"DeepSeek PoW challenge failed: HTTP {resp.status_code}")
            return None
        data = resp.json()
        try:
            challenge_data = data["data"]["biz_data"]["challenge"]
        except (KeyError, TypeError):
            logger.warning(f"DeepSeek PoW challenge shape unexpected: {data}")
            return None
        return _solve_pow(challenge_data)

    def upload_file(
        self,
        file_path: str,
        filename: Optional[str] = None,
        timeout: float = 60.0,
    ) -> Optional[str]:
        """Upload a file to DeepSeek-web and return its file ID.

        Returns None if upload fails — the caller can proceed without
        the attachment.
        """
        try:
            # DeepSeek-web requires a chat session context for file uploads.
            if not self._ensure_chat_session():
                logger.warning(
                    f"Cannot create DeepSeek chat session for file upload: {file_path}"
                )
                return None

            sess = self._get_session()
            url = f"{DEEPSEEK_BASE_URL}/api/v0/file/upload"

            name = filename or os.path.basename(file_path)
            # Use a sensible content type based on extension so DeepSeek
            # can handle images and other binary files correctly.
            ext = os.path.splitext(name)[1].lower()
            content_type = {
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".png": "image/png",
                ".gif": "image/gif",
                ".webp": "image/webp",
                ".pdf": "application/pdf",
                ".txt": "text/plain",
                ".md": "text/markdown",
            }.get(ext, "application/octet-stream")
            with open(file_path, "rb") as f:
                files = {"file": (name, f, content_type)}
                resp = sess.post(url, files=files, timeout=timeout)

            if resp.status_code != 200:
                logger.warning(
                    f"DeepSeek file upload failed: HTTP {resp.status_code} for {name}"
                )
                return None

            data = resp.json()
            if data.get("code") == 0:
                biz = data.get("data", {}).get("biz_data", {})
                file_info = biz.get("file") or {}
                file_id = file_info.get("id")
                if file_id:
                    logger.info(f"DeepSeek file uploaded: {name} -> {file_id}")
                return file_id

            logger.warning(
                f"DeepSeek file upload returned code {data.get('code')} "
                f"for {name}: {data.get('msg') or data.get('biz_msg') or ''}"
            )
            return None
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"DeepSeek file upload exception for {name}: {exc}")
            return None

    def send_message(
        self,
        message: str,
        thinking_enabled: bool = False,
        timeout: float = 120.0,
        ref_file_ids: Optional[List[str]] = None,
        chat_session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Send a message to DeepSeek-web and return the response.

        Returns a dict with keys:
          - response: str | None — the AI response text
          - chat_session_id: str | None — the DeepSeek web chat session id used
          - error: str | None — error message if any
          - manual_login_required: bool — session credentials may be invalid
          - rate_limited: bool — DeepSeek rate-limited the request
          - pow_required: bool — a Proof-of-Work challenge was issued
          - pow_solved: bool — the challenge was answered
        """
        if not self.ds_session_id or not self.authorization_token:
            return {
                "response": None,
                "chat_session_id": self._chat_session_id,
                "error": (
                    "DeepSeek-web session credentials not configured. "
                    "Log in to chat.deepseek.com in a browser, then enter "
                    "ds_session_id and authorization_token in Settings."
                ),
                "manual_login_required": True,
                "rate_limited": False,
                "pow_required": False,
                "pow_solved": False,
            }

        # 1. Ensure chat session exists
        if not self._ensure_chat_session(chat_session_id=chat_session_id):
            return {
                "response": None,
                "chat_session_id": self._chat_session_id,
                "error": "Cannot create DeepSeek chat session — session may be expired.",
                "manual_login_required": True,
                "rate_limited": False,
                "pow_required": False,
                "pow_solved": False,
            }

        # 2. Solve the proof-of-work challenge for the completion endpoint
        pow_header = self._pow_header()
        if not pow_header:
            return {
                "response": None,
                "chat_session_id": self._chat_session_id,
                "error": (
                    "DeepSeek-web issued a Proof-of-Work challenge that could "
                    "not be solved. Install the solver: pip install deepseek-pow "
                    "wasmtime."
                ),
                "manual_login_required": False,
                "rate_limited": False,
                "pow_required": True,
                "pow_solved": False,
            }

        # 3. Call completion endpoint
        try:
            sess = self._get_session()
            url = f"{DEEPSEEK_BASE_URL}{COMPLETION_PATH}"

            headers = {
                "accept": "*/*",
                "referer": f"{DEEPSEEK_BASE_URL}/a/chat/s/{self._chat_session_id}",
                "x-ds-pow-response": pow_header,
            }

            data: Dict[str, Any] = {
                "chat_session_id": self._chat_session_id,
                "parent_message_id": None,
                "model_type": "default",
                "prompt": message,
                "ref_file_ids": ref_file_ids or [],
                "thinking_enabled": thinking_enabled,
                "search_enabled": False,
                "action": None,
                "preempt": False,
            }

            resp = sess.post(
                url,
                headers=headers,
                json=data,
                timeout=timeout,
                stream=True,
            )

            if resp.status_code == 401:
                return {
                    "response": None,
                    "chat_session_id": self._chat_session_id,
                    "error": "DeepSeek-web session expired or invalid credentials.",
                    "manual_login_required": True,
                    "rate_limited": False,
                    "pow_required": True,
                    "pow_solved": True,
                }

            if resp.status_code == 429:
                return {
                    "response": None,
                    "chat_session_id": self._chat_session_id,
                    "error": "DeepSeek-web rate limited.",
                    "manual_login_required": False,
                    "rate_limited": True,
                    "pow_required": True,
                    "pow_solved": True,
                }

            if resp.status_code != 200:
                return {
                    "response": None,
                    "chat_session_id": self._chat_session_id,
                    "error": (
                        f"DeepSeek-web error: HTTP {resp.status_code} — "
                        f"{resp.text[:500]}"
                    ),
                    "manual_login_required": False,
                    "rate_limited": False,
                    "pow_required": True,
                    "pow_solved": True,
                }

            content_type = resp.headers.get("content-type", "")
            if "text/event-stream" not in content_type:
                body = resp.text[:800]
                # The web API reports application-level failures as JSON
                # with HTTP 200, e.g. {"code":40300,"msg":"MISSING_HEADER"}.
                return {
                    "response": None,
                    "chat_session_id": self._chat_session_id,
                    "error": self._describe_json_error(body),
                    "manual_login_required": "invalid chat session" in body
                    or "expired" in body.lower(),
                    "rate_limited": "RATE_LIMIT" in body or "TOO_MANY" in body,
                    "pow_required": True,
                    "pow_solved": True,
                }

            response_text, thinking_text = self._read_sse(resp)

            if not response_text and not thinking_text:
                return {
                    "response": None,
                    "chat_session_id": self._chat_session_id,
                    "thinking": None,
                    "error": "Empty response from DeepSeek-web.",
                    "manual_login_required": False,
                    "rate_limited": False,
                    "pow_required": True,
                    "pow_solved": True,
                }

            return {
                "response": response_text or None,
                "chat_session_id": self._chat_session_id,
                "thinking": thinking_text or None,
                "error": None,
                "manual_login_required": False,
                "rate_limited": False,
                "pow_required": True,
                "pow_solved": True,
            }

        except requests.Timeout:
            return {
                "response": None,
                "chat_session_id": self._chat_session_id,
                "error": f"DeepSeek-web request timed out after {timeout}s.",
                "manual_login_required": False,
                "rate_limited": False,
                "pow_required": True,
                "pow_solved": True,
            }
        except Exception as exc:  # noqa: BLE001
            logger.error(f"DeepSeek-direct error: {exc}")
            return {
                "response": None,
                "chat_session_id": self._chat_session_id,
                "error": f"DeepSeek-direct service error: {exc}",
                "manual_login_required": False,
                "rate_limited": False,
                "pow_required": False,
                "pow_solved": False,
            }

    @staticmethod
    def _describe_json_error(body: str) -> str:
        """Turn DeepSeek's JSON error envelope into a readable message."""
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return f"Unexpected response format: {body}"
        code = payload.get("code")
        msg = payload.get("msg") or "unknown error"
        biz_msg = ((payload.get("data") or {}).get("biz_msg")) or ""
        detail = ": ".join(part for part in (msg, biz_msg) if part)
        return f"DeepSeek-web rejected the request (code {code}): {detail}"

    @staticmethod
    def _read_sse(resp: requests.Response) -> tuple[str, str]:
        """Reassemble the assistant's text from DeepSeek's SSE stream.

        The stream sends a full snapshot once (``{"v": {"response": ...}}``)
        and then incremental patches, e.g.
        ``{"p": "response/fragments/-1/content", "o": "APPEND", "v": "..."}``.

        Continuation patches drop ``p`` entirely and send only
        ``{"v": "..."}``. The client is expected to append to the fragment
        content it touched last; treating those as noise truncated every
        answer at the first continuation - "one two three four five" came
        back as "one two".

        Both ``RESPONSE`` and ``THINK`` fragments are tracked. ``THINK``
        fragments are the model's reasoning (extended thinking tokens) and
        are returned separately so the frontend can display them.

        Returns:
            (response_text, thinking_text) — both stripped of thinking tags,
            thinking_text may be empty when no reasoning fragments appear.

        With thinking enabled the snapshot can carry only a ``THINK``
        fragment and the answer arrives later as a whole fragment via
        ``{"p": "response/fragments", "o": "APPEND", "v": [{"id": ...}]}``.
        That path names no single fragment, so it used to be discarded and
        the answer came back empty.
        """
        fragments: Dict[str, List[str]] = {}
        order: List[str] = []
        response_fragment_ids: set[str] = set()
        think_fragment_ids: set[str] = set()
        # Concrete path of the last fragment a patch wrote to. It is the
        # only safe target for the p-less continuation events; ``None``
        # until something has been written.
        active_content_path: Optional[str] = None

        def content_path(fid: str) -> str:
            return f"response/fragments/{fid}/content"

        def record_fragment(fragment: Any, replace: bool) -> Optional[str]:
            """Register one fragment from a snapshot or a list append."""
            if not isinstance(fragment, dict) or fragment.get("id") is None:
                return None
            fid = str(fragment["id"])
            if fid not in fragments:
                fragments[fid] = [""]
                order.append(fid)
            content = fragment.get("content") or ""
            if replace:
                fragments[fid] = [content]
            else:
                fragments[fid].append(content)
            frag_type = fragment.get("type")
            if frag_type == "RESPONSE":
                response_fragment_ids.add(fid)
            elif frag_type == "THINK":
                think_fragment_ids.add(fid)
            return content_path(fid)

        def apply_patch(path: str, op: str, value: Any) -> Optional[str]:
            """Apply one patch, returning the fragment path it touched."""
            parts = path.split("/")
            if len(parts) < 3 or parts[0] != "response" or parts[1] != "fragments":
                return None
            ref = parts[2]
            if ref == "-1":
                if not order:
                    return None
                fid = order[-1]
            else:
                fid = ref
            if fid not in fragments:
                fragments[fid] = [""]
                order.append(fid)
            if not isinstance(value, str):
                return None
            if op == "APPEND":
                fragments[fid].append(value)
            else:
                fragments[fid] = [value]
            return content_path(fid)

        for raw_line in resp.iter_lines(decode_unicode=True):
            # requests types iter_lines() as bytes even when decode_unicode
            # is set, so normalise here rather than casting at every use.
            line = raw_line.decode() if isinstance(raw_line, bytes) else raw_line
            if not line or not line.startswith("data: "):
                continue
            try:
                payload = json.loads(line[6:])
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue

            snapshot = payload.get("v")
            if isinstance(snapshot, dict) and "response" in snapshot:
                inner = snapshot["response"] or {}
                for fragment in inner.get("fragments") or []:
                    touched = record_fragment(fragment, replace=True)
                    # A snapshot may be followed straight by p-less
                    # continuations, so the last fragment it named is the
                    # target from the very first one.
                    active_content_path = touched or active_content_path

            path = payload.get("p")
            if isinstance(path, str):
                op = payload.get("o") or "SET"
                value = payload.get("v")
                if (
                    path == "response/fragments"
                    and op == "APPEND"
                    and isinstance(value, list)
                ):
                    # Whole fragments appended after the snapshot - how the
                    # answer arrives when the snapshot held only THINK.
                    for fragment in value:
                        touched = record_fragment(fragment, replace=False)
                        active_content_path = touched or active_content_path
                elif op == "BATCH" and isinstance(value, list):
                    for item in value:
                        if isinstance(item, dict) and isinstance(item.get("p"), str):
                            touched = apply_patch(
                                item["p"],
                                item.get("o") or "SET",
                                item.get("v"),
                            )
                            active_content_path = touched or active_content_path
                else:
                    touched = apply_patch(path, op, value)
                    active_content_path = touched or active_content_path
            elif active_content_path and isinstance(payload.get("v"), str):
                # Spatial shorthand: no ``p`` means "same fragment as the
                # patch before this one". Non-fragment patches (status,
                # token usage, the BATCH on ``response``) never become
                # active, so they cannot swallow streamed text.
                apply_patch(active_content_path, "APPEND", payload["v"])

            if payload.get("p") == "response/status" and payload.get("v") == "FINISHED":
                break

        # Build response text from RESPONSE fragments (fall back to all if none typed).
        selected_response = response_fragment_ids or set(order)
        response_text = "".join(
            "".join(fragments[fid]) for fid in order if fid in selected_response
        ).strip()

        # Build thinking text from THINK fragments.
        thinking_text = "".join(
            "".join(fragments[fid]) for fid in order if fid in think_fragment_ids
        ).strip()

        return response_text, thinking_text


# Singleton instance (credentials set via configure())
deepseek_direct_service = DeepSeekDirectService()


def configure(
    ds_session_id: str,
    authorization_token: str,
) -> None:
    """Configure the singleton with session credentials."""
    deepseek_direct_service.ds_session_id = ds_session_id
    deepseek_direct_service.authorization_token = authorization_token
    deepseek_direct_service._session = None  # Force new session on next use
    deepseek_direct_service._chat_session_id = None
