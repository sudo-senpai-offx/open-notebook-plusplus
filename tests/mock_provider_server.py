#!/usr/bin/env python3
"""Local OpenAI-compatible mock provider server for Phase 3 offline testing.

Returns valid flashcard JSON for any prompt. Runs on 127.0.0.1:8080.
"""

import json
import uuid
from http.server import HTTPServer, BaseHTTPRequestHandler

FLASH_CARDS = [
    {"front": "What is the powerhouse of the cell?", "back": "Mitochondria produce ATP through cellular respiration."},
    {"front": "What is cellular respiration?", "back": "The process that converts glucose and oxygen into energy (ATP)."},
    {"front": "How many mitochondria does a eukaryotic cell contain?", "back": "Hundreds of mitochondria per cell."},
    {"front": "What is the electron transport chain?", "back": "The process that generates ATP through oxidative phosphorylation."},
    {"front": "What is the role of oxygen in cellular respiration?", "back": "Oxygen is the final electron acceptor in the electron transport chain."},
    {"front": "What is the role of glucose in cellular respiration?", "back": "Glucose is a reactant that is converted into energy through cellular respiration."},
]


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
            messages = body.get("messages", [])
            user_text = ""
            for m in messages:
                if m.get("role") == "user":
                    user_text = m.get("content", "")
            cards = list(FLASH_CARDS)
            self._send_json({
                "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
                "object": "chat.completion",
                "model": body.get("model", "mock-model"),
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": json.dumps(cards)},
                    "finish_reason": "stop",
                }],
                "usage": {"prompt_tokens": len(user_text), "completion_tokens": 100, "total_tokens": len(user_text) + 100},
            })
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
