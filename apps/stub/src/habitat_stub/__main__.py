"""`habitat-stub serve`: the stub model on this machine (design note 068); `habitat-stub
calibrate`: a calibration file from recorded calls (design note 088)."""

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import uvicorn

from habitat_stub.api import create_app
from habitat_stub.core.calibration import (
    Read,
    calibrate,
    call_records,
    span_records,
    uncalibrated,
)
from habitat_stub.core.script import default_script
from habitat_stub.shell.ledger import load_calibration, load_script


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def calibrate_command(arguments: argparse.Namespace) -> int:
    calls: list[Path] = arguments.calls or []
    spans: list[Path] = arguments.spans or []
    if not calls and not spans:
        print("name at least one --calls or --spans file", file=sys.stderr)
        return 2
    read = Read()
    for path in calls:
        read = read + call_records(_lines(path))
    for path in spans:
        read = read + span_records(_lines(path))
    recorded = arguments.recorded or datetime.now(UTC).date().isoformat()
    found = calibrate(
        read,
        recorded=recorded,
        profile=arguments.profile,
        sources=tuple(str(p) for p in (*calls, *spans)),
        limit=arguments.limit,
    )
    out: Path = arguments.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(found.model_dump_json(indent=2) + "\n", encoding="utf-8")
    sampled = sum(1 for r in found.roles.values() if r.samples)
    print(
        f"wrote {out}: {len(found.roles)} roles ({sampled} with samples) from "
        f"{len(read.records)} calls; skipped {read.unreadable} unreadable and {read.sealed} sealed"
    )
    left = uncalibrated(default_script(), found)
    if left:
        print(f"left uncalibrated (no successful call recorded): {', '.join(left)}")
    return 0


def serve_command(arguments: argparse.Namespace) -> int:
    script = load_script(
        arguments.script,
        seed=arguments.seed,
        throttle=arguments.throttle,
        latency=arguments.latency,
        capacity=arguments.capacity,
        calibration=load_calibration(arguments.calibration) if arguments.calibration else None,
    )
    uvicorn.run(
        create_app(script),
        host=arguments.host,
        port=arguments.port,
        log_level="warning",
        # One event loop serves every call; the waits are asyncio sleeps.
        limit_concurrency=None,
        # Clients drop idle connections before the server does (note 069).
        timeout_keep_alive=120,
    )
    return 0


def parser() -> argparse.ArgumentParser:
    found = argparse.ArgumentParser(prog="habitat-stub", description=__doc__)
    commands = found.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Serve the stub's OpenAI-compatible API.")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--script", type=Path, default=None, help="A script file (JSON).")
    serve.add_argument("--seed", type=int, default=None)
    serve.add_argument("--throttle", type=float, default=None, help="Share of calls answered 429.")
    serve.add_argument("--latency", default=None, help="LOW:HIGH seconds per call, e.g. 1:3.")
    serve.add_argument("--capacity", type=int, default=None, help="Calls in flight before 429s.")
    serve.add_argument(
        "--calibration",
        type=Path,
        default=Path(os.environ["HABITAT_STUB_CALIBRATION"])
        if os.environ.get("HABITAT_STUB_CALIBRATION")
        else None,
        help="A calibration file (note 088; default HABITAT_STUB_CALIBRATION); its personas "
        "replay recorded calls.",
    )
    serve.set_defaults(handler=serve_command)
    calibration = commands.add_parser(
        "calibrate", help="Write a calibration file from recorded model calls (note 088)."
    )
    calibration.add_argument(
        "--calls", type=Path, action="append", help="A contract run's calls.jsonl (repeatable)."
    )
    calibration.add_argument(
        "--spans", type=Path, action="append", help="A trace store's traces.jsonl (repeatable)."
    )
    calibration.add_argument("--out", type=Path, required=True, help="The calibration to write.")
    calibration.add_argument("--profile", default="fast", help="The profile that was recorded.")
    calibration.add_argument("--recorded", default=None, help="The date recorded; default today.")
    calibration.add_argument("--limit", type=int, default=512, help="Samples kept per role.")
    calibration.set_defaults(handler=calibrate_command)
    return found


def main(argv: list[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    return int(arguments.handler(arguments))


if __name__ == "__main__":
    sys.exit(main())
