"""Plugins: the artefact, its check, a plugin candidate's profile, suite reports and the plugin
registry folded from a run's log (design notes 051 to 053, 108). Pure.

A plugin is one Python module behind the protocol, content-addressed like every artefact.
Version 1 has two hooks on tool calls; version 2 (note 108) carries a kind from a closed grammar
and a manifest. Its source is checked by `plugin_rules` before any of it runs; its suite's
report becomes `PluginTested` (the system's), a version 2 candidate's climb up the testing
ladder `PluginRungs` (note 109); a person's `PluginApproved` clears it for any profile, a
passing test (and, when it climbed, a passing ladder) only for a quarantined round.
"""

from collections.abc import Iterator, Mapping
from typing import Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from . import plugin_rules
from .artefacts import artifact_id
from .canonical import canonical_json
from .domain import Value
from .events import (
    Actor,
    ArtefactRegistered,
    Log,
    PluginApproved,
    PluginProposed,
    PluginRungs,
    PluginTested,
)
from .harness import MIDDLEWARE, HarnessProfile, PluginName
from .plugin_kinds import Manifest, manifest_problems
from .problems import Problem

PLUGIN_KIND = "plugin"
HookName = Literal["on_call", "on_result", "on_reply", "before_model", "tools", "run"]
Protocol = Literal["habitat.plugin/1", "habitat.plugin/2"]
V1_HOOKS: frozenset[str] = frozenset({"on_call", "on_result"})
Standing = Literal["proposed", "failed", "tested", "approved"]
TestOutcome = Literal["passed", "failed", "refused", "error", "timeout", "violation"]
# What `PluginTested` keeps of a report's failing cases.
FAILURES_KEPT = 20
FAILURE_TEXT = 200


class Plugin(Value):
    """One module's source behind the protocol, run by the sandbox worker's `plugin` entry
    point; `hooks` is the set of hooks it defines. Version 2 (note 108) carries a manifest,
    omitted for version 1, so every version 1 artefact keeps its id."""

    name: PluginName
    protocol: Protocol = "habitat.plugin/1"
    entrypoint: Literal["plugin"] = "plugin"
    hooks: tuple[HookName, ...] = Field(min_length=1)
    source: str = Field(min_length=1, max_length=plugin_rules.SOURCE_LIMIT)
    manifest: Manifest | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator("hooks", mode="after")
    @classmethod
    def _as_set(cls, value: tuple[HookName, ...]) -> tuple[HookName, ...]:
        return tuple(sorted(set(value)))

    @model_validator(mode="after")
    def _versioned(self) -> "Plugin":
        if self.protocol == plugin_rules.PROTOCOL:
            if self.manifest is not None:
                raise ValueError("a version 1 plugin carries no manifest")
            if not set(self.hooks) <= V1_HOOKS:
                raise ValueError("a version 1 plugin's hooks are on_call and on_result")
        elif self.manifest is None:
            raise ValueError("a version 2 plugin carries a manifest (design note 108)")
        return self

    @property
    def version(self) -> int:
        return 2 if self.protocol == plugin_rules.PROTOCOL_V2 else 1


def plugin_content(plugin: Plugin) -> str:
    return canonical_json(plugin.model_dump(mode="json"))


def plugin_id(plugin: Plugin) -> str:
    return artifact_id(PLUGIN_KIND, 0, plugin_content(plugin))


def short(artefact: str) -> str:
    return artefact.removeprefix("sha256:")[:12]


def source_problems(
    plugin: Plugin, department_tools: frozenset[str] | None = None
) -> tuple[Problem, ...]:
    """Why this plugin may not run (B051.1, B108.1, B108.2); empty when it may. Nothing runs:
    the source is parsed and walked, and a version 2 plugin's manifest checked against its
    kind."""
    check = plugin_rules.source_problems_v2 if plugin.version == 2 else plugin_rules.source_problems
    found = tuple(
        Problem(code=str(p["rule"]), message=str(p["message"]), line=int(p["line"]))
        for p in check(plugin.source, plugin.hooks)
    )
    manifest = (
        tuple(
            Problem(code="manifest", message=text)
            for text in manifest_problems(plugin.manifest, plugin.hooks, department_tools)
        )
        if plugin.manifest is not None
        else ()
    )
    return (*found, *manifest)


def plugin_from_source(
    name: str, source: str, manifest: Manifest | None = None
) -> Plugin | Problem:
    """A plugin artefact from a module's text, its hooks read from its top-level functions;
    with a manifest, a version 2 plugin (note 108)."""
    v2 = manifest is not None
    hooks = plugin_rules.declared_hooks_v2(source) if v2 else plugin_rules.declared_hooks(source)
    try:
        return Plugin.model_validate(
            {
                "name": name,
                "hooks": hooks,
                "source": source,
                **(
                    {
                        "protocol": plugin_rules.PROTOCOL_V2,
                        "manifest": manifest.model_dump(mode="json"),
                    }
                    if manifest is not None
                    else {}
                ),
            }
        )
    except ValidationError as error:
        details = "; ".join(
            f"{'.'.join(str(p) for p in item['loc']) or 'plugin'}: {item['msg']}"
            for item in error.errors(include_input=False, include_url=False)
        )
        return Problem(code="invalid_plugin", message=f"not a plugin: {details}")


def plugin_profile(active: HarnessProfile, name: str, artefact: str) -> HarnessProfile:
    """The agent's profile with this plugin named in it. A plugin replaces the built-in
    middleware of its name (note 051), so a port and its original never both run."""
    settings = active.settings
    middleware = tuple(m for m in settings.middleware if m != name or m not in MIDDLEWARE)
    plugins = {**settings.plugins, name: artefact}
    return active.model_copy(
        update={
            "settings": settings.model_copy(update={"middleware": middleware, "plugins": plugins})
        }
    )


# --- Suite reports (note 052) ----------------------------------------------------------------


class SuiteCase(Value):
    name: str
    kind: Literal["scenario", "property"]
    passed: bool
    detail: str = ""


class SuiteReport(Value):
    """What the sandbox's suite runner answers: the suite it ran and how every case went."""

    suite: str = ""
    outcome: TestOutcome
    passed: bool
    cases: tuple[SuiteCase, ...] = ()
    problems: tuple[str, ...] = ()
    seconds: float = Field(default=0.0, ge=0)
    error: str = ""


def failures_of(report: SuiteReport) -> tuple[str, ...]:
    """The failing cases as `PluginTested` keeps them: at most 20, each at most 200 chars."""
    failing = (
        f"{case.name}: {case.detail}" if case.detail else case.name
        for case in report.cases
        if not case.passed
    )
    kept = tuple(text[:FAILURE_TEXT] for text in failing)
    if not kept and report.error:
        kept = (report.error[:FAILURE_TEXT],)
    return kept[:FAILURES_KEPT]


def plugin_tested(
    plugin: Plugin, report: SuiteReport, runtime: str, round_id: str | None = None
) -> PluginTested:
    return PluginTested(
        plugin=plugin.name,
        candidate=plugin_id(plugin),
        passed=report.passed and report.outcome == "passed",
        outcome=report.outcome,
        suite=report.suite,
        cases=len(report.cases),
        failed=sum(1 for case in report.cases if not case.passed),
        failures=failures_of(report),
        problems=tuple(p[:FAILURE_TEXT] for p in report.problems[:FAILURES_KEPT]),
        runtime=runtime,
        seconds=report.seconds,
        round=round_id,
    )


# --- The plugin registry (note 053) ----------------------------------------------------------


class PluginTestRow(Value):
    seq: int
    passed: bool
    outcome: TestOutcome
    suite: str
    cases: int
    failed: int
    failures: tuple[str, ...]
    problems: tuple[str, ...]
    runtime: str
    seconds: float
    round: str | None = None


class ApprovalRow(Value):
    seq: int
    actor: Actor
    test: int
    reason: str


class PluginRow(Value):
    """One plugin artefact: where it came from, every test of it, its latest climb up the
    testing ladder (none when it never climbed), and its approval."""

    name: str
    candidate: str
    parent: str | None
    improver: str
    round: str
    agent: str | None
    seq: int
    tests: tuple[PluginTestRow, ...]
    approval: ApprovalRow | None
    standing: Standing
    ladder: bool | None = None


class PluginRegistry(Value):
    plugins: tuple[PluginRow, ...]


def _standing(
    tests: list[PluginTestRow], approval: ApprovalRow | None, ladder: bool | None = None
) -> Standing:
    """A person's approval first; then a failed climb up the ladder fails it (note 109); then
    its latest test. A passed climb with no test recorded stands tested: its suite rung was
    skipped because no people's suite names the plugin (B138.29)."""
    if approval is not None:
        return "approved"
    if ladder is False:
        return "failed"
    if not tests:
        return "tested" if ladder else "proposed"
    return "tested" if tests[-1].passed else "failed"


def plugin_registry(log: Log) -> PluginRegistry:
    """Every plugin artefact a plugin event names, in order of registration."""
    registered: dict[str, tuple[int, tuple[str, ...]]] = {}
    names: dict[str, str] = {}
    proposals: dict[str, PluginProposed] = {}
    tests: dict[str, list[PluginTestRow]] = {}
    approvals: dict[str, ApprovalRow] = {}
    ladders: dict[str, bool] = {}
    for envelope in log:
        match envelope.payload:
            case ArtefactRegistered(artefact_id=artefact, kind=kind, parents=parents) if (
                kind == PLUGIN_KIND
            ):
                registered.setdefault(artefact, (envelope.seq, parents))
            case PluginProposed() as p:
                proposals[p.candidate] = p
                names.setdefault(p.candidate, p.plugin)
            case PluginTested() as p:
                names.setdefault(p.candidate, p.plugin)
                tests.setdefault(p.candidate, []).append(
                    PluginTestRow(
                        seq=envelope.seq,
                        passed=p.passed,
                        outcome=p.outcome,
                        suite=p.suite,
                        cases=p.cases,
                        failed=p.failed,
                        failures=p.failures,
                        problems=p.problems,
                        runtime=p.runtime,
                        seconds=p.seconds,
                        round=p.round,
                    )
                )
            case PluginRungs() as p:
                names.setdefault(p.candidate, p.plugin)
                ladders[p.candidate] = p.passed
            case PluginApproved() as p:
                names.setdefault(p.candidate, p.plugin)
                approvals.setdefault(
                    p.candidate,
                    ApprovalRow(
                        seq=envelope.seq, actor=envelope.actor, test=p.test, reason=p.reason
                    ),
                )
            case _:
                pass
    rows: list[PluginRow] = []
    for artefact, (seq, parents) in sorted(registered.items(), key=lambda item: item[1][0]):
        if artefact not in names:
            continue
        proposal = proposals.get(artefact)
        mine = tests.get(artefact, [])
        approval = approvals.get(artefact)
        rows.append(
            PluginRow(
                name=names[artefact],
                candidate=artefact,
                parent=proposal.parent if proposal else (parents[0] if parents else None),
                improver=proposal.improver if proposal else "",
                round=proposal.round if proposal else "",
                agent=proposal.agent if proposal else None,
                seq=seq,
                tests=tuple(mine),
                approval=approval,
                standing=_standing(mine, approval, ladders.get(artefact)),
                ladder=ladders.get(artefact),
            )
        )
    return PluginRegistry(plugins=tuple(rows))


def standings(found: PluginRegistry) -> dict[str, Standing]:
    return {row.candidate: row.standing for row in found.plugins}


def plugin_row(found: PluginRegistry, artefact: str) -> PluginRow | None:
    return next((row for row in found.plugins if row.candidate == artefact), None)


def latest_passing_test(row: PluginRow) -> PluginTestRow | None:
    return next((test for test in reversed(row.tests) if test.passed), None)


def plugin_clearance_problems(
    candidate: Mapping[str, str],
    incumbent: Mapping[str, str],
    found: Mapping[str, Standing],
    *,
    quarantined: bool = False,
) -> tuple[str, ...]:
    """Why a profile may not name the plugins it adds over its incumbent's (note 053): outside
    a quarantined round a person must have approved each; inside one, a passing test of its
    suite is enough. A plugin the incumbent already names is not re-checked."""

    def problems() -> Iterator[str]:
        for name, artefact in sorted(candidate.items()):
            if incumbent.get(name) == artefact:
                continue
            standing = found.get(artefact)
            if standing == "approved" or (quarantined and standing == "tested"):
                continue
            if quarantined:
                yield (
                    f"the plugin {name} ({short(artefact)}) has not passed its suite, or "
                    "failed the ladder, in this run"
                )
            else:
                yield f"the plugin {name} ({short(artefact)}) is not approved by a person"

    return tuple(problems())
