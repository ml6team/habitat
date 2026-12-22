"""Where environment components run: the `ComponentHost` port and its adapter for the
sandbox runner (design notes 006 and 026).

The runtime never runs a variant's rules itself. It posts one hook call at a time, with a
copy of the state, to the sandbox runner, which starts a fresh gVisor container for it,
and reads back a decision and the copy.
"""

from collections.abc import Mapping
from typing import Protocol

import httpx

CALL_TIMEOUT = httpx.Timeout(connect=5, read=60, write=30, pool=5)


class ComponentHost(Protocol):
    def call(self, payload: bytes) -> bytes | str:
        """The `rules` entry point's reply, or why there is none."""
        ...


class RunnerHost:
    """The sandbox runner's `POST /call/rules`, over REST like every app-to-app call."""

    def __init__(self, url: str, client: httpx.Client | None = None) -> None:
        self.url = url.rstrip("/")
        self.client = client or httpx.Client(timeout=CALL_TIMEOUT)

    def call(self, payload: bytes) -> bytes | str:
        try:
            response = self.client.post(f"{self.url}/call/rules", content=payload)
        except httpx.HTTPError as error:
            return f"the sandbox runner is unreachable: {type(error).__name__}"
        if response.status_code == 200:
            return response.content
        outcome = response.headers.get("habitat-sandbox-outcome", str(response.status_code))
        return f"sandbox {outcome}: {response.text[:200]}"


def host_from_environ(environ: Mapping[str, str]) -> ComponentHost | None:
    """No runner configured, no rules: a variant with rules is refused (B026.2)."""
    url = environ.get("HABITAT_SANDBOX_URL")
    return RunnerHost(url) if url else None
