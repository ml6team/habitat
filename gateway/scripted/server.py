"""The scripted model (design note 075): an OpenAI-compatible chat completions server that
answers from a rules file. Standard library only, so the pinned Python image runs it from a
read-only mount:

    python -I /srv/scripted/server.py --replies /scripted/replies.json --port 8000

Only the gateway reaches it, in the stack's `test` profile; nothing about any model's quality
can be read from what it answers.
"""

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from rules import Document, completion  # loaded beside this file under -I

MAX_BODY = 32 * 1024 * 1024


def handler(document: Document) -> type[BaseHTTPRequestHandler]:
    class Scripted(BaseHTTPRequestHandler):
        def _send(self, status: int, body: object) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if self.path.rstrip("/") in ("/healthz", "/v1/models", "/models"):
                self._send(200, {"object": "list", "data": [{"id": "fake-model"}]})
                return
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self.path.rstrip("/").endswith("/chat/completions"):
                self._send(404, {"error": "only chat completions"})
                return
            size = int(self.headers.get("content-length") or 0)
            if size > MAX_BODY:
                self._send(413, {"error": "request too large"})
                return
            try:
                body = json.loads(self.rfile.read(size) or b"{}")
            except ValueError:
                self._send(400, {"error": "not JSON"})
                return
            self._send(200, completion(document, body if isinstance(body, dict) else {}))

        def log_message(self, format: str, *args: object) -> None:  # noqa: ARG002
            return  # requests carry prompts; the engine's logs need not

    return Scripted


def main() -> int:
    parser = argparse.ArgumentParser(prog="scripted-model")
    parser.add_argument("--replies", type=Path, required=True)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    options = parser.parse_args()
    document: Document = (
        json.loads(options.replies.read_text(encoding="utf-8"))
        if options.replies.is_file()
        else {"default": "ok", "rules": []}
    )
    server = ThreadingHTTPServer((options.host, options.port), handler(document))
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
