"""Browser-assisted DeepSeek credential capture via Chrome DevTools Protocol.

Connects to an existing Chromium-based browser (Chrome, Chromium, Vivaldi,
Edge, Brave, Opera) launched with --remote-debugging-port=9222, intercepts
network requests, and captures the ds_session_id cookie plus the
authorization Bearer token — no CAPTCHA automation needed.

The user logs into chat.deepseek.com themselves in the visible browser
window; ON++ only reads the credentials via CDP.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import urllib.request

from loguru import logger

SESSION_DIR = Path(os.path.expanduser("~/.local/share/onb-plusplus/deepseek"))
SESSION_FILE = SESSION_DIR / "session.json"


def _discover_ws_url(url: str, timeout: float) -> str:
    """Fetch the WebSocket debugger URL from the browser's JSON endpoint."""
    import urllib.request
    import json as _json

    with urllib.request.urlopen(url, timeout=timeout) as resp:
        version_data = _json.loads(resp.read())
    return version_data.get("webSocketDebuggerUrl", url)


class BrowserUseService:
    """Manages DeepSeek credential capture via Chrome DevTools Protocol.

    Connects to a user-launched Chromium-based browser with remote debugging
    enabled (--remote-debugging-port=9222), intercepts network traffic to
    chat.deepseek.com, and captures the session credentials automatically.
    """

    def __init__(self) -> None:
        SESSION_DIR.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # CDP-based credential capture (connect to existing browser)
    # ------------------------------------------------------------------

    async def capture_deepseek_via_cdp(
        self,
        cdp_url: str = "ws://localhost:9222",
        timeout: float = 120.0,
    ) -> Dict[str, Any]:
        """Connect to an existing Chromium-based browser via Chrome DevTools
        Protocol and capture DeepSeek-web credentials.

        The user launches the browser manually with:
            chromium-browser --remote-debugging-port=9222 --user-data-dir=<profile>
            # or: vivaldi --remote-debugging-port=9222 --user-data-dir=<profile>
            # or: msedge --remote-debugging-port=9222 --user-data-dir=<profile>
            # or: brave-browser --remote-debugging-port=9222 --user-data-dir=<profile>

        then logs into chat.deepseek.com themselves. ON++ connects via CDP,
        intercepts network requests, and captures the ds_session_id cookie
        plus the authorization Bearer token — no CAPTCHA automation needed.

        Args:
            cdp_url: WebSocket URL of the DevTools endpoint.
            timeout: Maximum seconds to wait for credentials.

        Returns:
            dict with keys:
                - ds_session_id: str | None
                - authorization_token: str | None
                - user_token: str | None   (from localStorage.userToken)
                - error: str | None
        """
        try:
            import websockets
        except ImportError:
            return {
                "ds_session_id": None,
                "authorization_token": None,
                "user_token": None,
                "error": "websockets library not installed. Install with: pip install websockets",
            }

        captured: Dict[str, Optional[str]] = {
            "ds_session_id": None,
            "authorization_token": None,
            "user_token": None,
        }

        captured: Dict[str, Optional[str]] = {
            "ds_session_id": None,
            "authorization_token": None,
            "user_token": None,
        }

        try:
            # First, discover the WebSocket URL from the browser's JSON endpoint
            import urllib.request
            import json as _json

            cdp_http_url = cdp_url.replace("ws://", "http://").replace("wss://", "https://")
            version_url = f"{cdp_http_url}/json/version"

            try:
                actual_ws_url = await asyncio.to_thread(
                    _discover_ws_url, version_url, 10.0
                )
            except Exception:
                # Fallback to the original URL if discovery fails
                actual_ws_url = cdp_url

            async with websockets.connect(actual_ws_url) as ws:
                ws_id = 0

                async def send(method: str, params: Optional[dict] = None) -> dict:
                    nonlocal ws_id
                    ws_id += 1
                    msg = {"id": ws_id, "method": method}
                    if params is not None:
                        msg["params"] = params
                    await ws.send(json.dumps(msg))
                    resp = await asyncio.wait_for(ws.recv(), timeout=10.0)
                    return json.loads(resp)

                # Enable Network domain
                await send("Network.enable", {})

                # Open a new DeepSeek chat tab
                attach = await send("Target.createTarget", {"url": "https://chat.deepseek.com"})
                target_id = attach.get("result", {}).get("targetId")
                if not target_id:
                    return {
                        "ds_session_id": None,
                        "authorization_token": None,
                        "user_token": None,
                        "error": (
                            "Failed to create browser tab. Make sure the browser is "
                            "running with remote debugging enabled."
                        ),
                    }

                # Attach to the new tab
                session_attach = await send("Target.attachToTarget", {
                    "targetId": target_id,
                    "flatten": True,
                })
                session_id = session_attach.get("params", {}).get("sessionId")
                if not session_id:
                    return {
                        "ds_session_id": None,
                        "authorization_token": None,
                        "user_token": None,
                        "error": "Failed to attach to browser tab via CDP.",
                    }

                # Enable Network in the attached session
                await send("Network.enable", {})

                # Intercept requests to capture authorization header
                captured_request_ids: set = set()

                async def listen_for_requests():
                    """Continuously read CDP messages and capture credentials."""
                    nonlocal captured
                    try:
                        while True:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                            msg = json.loads(raw)
                            method = msg.get("method", "")
                            params = msg.get("params", {})
                            sid = msg.get("sessionId")

                            if sid != session_id:
                                continue

                            # Capture authorization header from request
                            if method == "Network.requestWillBeSent":
                                request = params.get("request", {})
                                url = request.get("url", "")
                                headers = request.get("headers", {})
                                if "chat.deepseek.com/api/v0/chat/completion" in url:
                                    auth = headers.get("authorization", "")
                                    if auth.startswith("Bearer "):
                                        captured["authorization_token"] = auth[7:]
                                        captured_request_ids.add(params.get("requestId"))

                    except asyncio.TimeoutError:
                        pass  # expected when no more messages
                    except Exception:
                        pass

                # Start listening in background
                listen_task = asyncio.create_task(listen_for_requests())

                # Get cookies for ds_session_id
                try:
                    cookies_resp = await send("Network.getCookies", {
                        "urls": ["https://chat.deepseek.com"]
                    }, session_id)
                    cookies = cookies_resp.get("result", {}).get("cookies", [])
                    for c in cookies:
                        if c.get("name") == "ds_session_id":
                            captured["ds_session_id"] = c.get("value")
                except Exception:
                    pass

                # Try to read userToken from localStorage
                try:
                    contexts = await send("Runtime.getExecutionContexts", {}, session_id)
                    ctx_id = None
                    for ctx in contexts.get("result", {}).get("contexts", []):
                        if ctx.get("auxData", {}).get("isDefault"):
                            ctx_id = ctx.get("id")
                            break

                    if ctx_id:
                        eval_resp = await send("Runtime.evaluate", {
                            "expression": "localStorage.getItem('userToken')",
                            "contextId": ctx_id,
                            "returnByValue": True,
                        }, session_id)
                        result = eval_resp.get("result", {})
                        user_token = result.get("value")
                        if user_token:
                            captured["user_token"] = user_token
                except Exception:
                    pass

                # Wait a bit more for any in-flight request capture
                await asyncio.sleep(2.0)
                listen_task.cancel()

                # Detach from target
                try:
                    await send("Target.detachFromTarget", {
                        "sessionId": session_id
                    })
                except Exception:
                    pass

        except websockets.exceptions.ConnectionClosedError:
            return {
                "ds_session_id": None,
                "authorization_token": None,
                "user_token": None,
                "error": (
                    f"Could not connect to browser at {cdp_url}. "
                    "Launch a Chromium-based browser (Chrome, Chromium, "
                    "Vivaldi, Edge, Brave, Opera) with: "
                    "--remote-debugging-port=9222 --user-data-dir=<profile>"
                ),
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ds_session_id": None,
                "authorization_token": None,
                "user_token": None,
                "error": f"CDP capture error: {exc}",
            }

        return {
            "ds_session_id": captured["ds_session_id"],
            "authorization_token": captured["authorization_token"],
            "user_token": captured["user_token"],
            "error": None
            if (captured["ds_session_id"] or captured["authorization_token"] or captured["user_token"])
            else "No DeepSeek credentials found in the browser. "
            "Make sure you are logged into chat.deepseek.com in the browser "
            "that has remote debugging enabled on port 9222.",
        }


# Singleton instance
browser_use_service = BrowserUseService()
