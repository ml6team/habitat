"""features/store_ports.feature on the file adapters (design note 150 §7). The steps are
`port_steps`'s; every adapter's suite runs the same ones."""

from pathlib import Path

import pytest
from pytest_bdd import scenarios

from habitat_control.shell.files import FileRuns, file_stores

from .port_steps import *  # noqa: F403
from .port_steps import Adapters

scenarios("store_ports.feature")


def _files(data_dir: Path) -> Adapters:
    stores = file_stores(data_dir)
    runs = stores.runs
    assert isinstance(runs, FileRuns)

    def tamper(run: str, seq: int) -> None:
        path = data_dir / run / "events.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines()
        lines[seq] = lines[seq].replace('"minute":1', '"minute":4242')
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return Adapters(name="files", stores=stores, create=runs.create, tamper=tamper, traces=False)


@pytest.fixture
def adapters(tmp_path: Path) -> Adapters:
    return _files(tmp_path)
