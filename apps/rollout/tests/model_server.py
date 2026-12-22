"""A model server on this machine for the rollout's throttling tests (design note 069): it
answers 429 or a DSPy-shaped answer from a script of statuses and delays, and counts the
requests it received, so a test sees every retry a library might make. Its 429 is throttling,
or agentgateway's answer to a key past its budget (design note 103). Each answer names the
model version that answered it, as a provider does (design note 119)."""

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import cast

ANSWER = (
    "[[ ## reply ## ]]\nHow can I help?\n\n"
    '[[ ## tool_calls ## ]]\n{"tool_calls": []}\n\n'
    "[[ ## completed ## ]]\n"
)
THROTTLED: dict[str, object] = {"error": {"message": "slow down", "type": "rate_limit_exceeded"}}
# Spike 01: agentgateway answers a key past its budget with 429 naming `budget_exceeded`.
BUDGET_SPENT: dict[str, object] = {
    "error": {"message": "token budget exceeded", "type": "budget_exceeded"}
}


@dataclass
class ModelServer:
    """`statuses` are answered in order (the last repeats), 0 dropping the connection
    without an answer; `delays` in seconds likewise. Every 429 answers `refusal`. Per model
    asked for, the answers name `versions` in order (the last repeats): a provider moving
    each model to a new version (design note 119)."""

    statuses: list[int] = field(default_factory=lambda: [200])
    delays: list[float] = field(default_factory=lambda: [0.0])
    refusal: dict[str, object] = field(default_factory=lambda: THROTTLED)
    versions: list[str] = field(default_factory=lambda: ["stub-agent"])
    received: int = 0
    answered: dict[str, int] = field(default_factory=dict[str, int])
    # Every request's JSON body, in order (design note 124: what a call sent).
    bodies: list[dict[str, object]] = field(default_factory=list[dict[str, object]])
    url: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)

    def next(self) -> tuple[int, float]:
        with self.lock:
            index = self.received
            self.received += 1
        return (
            self.statuses[min(index, len(self.statuses) - 1)],
            self.delays[min(index, len(self.delays) - 1)],
        )

    def version(self, asked: str) -> str:
        """The model version the next answer to a request for `asked` names."""
        with self.lock:
            index = self.answered.get(asked, 0)
            self.answered[asked] = index + 1
        return self.versions[min(index, len(self.versions) - 1)]


def _body(raw: bytes) -> dict[str, object]:
    try:
        found = json.loads(raw)
    except ValueError:
        return {}
    return cast(dict[str, object], found) if isinstance(found, dict) else {}


def _handler(server: ModelServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            length = int(self.headers.get("content-length", "0"))
            body_in = _body(self.rfile.read(length))
            with server.lock:
                server.bodies.append(body_in)
            asked = str(body_in.get("model", ""))
            status, delay = server.next()
            time.sleep(delay)
            if status == 0:  # drop the connection without an answer
                self.close_connection = True
                return
            if status in (400, 429, 503):  # a refusal: throttled, unavailable, or too long
                body = server.refusal
            else:
                body = {
                    "id": "chatcmpl-test",
                    "object": "chat.completion",
                    "created": 0,
                    "model": server.version(asked),
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": ANSWER},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 5000,
                        "completion_tokens": 40,
                        "total_tokens": 5040,
                        "prompt_tokens_details": {"cached_tokens": 4096},
                    },
                }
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
