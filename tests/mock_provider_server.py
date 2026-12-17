#!/usr/bin/env python3
"""Local OpenAI-compatible mock provider server for Phase 3 offline testing.

Returns valid flashcard JSON for any prompt. Runs on 127.0.0.1:8080.
"""

import json
import uuid
from http.server import HTTPServer, BaseHTTPRequestHandler

# Default flashcard set returned for any prompt
DEFAULT_FLASH_CARDS = [
    {"front": "What is the powerhouse of the cell?", "back": "Mitochondria produce ATP through cellular respiration."},
    {"front": "What is cellular respiration?", "back": "The process that converts glucose and oxygen into energy (ATP)."},
    {"front": "How many mitochondria does a eukaryotic cell contain?", "back": "Hundreds of mitochondria per cell."},
    {"front": "What is the electron transport chain?", "back": "The process that generates ATP through oxidative phosphorylation."},
    {"front": "What is the role of oxygen in cellular respiration?", "back": "Oxygen is the final electron acceptor in the electron transport chain."},
    {"front": "What is the role of glucose in cellular respiration?", "back": "Glucose is a reactant that is converted into energy through cellular respiration."},
]


def _extract_user_text(body: dict) -> str:
    messages = body.get("messages", [])
    text_parts = []
    for m in messages:
        if m.get("role") == "user":
            text_parts.append(m.get("content", ""))
    return " ".join(text_parts)


def _estimate_card_count(text: str) -> int:
    """Estimate how many cards to return based on source text length."""
    words = len(text.split())
    estimated = max(1, words // 5)
    return min(estimated, 20)


def _build_flashcard_response(text: str, body: dict) -> dict:
    """Build a flashcard JSON response."""
    num_cards = _estimate_card_count(text)
    import uuid as _uuid
    cards = []
    for i in range(num_cards):
        unique_suffix = _uuid.uuid4().hex[:8]
        cards.append({
            "front": f"Question {i+1} [{unique_suffix}] about the topic content?",
            "back": f"Answer {i+1} [{unique_suffix}] derived from the topic content.",
            "hint": None,
            "chunk_id": None,
            "tags": [],
        })
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "model": body.get("model", "mock-model"),
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": json.dumps(cards)},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": len(text), "completion_tokens": num_cards * 20, "total_tokens": len(text) + num_cards * 20},
    }


def _build_chat_response(text: str, body: dict) -> dict:
    """Build a simple chat response."""
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "model": body.get("model", "mock-model"),
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": f"Mock response to: {text[:100]}"},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": len(text), "completion_tokens": 20, "total_tokens": len(text) + 20},
    }


class MockHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self._send_json({"status": "ok"})
        elif self.path == "/v1/models":
            self._send_json({"data": [{"id": "mock-model", "object": "model"}]})
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path == "/v1/chat/completions":
            content_len = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(content_len))
            user_text = _extract_user_text(body)

            # Always return flashcard JSON for any chat completion request.
            # This ensures fast (<50ms) responses regardless of which provider
            # in the fallback chain is selected.
            response = _build_flashcard_response(user_text, body)
            self._send_json(response)
        else:
            self.send_error(404)

    def _send_json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass  # Suppress default logging


if __name__ == "__main__":
    server = HTTPServer(("127.0.0.1", 8080), MockHandler)
    print("Mock provider server running on http://127.0.0.1:8080")
    server.serve_forever()
