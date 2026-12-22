# /// script
# requires-python = ">=3.12"
# ///
"""Add or remove the gVisor runtimes in a Colima profile's colima.yaml.

Colima rewrites /etc/docker/daemon.json from the `docker:` key on every start,
so runtimes registered only inside the VM disappear on `colima restart`.

The edit is a marked text block, not a YAML round trip, so the rest of the file
(comments, spacing) is left byte for byte. It only replaces the default line
`docker: {}`; a customised `docker:` section is left alone and the block to add
by hand is printed instead.

    uv run colima_config.py apply  <colima.yaml>
    uv run colima_config.py revert <colima.yaml>
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

DEFAULT_LINE = "docker: {}\n"
BEGIN = "# habitat-gvisor: begin\n"
END = "# habitat-gvisor: end\n"
BLOCK = (
    BEGIN
    + "docker:\n"
    + "  runtimes:\n"
    + "    # Code candidates and test runs: no host sockets.\n"
    + "    runsc:\n"
    + "      path: /usr/local/bin/runsc\n"
    + "    # Long-lived RPC workers: may create a Unix socket on their own mounted volume.\n"
    + "    runsc-uds:\n"
    + "      path: /usr/local/bin/runsc\n"
    + "      runtimeArgs:\n"
    + "        - --host-uds=create\n"
    + END
)


def apply(text: str) -> str | None:
    if BEGIN in text:
        return None
    if DEFAULT_LINE not in text.splitlines(keepends=True):
        raise SystemExit(
            "colima.yaml has a customised `docker:` section. Add these runtimes to it by hand:\n\n"
            + BLOCK
        )
    return text.replace(DEFAULT_LINE, BLOCK, 1)


def revert(text: str) -> str | None:
    if BEGIN not in text:
        return None
    start = text.index(BEGIN)
    end = text.index(END, start) + len(END)
    return text[:start] + DEFAULT_LINE + text[end:]


def main() -> None:
    action, path = sys.argv[1], Path(sys.argv[2])
    text = path.read_text()
    updated = apply(text) if action == "apply" else revert(text)
    if updated is None:
        print(f"{path.name}: already {'applied' if action == 'apply' else 'reverted'}")
        return
    backup = path.with_name(path.name + ".bak-gvisor")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(updated)
    print(f"{path.name}: {action} done (backup: {backup.name})")


if __name__ == "__main__":
    main()
