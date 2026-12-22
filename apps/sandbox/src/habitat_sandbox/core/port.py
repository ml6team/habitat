"""The port every sandbox backend implements."""

from collections.abc import Sequence
from typing import Protocol

from .outcome import SandboxResult


class Sandbox(Protocol):
    def call(self, entrypoint: str, payload: bytes) -> SandboxResult:
        """Run the worker's entry point on the payload; data in, data out."""
        ...

    def exec(self, argv: Sequence[str]) -> SandboxResult:
        """Run a command, for test runs and probes."""
        ...
