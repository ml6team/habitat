"""A reflection model's server on this machine (design note 103): it answers each request with
a scripted reply and the usage it is scripted to report, or with 429 and the gateway's budget
body, and records every request it received, so a test sees every prompt that was sent and
every retry a library might make."""

import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# agentgateway's answer for a key past its budget (spike 01), as the core's predicate reads it.
BUDGET_BODY = {
    "error": {
        "message": "budget_exceeded: the key's token budget for this window is exceeded",
        "type": "budget_exceeded",
    }
}


@dataclass
class ModelServer:
    """`reply(n)` is the text of call n (from 1); call `refuse_at` is answered 429 with the
    budget marker. Every answered call reports `input_tokens` and `output_tokens`."""

    reply: Callable[[int], str] = lambda n: f"reply {n}"
    refuse_at: int | None = None
    input_tokens: int = 1000
    output_tokens: int = 200
    requests: list[dict[str, Any]] = field(default_factory=lambda: list[dict[str, Any]]())
    answered: int = 0
    url: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)

    def answer(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.lock:
            self.requests.append(body)
            n = len(self.requests)
            if n == self.refuse_at:
                return 429, BUDGET_BODY
            self.answered += 1
        return 200, {
            "id": f"chatcmpl-{n}",
            "object": "chat.completion",
            "created": 0,
            "model": "scripted",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": self.reply(n)},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": self.input_tokens,
                "completion_tokens": self.output_tokens,
                "total_tokens": self.input_tokens + self.output_tokens,
            },
        }


def _handler(server: ModelServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            length = int(self.headers.get("content-length", "0"))
            status, body = server.answer(json.loads(self.rfile.read(length)))
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


@contextmanager
def serving(server: ModelServer) -> Iterator[ModelServer]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(server))
    server.url = f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        httpd.shutdown()
        httpd.server_close()
