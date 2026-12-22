"""Adapters on disk and how they run (design note 163 §3, §6 and §8).

- `read_adapter`: an adapter's directory: its manifest, its `adapter.py`, its fixture and its
  digest over every file.
- `shipped`: an adapter of the repository's `adapters/` directory, reviewed in a pull request,
  which is a person's approval for every environment.
- `InProcess`: a shipped adapter run in this process, with the kit's restricted builtins and
  module views but none of the sandbox's walls. It refuses any adapter that is not shipped.
- `Sandboxed`: an agent's adapter in the stack's sandbox at `HABITAT_SANDBOX_URL`, its
  worker's `adapter` entry point, one fresh interpreter for each batch of groups (§6).
- `runner_of`: the two together (`Either`): a shipped adapter in this process, an agent's in
  the sandbox, or refused when no sandbox is given.
- `fixture_check`: the fixture run and compared with its `expected.jsonl` (B163.6).
"""

import gzip
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, cast

import httpx
import yaml
from habitat_core import adapter_kit, adapter_rules

from habitat_dataset.core.adapters import Manifest, files_digest, groups, kit_groups, manifest_of
from habitat_dataset.core.interchange import Problem
from habitat_dataset.core.readers import guess, read
from habitat_dataset.core.report import Group, fixture_difference
from habitat_dataset.shell.db import Refusal

SHIPPED_ENV = "HABITAT_ADAPTERS_DIR"
MANIFEST = "adapter.yaml"
SOURCE = "adapter.py"
FIXTURE = "fixture"
EXPECTED = "expected.jsonl"
IGNORED = frozenset({"__pycache__", ".DS_Store", "adapter_kit.py", "adapter_rules.py"})


@dataclass(frozen=True)
class Adapter:
    manifest: Manifest
    source: str
    files: Mapping[str, bytes]
    digest: str
    directory: Path | None = None
    shipped: bool = False
    expected: tuple[Mapping[str, Any], ...] = field(default=())

    @property
    def id(self) -> str:
        return self.manifest.id

    @property
    def fixture(self) -> dict[str, bytes]:
        prefix = f"{FIXTURE}/"
        return {
            name.removeprefix(prefix): data
            for name, data in self.files.items()
            if name.startswith(prefix) and name != f"{prefix}{EXPECTED}"
        }


def _files(directory: Path) -> dict[str, bytes]:
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file() and not (set(path.relative_to(directory).parts) & IGNORED)
    }


def adapter_of(
    files: Mapping[str, bytes], directory: Path | None = None, shipped: bool = False
) -> Adapter:
    """An adapter from its files (path within the directory to bytes), or refused."""
    if MANIFEST not in files or SOURCE not in files:
        raise Refusal(f"an adapter holds {MANIFEST} and {SOURCE}")
    try:
        manifest = manifest_of(yaml.safe_load(files[MANIFEST].decode("utf-8")))
    except (ValueError, yaml.YAMLError) as error:
        raise Refusal(f"{MANIFEST}: {error}") from error
    expected_bytes = files.get(f"{FIXTURE}/{EXPECTED}", b"")
    expected = tuple(
        cast(Mapping[str, Any], json.loads(line))
        for line in expected_bytes.decode("utf-8").splitlines()
        if line.strip()
    )
    return Adapter(
        manifest, files[SOURCE].decode("utf-8"), dict(files), files_digest(files), directory,
        shipped, expected,
    )  # fmt: skip


def read_adapter(directory: Path) -> Adapter:
    if not directory.is_dir():
        raise Refusal(f"{directory}: not an adapter's directory")
    return adapter_of(_files(directory), directory, shipped=_is_shipped(directory))


def shipped_root(environ: Mapping[str, str] | None = None) -> Path:
    """The repository's `adapters/`: the setting, else found above this file or the working
    directory."""
    given = (os.environ if environ is None else environ).get(SHIPPED_ENV, "").strip()
    if given:
        return Path(given)
    for start in (Path(__file__).resolve(), Path.cwd().resolve()):
        for parent in start.parents:
            if (parent / "adapters").is_dir() and (parent / "apps").is_dir():
                return parent / "adapters"
    return Path("adapters")


def _is_shipped(directory: Path) -> bool:
    try:
        return directory.resolve().parent == shipped_root().resolve()
    except OSError:
        return False


def shipped(name: str, environ: Mapping[str, str] | None = None) -> Adapter:
    directory = shipped_root(environ) / name
    if not (directory / MANIFEST).is_file():
        raise Refusal(f"no shipped adapter {name!r} in {shipped_root(environ)}")
    return adapter_of(_files(directory), directory, shipped=True)


def read_parquet(data: bytes) -> list[dict[str, Any]]:
    import importlib
    import io

    parquet: Any = importlib.import_module("pyarrow.parquet")  # untyped: no stubs
    return cast(list[dict[str, Any]], parquet.read_table(io.BytesIO(data)).to_pylist())


def records(name: str, data: bytes, format_: str | None = None) -> list[dict[str, Any]]:
    """A file's records by its format (guessed when not given)."""
    raw = gzip.decompress(data) if name.lower().endswith(".gz") else data
    found = format_ or guess(name, raw[:4096])
    if found == "parquet":
        return read_parquet(raw)
    return read(raw, found, name)


def fixture_groups(adapter: Adapter) -> list[Group]:
    files = {name: records(name, data) for name, data in adapter.fixture.items()}
    return groups(adapter.manifest, files)


class Runner(Protocol):
    """Runs an adapter on groups and answers per group, as `adapter_kit.run` does, with
    `violation` set when the sandbox ended the call."""

    def run(self, adapter: Adapter, groups: Sequence[Group]) -> dict[str, Any]: ...


class InProcess:
    """A shipped adapter run in this process (§8: reviewed code). An agent's is refused."""

    def run(self, adapter: Adapter, groups: Sequence[Group]) -> dict[str, Any]:
        if not adapter.shipped:
            raise Refusal(
                f"{adapter.id} is not shipped: an agent's adapter runs only in the sandbox"
            )
        problems = adapter_rules.source_problems(adapter.source)
        if problems:
            return {"violation": problems[0], "answers": []}
        adapt = adapter_kit.instantiate(adapter.source)
        return {"violation": None, "answers": adapter_kit.run(adapt, kit_groups(groups))}


SANDBOX_URL_ENV = "HABITAT_SANDBOX_URL"
# A batch's records: one fresh interpreter in the sandbox for each batch. Note 163 assumes
# 1,000 records a second per worker; a batch, both passes, stays well inside the sandbox's
# wall clock of 20 s per call.
BATCH_RECORDS = 2_000
REQUEST_SECONDS = 60.0


def batches(groups_: Sequence[Group], most: int) -> list[list[Group]]:
    """The groups in order, cut into batches of at most `most` records; a group larger than
    that is a batch of its own."""
    found: list[list[Group]] = []
    size = 0
    for group in groups_:
        records = len(group.pointers())
        if not found or size + records > most:
            found.append([])
            size = 0
        found[-1].append(group)
        size += records
    return found


def over_wall(group: Group) -> dict[str, Any]:
    """A group the sandbox ended on its wall clock: over its CPU limit."""
    return {"key": group.key, "items": None, "reads": {}, "digests": [], "refused": None,
            "error": None, "limit": "cpu", "deterministic": None}  # fmt: skip


class Sandboxed:
    """An adapter run in the stack's sandbox (§6): the worker's `adapter` entry point, one
    fresh interpreter for each batch of groups. A batch the sandbox ends on its wall clock is
    sent again one group at a time, and a group that still ends so is over its CPU limit."""

    def __init__(
        self,
        url: str,
        batch_records: int = BATCH_RECORDS,
        limits: Mapping[str, float] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.batch_records = batch_records
        self.limits = dict(limits or {})
        self._client = httpx.Client(
            base_url=url.rstrip("/"), timeout=REQUEST_SECONDS, transport=transport
        )

    def _call(self, source: str, batch: Sequence[Group]) -> dict[str, Any] | None:
        body = {"source": source, "groups": kit_groups(batch), "limits": self.limits}
        try:
            response = self._client.post("/call/adapter", content=json.dumps(body).encode())
        except httpx.HTTPError as error:
            raise Refusal(f"the sandbox did not answer: {error}") from error
        if response.status_code == 200:
            return cast(dict[str, Any], response.json())
        if response.status_code == 502 and response.json().get("outcome") == "timeout":
            return None
        raise Refusal(f"the sandbox answered {response.status_code}: {response.text[:300]}")

    def _answered(self, source: str, batch: Sequence[Group]) -> list[dict[str, Any]]:
        answered = self._call(source, batch)
        if answered is not None:
            return [answered]
        if len(batch) == 1:
            return [{"violation": None, "answers": [over_wall(batch[0])]}]
        return [found for group in batch for found in self._answered(source, [group])]

    def run(self, adapter: Adapter, groups: Sequence[Group]) -> dict[str, Any]:
        answers: list[dict[str, Any]] = []
        for batch in batches(groups, self.batch_records):
            for answered in self._answered(adapter.source, batch):
                if answered.get("violation"):
                    return {"violation": answered["violation"], "answers": []}
                answers.extend(cast(list[dict[str, Any]], answered["answers"]))
        return {"violation": None, "answers": answers}


@dataclass(frozen=True)
class Either:
    """A shipped adapter in this process; an agent's in the sandbox, or refused without one."""

    local: Runner
    sandbox: Runner | None

    def run(self, adapter: Adapter, groups: Sequence[Group]) -> dict[str, Any]:
        if adapter.shipped:
            return self.local.run(adapter, groups)
        if self.sandbox is None:
            raise Refusal(
                f"{adapter.id} is an agent's: an agent's adapter runs only in the sandbox, "
                f"and {SANDBOX_URL_ENV} is not set"
            )
        return self.sandbox.run(adapter, groups)


def runner_of(environ: Mapping[str, str]) -> Either:
    url = environ.get(SANDBOX_URL_ENV, "").strip()
    return Either(InProcess(), Sandboxed(url) if url else None)


def fixture_check(adapter: Adapter, runner: Runner) -> list[Problem]:
    """The fixture's items against `expected.jsonl` (B163.6); a fixture with no expected items
    is refused."""
    if not adapter.fixture or not adapter.expected:
        return [Problem("fixture", f"{FIXTURE}/ holds source files and {EXPECTED}")]
    answered = runner.run(adapter, fixture_groups(adapter))
    if answered.get("violation"):
        return [Problem("fixture", "the sandbox ended the fixture's run as a violation")]
    found: list[Mapping[str, Any]] = []
    for answer in cast(list[Mapping[str, Any]], answered["answers"]):
        if answer.get("items") is None:
            reason = answer.get("error") or answer.get("refused") or answer.get("limit")
            return [Problem("fixture", f"the group {answer.get('key')} gave no items: {reason}")]
        found.extend(cast(list[Mapping[str, Any]], answer["items"]))
    return fixture_difference(adapter.expected, found)


def expected_of(adapter: Adapter, runner: Runner) -> list[Mapping[str, Any]]:
    """The items the fixture gives now: what `expected.jsonl` is written from."""
    answered = runner.run(adapter, fixture_groups(adapter))
    return [
        item
        for answer in cast(list[Mapping[str, Any]], answered["answers"])
        for item in cast(list[Mapping[str, Any]], answer.get("items") or [])
    ]
