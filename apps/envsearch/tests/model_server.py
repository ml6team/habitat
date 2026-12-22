"""A designer model's server on this machine (design note 103): it answers every request with
429 and the gateway's budget body, and records every request it received, so a test sees every
retry a library might make."""

import json
import threading
from collections.abc import Iterator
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
class BudgetServer:
    requests: list[dict[str, Any]] = field(default_factory=lambda: list[dict[str, Any]]())
    url: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)


def _handler(server: BudgetServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            length = int(self.headers.get("content-length", "0"))
            body = json.loads(self.rfile.read(length))
            with server.lock:
                server.requests.append(body)
            data = json.dumps(BUDGET_BODY).encode()
            self.send_response(429)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


@contextmanager
def serving(server: BudgetServer) -> Iterator[BudgetServer]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(server))
    server.url = f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        httpd.shutdown()
        httpd.server_close()
