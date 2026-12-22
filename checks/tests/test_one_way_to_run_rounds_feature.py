"""Step definitions for features/one_way_to_run_rounds.feature (design note 121). The README,
the apps' READMEs and the web app's sources are read as text; design notes record history and
are left alone."""

import re
from pathlib import Path

import pytest
from pytest_bdd import scenarios, then, when

scenarios("one_way_to_run_rounds.feature")

REMOVED = ("habitat improve", "make improve-", "make autopilot", "jobs submit improve")
WEB_SOURCES = (".ts", ".tsx", ".js", ".jsx", ".md", ".mdx")


class Read:
    def __init__(self) -> None:
        self.files: dict[str, str] = {}


@pytest.fixture
def read() -> Read:
    return Read()


def documents(repo: Path) -> dict[str, str]:
    paths = [
        repo / "README.md",
        *sorted((repo / "apps").glob("*/README.md")),
        *sorted(
            p for p in (repo / "web" / "src").rglob("*") if p.is_file() and p.suffix in WEB_SOURCES
        ),
    ]
    return {str(p.relative_to(repo)): p.read_text(encoding="utf-8") for p in paths}


@when("the README, every app's README and the web app's sources are read")
def read_documents(read: Read, repo: Path) -> None:
    read.files = documents(repo)


@then('none mentions "habitat improve", "make improve-", "make autopilot" or "jobs submit improve"')
def none_mentions(read: Read) -> None:
    found = [
        f"{name}: {phrase}"
        for name, text in read.files.items()
        for phrase in REMOVED
        if phrase in text
    ]
    assert found == [], found


@then("the design notes, which record history, are not checked")
def history_left_alone(read: Read) -> None:
    assert not any(name.startswith("docs/") for name in read.files)
    assert "README.md" in read.files


@when("the README is read")
def read_readme(read: Read, repo: Path) -> None:
    read.files = {"README.md": (repo / "README.md").read_text(encoding="utf-8")}


@then('its table of what to run names "habitat experiment" for running rounds on any layer')
def names_experiment(read: Read) -> None:
    rows = [
        line
        for line in read.files["README.md"].splitlines()
        if line.startswith("|") and re.search(r"\brounds?\b", line, re.IGNORECASE)
    ]
    assert any("habitat experiment" in row for row in rows), rows
