"""The `adapters` server's tools (design note 163 §7), answered over an intake in memory."""

import json
from datetime import UTC, datetime

import pytest

from habitat_dataset.shell.adapters_server import TOOLS, answer
from habitat_dataset.shell.db import Refusal

from .test_adapters_feature import Kit, Memory, _adapter_files

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def _answered() -> tuple[Memory, Kit, object]:
    intake = Memory()
    intake.files["rows"] = {"rows.jsonl": [{"trace": "t1", "id": "s0", "name": "a",
                                            "at": "2026-11-03T10:00:00Z"}]}  # fmt: skip
    runner = Kit()
    return intake, runner, answer(intake, runner, lambda: NOW)


def test_the_server_offers_the_authoring_tools_and_no_load() -> None:
    names = [tool.name for tool in TOOLS]
    assert names == ["contract", "sources", "profile", "sample", "try", "save", "propose"]


def test_the_contract_holds_the_imports_the_kit_and_an_example() -> None:
    _, _, call = _answered()
    found = call("contract", {})  # type: ignore[operator]
    assert "json" in found["imports"]
    assert "span" in found["kit"]
    assert "def adapt" in found["example"]["adapter.py"]
    assert "validity" in found["blocking_checks"]


def test_a_try_through_the_tool_saves_and_runs_the_adapter() -> None:
    intake, runner, call = _answered()
    files = {path: data.decode() for path, data in _adapter_files().items()}
    found = call("try", {"files": files, "source": "rows"})  # type: ignore[operator]
    assert found["saved"] == "rows@1"
    assert found["report"]["passed"] is True, found["report"]
    assert runner.calls == 1
    assert list(intake.adapters) == ["rows@1"]


@pytest.mark.parametrize("path", ["/etc/adapter.py", "../adapter.py"])
def test_a_file_outside_the_adapter_is_refused(path: str) -> None:
    _, _, call = _answered()
    with pytest.raises(Refusal, match="not a path inside the adapter"):
        call("save", {"files": {path: "x"}})  # type: ignore[operator]


def test_a_sample_is_cut_to_fifty_and_names_its_pointers() -> None:
    intake, _, call = _answered()
    intake.files["rows"]["rows.jsonl"] = [
        {"trace": "t", "id": str(n), "name": "n", "at": "2026-11-02T09:00:00Z"} for n in range(80)
    ]
    found = call("sample", {"source": "rows", "file": "rows.jsonl", "n": 99})  # type: ignore[operator]
    assert len(found) == 50
    assert found[0]["pointer"] == "rows.jsonl#0"


def test_the_adapter_template_passes_its_rules_and_its_fixture() -> None:
    """`templates/adapter/` is a working adapter a coding agent copies (note 163 §7)."""
    from pathlib import Path

    from habitat_core import adapter_rules

    from habitat_dataset.shell.adapters import fixture_check, read_adapter

    template = read_adapter(Path(__file__).resolve().parents[3] / "templates" / "adapter")
    assert adapter_rules.source_problems(template.source) == []
    assert fixture_check(template, Kit()) == []


# --- What step 5's acceptance agents found missing (note 163, "Step 5") ----------------------


def test_the_contract_gives_the_kits_signatures_formats_rules_and_shape() -> None:
    _, _, call = _answered()
    found = call("contract", {})  # type: ignore[operator]
    assert found["kit"]["span"]["signature"].startswith("(*records")
    assert "jsonl" in found["formats"]
    assert "print" in found["rules"]["names"]
    assert "every attribute starting with _" in found["rules"]["attributes"]
    assert "case roots and hand-overs" in found["shape"]["spans_by_kind"]
    assert "at least one record" in found["case_data"]
    assert "§" not in json.dumps(found)


def test_a_fixture_try_checks_the_fixture_against_its_expected_items() -> None:
    _, _, call = _answered()
    files = {path: data.decode() for path, data in _adapter_files().items()}
    found = call("try", {"files": files})  # type: ignore[operator]
    assert found["report"]["checks"]["fixture"] == {"passed": True, "problems": []}
    files["fixture/expected.jsonl"] = ""
    files["adapter.yaml"] = files["adapter.yaml"].replace("version: 1", "version: 2")
    found = call("try", {"files": files})  # type: ignore[operator]
    assert found["report"]["checks"]["fixture"]["passed"] is False
    assert found["report"]["passed"] is False


def test_a_try_says_how_many_items_it_shows() -> None:
    intake, _, call = _answered()
    intake.files["rows"]["rows.jsonl"] = [
        {"trace": f"t{n}", "id": "s", "name": "n", "at": "2026-11-02T09:00:00Z"} for n in range(30)
    ]
    files = {path: data.decode() for path, data in _adapter_files().items()}
    found = call("try", {"files": files, "source": "rows"})  # type: ignore[operator]
    assert (found["items_shown"], found["items_total"]) == (20, 30)


def test_a_proposal_returns_the_report_the_person_reads() -> None:
    _, _, call = _answered()
    files = {path: data.decode() for path, data in _adapter_files().items()}
    call("save", {"files": files})  # type: ignore[operator]
    found = call("propose", {"adapter": "rows@1", "source": "rows"})  # type: ignore[operator]
    assert found["proposed"] is True, found
    assert found["report"]["passed"] is True
    assert found["report"]["checks"]["fixture"] == {"passed": True, "problems": []}
    assert found["report_digest"] == "sha256:report"
