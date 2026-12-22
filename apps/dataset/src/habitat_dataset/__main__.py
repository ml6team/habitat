"""`habitat-dataset`: start one of the servers, load an export, or fill the index.

    habitat-dataset serve interactions|traces|metrics|memory|adapters [--host H] [--port P]
    habitat-dataset stage SOURCE PATH... [--by NAME]
    habitat-dataset contract | sources | profile SOURCE [--file F]
    habitat-dataset sample SOURCE FILE [--n N] [--where T]
    habitat-dataset adapters try DIRECTORY [--source S] [--n N] | propose NAME@VERSION --source S
    habitat-dataset load --spec FILE
    habitat-dataset load DIRECTORY [--seed N] [--held-out SHARE] [--verdict SCORE]
    habitat-dataset index

Each is given one database address in its environment (`HABITAT_DATABASE_URL`, with the
role's password in the file `HABITAT_DATABASE_PASSWORD_FILE` names): the reader's for
`interactions` and `traces`, the measurer's for `metrics`, control's for `stage` and `load`,
the tracker's for `memory` and for `index` (which indexes the record's graded episodes not
indexed yet, B159.31). `load` also indexes the export's interactions when the tracker's
address is given (`HABITAT_INDEX_DATABASE_URL`, `HABITAT_INDEX_DATABASE_PASSWORD_FILE`).

`stage` reads a one-time export's files into the environment's `intake` (design note 163 §4).
`load --spec` writes a load spec (§8, a workspace's `constitution/loads/<name>.yaml`) as a run
through its adapters; `load DIRECTORY` is the shortcut for a Langfuse export.

`memory` serves `read` alone at `/mcp` and all five tools at `/mcp/<writer>`, where the
writer is `HABITAT_MEMORY_WRITER` (`tracker`): who that address is given to, and who its
entries are written by (B159.57).

A server of the stack is started with the gateway's credential, in the file
`HABITAT_GATEWAY_TOKEN_FILE` names, and then answers an MCP request only when it carries that
credential (design note 160, B160.4). Without the variable it answers every caller.
"""

import argparse
import os
import re
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from habitat_dataset.core.memory import LAB, WRITER
from habitat_dataset.core.tools import SERVERS
from habitat_dataset.shell.approval import spec_adapters
from habitat_dataset.shell.db import PASSWORD_FILE_ENV, URL_ENV, Database, Refusal, database_from
from habitat_dataset.shell.index import index_record
from habitat_dataset.shell.load import Written, load, load_spec
from habitat_dataset.shell.stage import files_of, stage

PORT_ENV = "HABITAT_DATASET_PORT"
INDEX_URL_ENV = "HABITAT_INDEX_DATABASE_URL"
INDEX_PASSWORD_FILE_ENV = "HABITAT_INDEX_DATABASE_PASSWORD_FILE"
WRITER_ENV = "HABITAT_MEMORY_WRITER"
GATEWAY_TOKEN_FILE_ENV = "HABITAT_GATEWAY_TOKEN_FILE"
MEMORY = "memory"
ADAPTERS = "adapters"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="habitat-dataset", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="start one server on one database address")
    serve.add_argument("server", choices=sorted((*SERVERS, MEMORY, ADAPTERS)))
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=None)
    staging = commands.add_parser("stage", help="stage an export's files in the intake")
    staging.add_argument("source", help="the name the files are staged under")
    staging.add_argument("paths", type=Path, nargs="+", help="files or directories")
    staging.add_argument("--by", default="person", help="who staged them")
    loading = commands.add_parser("load", help="load a spec, or an export's directory")
    loading.add_argument("directory", type=Path, nargs="?", default=None)
    loading.add_argument("--spec", type=Path, default=None, help="a load spec's YAML file")
    loading.add_argument("--seed", type=int, default=0, help="the partitions' seed")
    loading.add_argument("--held-out", type=float, default=0.5, help="the held-out share")
    loading.add_argument("--verdict", default=None, help="the score that is a case's outcome")
    commands.add_parser("index", help="index the record's episodes not indexed yet")
    # Design note 163 §7: the `adapters` server's operations, at the intake role's address.
    commands.add_parser("contract", help="what an adapter is and how its report judges it")
    commands.add_parser("sources", help="the staged sources")
    profiling = commands.add_parser("profile", help="a staged source's fields")
    profiling.add_argument("source")
    profiling.add_argument("--file", default=None)
    sampling = commands.add_parser("sample", help="records of a staged file, logged")
    sampling.add_argument("source")
    sampling.add_argument("file")
    sampling.add_argument("--n", type=int, default=10)
    sampling.add_argument("--where", default=None)
    adapters = commands.add_parser("adapters", help="try or propose an adapter")
    which = adapters.add_subparsers(dest="action", required=True)
    trying = which.add_parser("try", help="save and run an adapter on a source or its fixture")
    trying.add_argument("directory", type=Path)
    trying.add_argument("--source", default=None)
    trying.add_argument("--n", type=int, default=200)
    proposing = which.add_parser("propose", help="put a saved version to a person")
    proposing.add_argument("adapter", help="name@version")
    proposing.add_argument("--source", required=True)
    return parser


def _tracker(environ: Mapping[str, str]) -> Database | None:
    if not environ.get(INDEX_URL_ENV, "").strip():
        return None
    return database_from(
        {
            **environ,
            URL_ENV: environ[INDEX_URL_ENV],
            PASSWORD_FILE_ENV: environ.get(INDEX_PASSWORD_FILE_ENV, ""),
        }
    )


def _writer(environ: Mapping[str, str]) -> str:
    """Who the `memory` server's writing address is given to: a path's segment."""
    writer = environ.get(WRITER_ENV, "").strip() or WRITER
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", writer):
        raise Refusal(f"{WRITER_ENV} is lower-case letters, digits, '-' and '_', from a letter")
    if writer == LAB:
        raise Refusal(f"{WRITER_ENV} is not {LAB!r}: /mcp/{LAB} is the lab agent's reading address")
    return writer


def _gateway_token(environ: Mapping[str, str]) -> str | None:
    """The gateway's credential from the file the environment names; none when it names no
    file. A file that is named and cannot be read, or is empty, is refused: a server that was
    meant to be locked never starts open."""
    named = environ.get(GATEWAY_TOKEN_FILE_ENV, "").strip()
    if not named:
        return None
    try:
        token = Path(named).read_text(encoding="utf-8").strip()
    except OSError as error:
        raise Refusal(f"{GATEWAY_TOKEN_FILE_ENV} names a file that cannot be read") from error
    if not token:
        raise Refusal(f"{GATEWAY_TOKEN_FILE_ENV} names an empty file")
    return token


def _report(name: str, written: Written) -> None:
    indexed = (
        "the index was left alone (no tracker's address)"
        if written.interactions is None
        else f"{written.interactions} interactions indexed"
    )
    print(
        f"loaded {name} as {written.run}: {written.cases} cases, {written.steps} steps, "
        f"{written.spans} spans, {written.partitions} partitions added; {indexed}"
    )


def _load(
    arguments: argparse.Namespace,
    database: Database,
    tracker: Database | None,
    environ: Mapping[str, str],
) -> int:
    if (arguments.spec is None) == (arguments.directory is None):
        raise Refusal("load takes a directory or --spec FILE, one of the two")
    if arguments.directory is not None:
        written = load(
            arguments.directory, database, tracker, arguments.seed, arguments.held_out,
            arguments.verdict,
        )  # fmt: skip
        _report(arguments.directory.name, written)
        return 0
    import yaml

    from habitat_dataset.core.loads import SpecRefused, spec_of
    from habitat_dataset.shell.adapters import runner_of

    try:
        spec = spec_of(yaml.safe_load(arguments.spec.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, SpecRefused) as error:
        raise Refusal(f"{arguments.spec}: {error}") from error
    runner = runner_of(environ)  # an agent's adapter only in the sandbox
    done = load_spec(
        spec, database, tracker, spec_adapters(spec, database), runner, datetime.now(UTC)
    )
    if done.again:
        print(f"{spec.load}: loaded before as {done.run} ({done.state}): nothing was added")
        return 0 if done.state == "complete" else 1
    if done.state != "complete":
        print(f"habitat-dataset: {done.run} failed: {done.reason}", file=sys.stderr)
        return 1
    _report(spec.load, done.written)
    return 0


def _authoring(
    arguments: argparse.Namespace, database: Database, environ: Mapping[str, str]
) -> int:
    """The authoring operations at the intake role's address, answered as JSON."""
    from habitat_dataset.shell.adapters import read_adapter, runner_of
    from habitat_dataset.shell.authoring import (
        PgIntake,
        profile_of,
        propose,
        sample,
        try_adapter,
    )
    from habitat_dataset.shell.db import text

    intake = PgIntake(database)
    now = datetime.now(UTC)
    if arguments.command == "sources":
        found: object = intake.sources()
    elif arguments.command == "profile":
        found = profile_of(intake, arguments.source, arguments.file)
    elif arguments.command == "sample":
        found = sample(intake, arguments.source, arguments.file, arguments.n, arguments.where,
                       "cli")  # fmt: skip
    elif arguments.action == "try":
        files = dict(read_adapter(arguments.directory).files)
        found = try_adapter(
            intake, files, arguments.source, arguments.n, runner_of(environ), "cli", now
        )
    else:
        found = propose(intake, arguments.adapter, arguments.source, runner_of(environ), "cli", now)
    print(text(found))
    return 0


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    given = os.environ if environ is None else environ
    arguments = _parser().parse_args(argv)
    try:
        database = database_from(given)
        writer = _writer(given)
        token = _gateway_token(given)
        if arguments.command == "index":
            episodes, added = index_record(database)
            print(f"indexed {episodes} episodes: {added} interactions added")
            return 0
        if arguments.command == "stage":
            staged = stage(
                arguments.source, files_of(arguments.paths), database, arguments.by,
                datetime.now(UTC),
            )  # fmt: skip
            files = ", ".join(f"{f['name']} ({f['format']}, {f['records']})" for f in staged.files)
            done = "staged" if staged.added else "already staged, unchanged"
            print(f"{staged.source}: {done}: {staged.records} records from {files}")
            return 0
        if arguments.command == "load":
            return _load(arguments, database, _tracker(given), given)
        if arguments.command == "contract":
            from habitat_dataset.shell.adapters_server import contract
            from habitat_dataset.shell.db import text

            print(text(contract()))
            return 0
        if arguments.command in ("sources", "profile", "sample", "adapters"):
            return _authoring(arguments, database, given)
    except Refusal as refusal:
        print(f"habitat-dataset: {refusal}", file=sys.stderr)
        return 2
    import uvicorn

    from habitat_dataset.shell.memory import Memory
    from habitat_dataset.shell.server import create_app, create_memory_app

    port = arguments.port or int(given.get(PORT_ENV, "") or 8080)
    if arguments.server == ADAPTERS:
        from habitat_dataset.shell.adapters import runner_of
        from habitat_dataset.shell.adapters_server import create_adapters_app
        from habitat_dataset.shell.authoring import PgIntake

        app = create_adapters_app(PgIntake(database), runner_of(given), token)
    elif arguments.server == MEMORY:
        app = create_memory_app(Memory(database, lambda: datetime.now(UTC), writer), token)
    else:
        app = create_app(arguments.server, database, token)
    uvicorn.run(app, host=arguments.host, port=port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
