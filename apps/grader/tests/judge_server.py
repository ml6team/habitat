"""A stand-in gateway on this machine for the judges' model (design note 103): it answers a
chat completion or 429 from a script of statuses, and keeps every request's headers, so a
test sees every call the grader's judge route makes, retries included, and what it sent. Its
429 is throttling, or agentgateway's answer to a key past its budget."""

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCORED = '{"score": 0.8, "feedback": "ok"}'
THROTTLED: dict[str, object] = {"error": {"message": "slow down", "type": "rate_limit_exceeded"}}
# Spike 01: agentgateway answers a key past its budget with 429 naming `budget_exceeded`.
BUDGET_SPENT: dict[str, object] = {
    "error": {"message": "token budget exceeded", "type": "budget_exceeded"}
}


@dataclass
class JudgeServer:
    """`statuses` are answered in order, the last repeating; every 429 answers `refusal`,
    every 200 the judge's `answer`."""

    statuses: list[int] = field(default_factory=lambda: [200])
    refusal: dict[str, object] = field(default_factory=lambda: THROTTLED)
    answer: str = SCORED
    headers: list[dict[str, str]] = field(default_factory=list[dict[str, str]])
    url: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def received(self) -> int:
        return len(self.headers)

    def next(self, headers: dict[str, str]) -> int:
        with self.lock:
            index = len(self.headers)
            self.headers.append(headers)
        return self.statuses[min(index, len(self.statuses) - 1)]


def _handler(server: JudgeServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            length = int(self.headers.get("content-length", "0"))
            self.rfile.read(length)
            status = server.next({k.lower(): v for k, v in self.headers.items()})
            body = (
                server.refusal
                if status == 429
                else {
                    "id": "chatcmpl-judge",
                    "object": "chat.completion",
                    "created": 0,
                    "model": "judge",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": server.answer},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 900, "completion_tokens": 20, "total_tokens": 920},
                }
            )
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


@contextmanager
def serving(server: JudgeServer) -> Iterator[JudgeServer]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(server))
    server.url = f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        httpd.shutdown()
        httpd.server_close()
