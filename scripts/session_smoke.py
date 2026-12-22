# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx>=0.28,<1"]
# ///
"""A smoke check of a warm sandbox session in the stack (design note 108 §5): open a session on
the sandbox pool with the workspace's composite tool `find_order`, call its `run`, answer the
two broker requests as the rollout would, check the answer, and close the session.

    docker compose -p <name> exec -T control python - < scripts/session_smoke.py

It reads `HABITAT_SANDBOX_URL` (default `http://sandbox-pool:8080`) and the workspace at
`HABITAT_WORKSPACE_DIR` (default `/workspace`). No model is called and nothing is recorded.
"""

import json
import os
import sys
from pathlib import Path

import httpx

URL = os.environ.get("HABITAT_SANDBOX_URL", "http://sandbox-pool:8080").rstrip("/")
WORKSPACE = Path(os.environ.get("HABITAT_WORKSPACE_DIR", "/workspace"))
ANSWERS = {
    "find_user_id_by_email": {"content": "sara_doe_496", "error": False},
    "get_order_details": {"content": '{"order_id": "#W2611340"}', "error": False},
}


def main() -> int:
    source = (WORKSPACE / "plugins" / "find_order.py").read_text(encoding="utf-8")
    manifest = json.loads((WORKSPACE / "plugins" / "find_order.manifest.json").read_text())
    plugin = {
        "name": "find_order",
        "source": source,
        "hooks": ["run", "tools"],
        "manifest": manifest,
    }
    asked: list[str] = []
    with httpx.Client(timeout=60) as http:
        opened = http.post(f"{URL}/sessions", json={"plugins": [plugin]})
        opened.raise_for_status()
        session = opened.json()["session"]
        event = {
            "tool": "find_order",
            "arguments": {"email": "sara.doe@example.com", "order_id": "#W2611340"},
            "history": [],
        }
        body = http.post(
            f"{URL}/sessions/{session}/call",
            json={"plugin": "find_order", "hook": "run", "event": event, "state": {}},
        ).json()
        while "broker" in body:
            tool = body["broker"]["tool"]
            asked.append(tool)
            body = http.post(
                f"{URL}/sessions/{session}/answer", json={"result": ANSWERS[tool]}
            ).json()
        closed = http.delete(f"{URL}/sessions/{session}")
    done = body.get("done", {})
    print(f"broker asked: {asked}; answer: {done.get('answer')}; error: {done.get('error')}")
    print(f"seconds: {done.get('seconds')}; closed: {closed.status_code}")
    ok = (
        asked == ["find_user_id_by_email", "get_order_details"]
        and done.get("error") is None
        and "sara_doe_496" in json.dumps(done.get("answer"))
        and closed.status_code == 204
    )
    print("session smoke: " + ("passed" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
