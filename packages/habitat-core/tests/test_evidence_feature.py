"""Step definitions for features/evidence.feature (design note 167: the four records of
evidence, the tally at one grain, the residual test and what a conclusion rests on). The
counts of experiment 9's counterexample are the aggregates of the review of 16 Dec 2026; no
row here is a recorded one."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.evidence import (
    Case,
    Conclusion,
    Evidence,
    EvidenceRow,
    ObservationKey,
    Residual,
    Standing,
    Tally,
    WorkKey,
    learner_view,
    reduce_evidence,
    residual,
    standing,
    tally,
)

scenarios("../features/evidence.feature")

OLD, NEW = "sha256:" + "0" * 64, "sha256:" + "1" * 64
AGENT = "dev"


@dataclass
class Ctx:
    rows: list[EvidenceRow] = field(default_factory=list[EvidenceRow])
    incumbent: dict[str, str] = field(default_factory=dict[str, str])
    before: Evidence | None = None
    other: Evidence | None = None
    tally: Tally | None = None
    residual: Residual | None = None
    conclusions: list[Conclusion] = field(default_factory=list[Conclusion])
    standing: tuple[Standing, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _row(case: str, **given: Any) -> EvidenceRow:
    values: dict[str, Any] = {
        "origin": "source", "part": "learning", "agent": AGENT, "digest": OLD,
        "key": ObservationKey(run=given.pop("run", "survey"), case_id=case,
                              replicate=given.pop("replicate", 0)),
        "work": WorkKey(environment="commerce", department="airline",
                        family=given.pop("family", case)),
    }  # fmt: skip
    return EvidenceRow.model_validate({**values, **given})


def _reduced(ctx: Ctx) -> Evidence:
    return reduce_evidence(ctx.rows, incumbent=ctx.incumbent)


def _of(name: str) -> Any:
    return lambda case: name in case.symptoms


# --- The rows ------------------------------------------------------------------------------------


@given(parsers.parse('{a:d} independent failures for "A" and {b:d} for "B" in the source'))
def two_classes(ctx: Ctx, a: int, b: int) -> None:
    for name, count in (("A", a), ("B", b)):
        ctx.rows += [
            _row(f"{name}-{n}", outcome="fail", symptoms=(name,)) for n in range(1, count + 1)
        ]
    ctx.before = _reduced(ctx)


@when(parsers.parse('a prior experiment replays one "{name}" failure {times:d} times'))
def replayed(ctx: Ctx, name: str, times: int) -> None:
    ctx.rows += [
        _row(f"{name}-1", origin="experiment", run="exp-7", replicate=n, outcome="fail",
             symptoms=(name,), experiment="7", purpose="held_out", arm="unchanged")
        for n in range(1, times + 1)
    ]  # fmt: skip


@given(
    parsers.parse("a source of {learning:d} learning cases and {held:d} held-out cases that failed")
)
def with_held_out(ctx: Ctx, learning: int, held: int) -> None:
    ctx.rows += [_row(f"l{n}", outcome="pass") for n in range(learning)]
    ctx.rows += [_row(f"h{n}", outcome="fail", part="held_out") for n in range(held)]


@given(parsers.parse("a source of {learning:d} learning cases and {sealed:d} sealed case"))
def with_sealed(ctx: Ctx, learning: int, sealed: int) -> None:
    ctx.rows += [_row(f"l{n}", outcome="pass") for n in range(learning)]
    ctx.rows += [_row(f"s{n}", outcome="fail", part="sealed") for n in range(sealed)]


@given(
    parsers.parse(
        'the local case "{case}" in the runs "{one}" and "{two}", graded "{outcome}" in '
        '"{one_again}" only'
    )
)
def reused_case(ctx: Ctx, case: str, one: str, two: str, outcome: str, one_again: str) -> None:
    assert one == one_again
    ctx.rows += [_row(case, run=one, outcome=outcome), _row(case, run=two)]


@given(parsers.parse('one observation delivered with the outcomes "{first}" then "{second}"'))
def conflicting(ctx: Ctx, first: str, second: str) -> None:
    ctx.rows += [_row("c1", outcome=first), _row("c1", outcome=second)]


@given("the rows of experiment 9's counterexample")
def counterexample(ctx: Ctx) -> None:
    survey(ctx, 6, 11)
    other_agent(ctx, "kai", 13)
    fresh(ctx, 0, 7, 11)
    replayed(ctx, "transfer", 100)
    ctx.rows += [
        _row(f"held-{n}", part="held_out", origin="experiment", run="exp-9", outcome="fail",
             experiment="9", purpose="held_out", arm="changed", look=1, candidate="c9")
        for n in range(3)
    ]  # fmt: skip
    ctx.before = _reduced(ctx)


@given(parsers.parse("the prior learning survey had {transfers:d} transfers in {cases:d} cases"))
@given(parsers.parse("a survey with the symptom in {transfers:d} of {cases:d} cases"))
def survey(ctx: Ctx, transfers: int, cases: int) -> None:
    ctx.rows += [
        _row(f"transfer-{n}" if n <= transfers else f"task-{n}",
             outcome="fail" if n <= transfers + 2 else "pass",
             symptoms=("transfer",) if n <= transfers else (),
             failure="handoff" if n <= transfers else "")
        for n in range(1, cases + 1)
    ]  # fmt: skip
    ctx.incumbent[AGENT] = OLD
    ctx.before = _reduced(ctx)


@given(
    parsers.parse(
        'another agent "{agent}" was observed {plays:d} times on its unchanged configuration'
    )
)
def other_agent(ctx: Ctx, agent: str, plays: int) -> None:
    ctx.rows += [
        _row(f"{agent}-{n}", origin="observation", run="observe-1", agent=agent, outcome="pass",
             batch=1)
        for n in range(plays)
    ]  # fmt: skip
    ctx.incumbent[agent] = OLD


KINDS = ("wrong_write",) * 5 + ("missing_write", "communication")


@given(
    parsers.parse(
        "the changed agent has {transfers:d} transfers and {failures:d} failures in "
        "{cases:d} fresh cases"
    )
)
def fresh(ctx: Ctx, transfers: int, failures: int, cases: int) -> None:
    assert transfers == 0
    assert failures == len(KINDS)
    ctx.rows += [
        _row(f"task-{n}", origin="observation", run="observe-2", digest=NEW, batch=2,
             outcome="fail" if n <= failures else "pass",
             failure=KINDS[n - 1] if n <= failures else "")
        for n in range(1, cases + 1)
    ]  # fmt: skip
    ctx.incumbent[AGENT] = NEW


@given(parsers.parse('current observations that are "{now}"'))
def observed(ctx: Ctx, now: str) -> None:
    if now == "none":
        ctx.rows.clear()
        ctx.rows.append(_row("held", part="held_out", outcome="fail", symptoms=("transfer",)))
        return
    if now == "of the old digest":
        ctx.incumbent[AGENT] = NEW
        return
    ctx.incumbent[AGENT] = NEW
    symptoms = ("transfer",) if now == "showing it once" else ()
    ctx.rows += [
        _row("task-1", origin="observation", run="observe-2", digest=NEW, batch=2,
             outcome="fail", symptoms=symptoms, failure="wrong_write"),
        _row("task-2", origin="observation", run="observe-2", digest=NEW, batch=2,
             outcome="pass"),
    ]  # fmt: skip


@given(parsers.parse('held-out groups "{one}", "{two}" and "{three}"'))
def groups(ctx: Ctx, one: str, two: str, three: str) -> None:
    ctx.rows += [_row(name, part="held_out", outcome="fail") for name in (one, two, three)]


@given(
    parsers.parse(
        '"{group}" was used by experiment "{experiment}" for "{purpose}" at look {look:d}'
    )
)
def used(ctx: Ctx, group: str, experiment: str, purpose: str, look: int) -> None:
    ctx.rows.append(
        _row(group, part="held_out", origin="experiment", run=f"exp-{experiment}",
             outcome="fail", experiment=experiment, purpose=purpose, look=look,
             arm="changed", candidate="c")
    )  # fmt: skip


@given(parsers.parse('a conclusion that rests on a snapshot and on the digest "{digest}"'))
def conclusion(ctx: Ctx, digest: str) -> None:
    ctx.conclusions.append(
        Conclusion(kind="diagnosis", about="transfer", snapshot="s1", digests=(digest,))
    )


@given(
    parsers.parse(
        'a source window of {one:d} cases on process version "{v1}" and {two:d} on '
        '"{v2}", {f1:d} and {f2:d} failed'
    )
)
def window(ctx: Ctx, one: int, v1: str, two: int, v2: str, f1: int, f2: int) -> None:
    for version, cases, failed in ((v1, one, f1), (v2, two, f2)):
        ctx.rows += [
            _row(f"{version}-{n}", process_version=version,
                 outcome="fail" if n < failed else "pass")
            for n in range(cases)
        ]  # fmt: skip


# --- What is done --------------------------------------------------------------------------------


@when(parsers.parse('control counts the class of the case "{case}" on the source snapshot'))
def counted(ctx: Ctx, case: str) -> None:
    ctx.tally = tally(_reduced(ctx).source.select(lambda c: c.key.case_id == case))


@when("every row is delivered twice and in reverse order")
def doubled(ctx: Ctx) -> None:
    ctx.other = reduce_evidence([*reversed(ctx.rows), *ctx.rows], incumbent=ctx.incumbent)


@when("the first half is reduced and then all rows")
def resumed(ctx: Ctx) -> None:
    reduce_evidence(ctx.rows[: len(ctx.rows) // 2], incumbent=ctx.incumbent)
    half = ctx.rows[: len(ctx.rows) // 2]
    ctx.other = reduce_evidence([*half, *ctx.rows], incumbent=ctx.incumbent)


@when(parsers.parse('the residual of the symptom "{symptom}" is read for the agent'))
def read_residual(ctx: Ctx, symptom: str) -> None:
    ctx.residual = residual(_reduced(ctx), AGENT, symptom)


@when("the snapshot is replaced")
def replaced(ctx: Ctx) -> None:
    ctx.standing = standing(ctx.conclusions, "s2", {"d1", "d2"})


@when(parsers.parse('the digest "{digest}" is no longer in effect'))
def digest_gone(ctx: Ctx, digest: str) -> None:
    ctx.standing = standing(ctx.conclusions, "s1", {"d1", "d2"} - {digest})


# --- What holds ----------------------------------------------------------------------------------


@then(parsers.parse('"{name}" ranks first on the source snapshot'))
def ranks_first(ctx: Ctx, name: str) -> None:
    source = _reduced(ctx).source
    ranked = sorted((source.demand(n, _of(n)) for n in ("A", "B")), key=lambda d: -d.per_1000)
    assert ranked[0].name == name
    assert [d.tally.failed for d in ranked] == [8, 6]


@then("the source snapshot is the same as before the replays")
def snapshot_same(ctx: Ctx) -> None:
    assert ctx.before is not None
    assert _reduced(ctx).source == ctx.before.source


@then(parsers.parse('the history holds {a:d} replicates of "A" and {b:d} of "B"'))
def history_holds(ctx: Ctx, a: int, b: int) -> None:
    history = _reduced(ctx).history
    assert history.reproducibility(lambda w: w.family.startswith("A"))[1] == a
    assert history.reproducibility(lambda w: w.family.startswith("B"))[1] == b


@then(parsers.parse("the learner view lists {cases:d} cases and no held-out case"))
def view_lists(ctx: Ctx, cases: int) -> None:
    view = learner_view(_reduced(ctx))
    assert len(view.cases) == cases
    assert all(case.part == "learning" for case in view.cases)
    assert "h0" not in view.model_dump_json()


@then(parsers.parse("the learner view counts {held:d} held-out cases"))
def view_counts(ctx: Ctx, held: int) -> None:
    assert learner_view(_reduced(ctx)).held_out == held


@then(parsers.parse("the source snapshot holds {cases:d} cases"))
def holds_cases(ctx: Ctx, cases: int) -> None:
    found = _reduced(ctx)
    assert len(found.source.cases) == cases
    assert "s0" not in found.model_dump_json()


@then(parsers.parse("{count:d} sealed row is counted as refused"))
def sealed_refused(ctx: Ctx, count: int) -> None:
    assert _reduced(ctx).sealed_refused == count


@then(
    parsers.parse(
        "the tally reads selected {selected:d}, passed {passed:d}, failed {failed:d}, "
        "unknown {unknown:d} and conflicting {conflicting:d}"
    )
)
def tally_reads(
    ctx: Ctx, selected: int, passed: int, failed: int, unknown: int, conflicting: int
) -> None:
    assert ctx.tally == Tally(
        selected=selected, passed=passed, failed=failed, unknown=unknown,
        conflicting=conflicting,
    )  # fmt: skip


@then("the four records are the same")
def records_same(ctx: Ctx) -> None:
    assert ctx.before is not None
    assert ctx.other == ctx.before


@then(parsers.parse("the source snapshot holds {cases:d} cases of {work:d} work keys"))
def cases_of_work(ctx: Ctx, cases: int, work: int) -> None:
    source = _reduced(ctx).source
    assert (len(source.cases), len(source.work)) == (cases, work)


@then(parsers.parse('it is labelled a "{sampling}" with equal weights'))
def labelled(ctx: Ctx, sampling: str) -> None:
    source = _reduced(ctx).source
    assert source.sampling == sampling
    assert source.equal_weights


@then(parsers.parse('it reads "{reading}" with {b:d} of {bn:d} before and {n:d} of {nn:d} now'))
def reads_with(ctx: Ctx, reading: str, b: int, bn: int, n: int, nn: int) -> None:
    assert ctx.residual is not None
    assert (ctx.residual.reading, ctx.residual.before, ctx.residual.now) == (
        reading, (b, bn), (n, nn),
    )  # fmt: skip


@then(parsers.parse('it reads "{reading}"'))
def reads(ctx: Ctx, reading: str) -> None:
    assert ctx.residual is not None
    assert ctx.residual.reading == reading


@then(parsers.parse('it names the residual failure kinds "{kinds}"'))
def names_kinds(ctx: Ctx, kinds: str) -> None:
    assert ctx.residual is not None
    assert ctx.residual.kinds_text == kinds
    assert ctx.residual.failed_now == 7


@then("the previous survey is still readable as the baseline")
def baseline_readable(ctx: Ctx) -> None:
    assert ctx.before is not None
    assert _reduced(ctx).source == ctx.before.source
    showing: list[Case] = [c for c in ctx.before.source.cases if "transfer" in c.symptoms]
    assert len(showing) == 6


@then("the old survey's plays are counted stale for the agent")
def stale_counted(ctx: Ctx) -> None:
    assert _reduced(ctx).current.of(AGENT).stale == 11


@then(
    parsers.parse('the current observations of "{agent}" hold {plays:d} plays and {stale:d} stale')
)
def current_of(ctx: Ctx, agent: str, plays: int, stale: int) -> None:
    now = _reduced(ctx).current.of(agent)
    assert (len(now.plays), now.stale) == (plays, stale)


@then(
    parsers.parse(
        'the reproducibility of "{name}" rests on {replicates:d} replicates of {cases:d} case'
    )
)
def rests_on(ctx: Ctx, name: str, replicates: int, cases: int) -> None:
    found = _reduced(ctx).history.reproducibility(lambda w: w.family.startswith(name))
    assert found == (cases, replicates, replicates)


@then(parsers.parse('the reproducibility of "{name}" rests on {replicates:d} replicates'))
def rests_on_none(ctx: Ctx, name: str, replicates: int) -> None:
    assert _reduced(ctx).history.reproducibility(lambda w: w.family.startswith(name))[1] == 0
    assert replicates == 0


@then(parsers.parse('the fresh groups are "{names}"'))
def fresh_groups(ctx: Ctx, names: str) -> None:
    assert ", ".join(_reduced(ctx).evaluation.fresh) == names


@then(parsers.parse('"{group}" counts {uses:d} uses and {looks:d} looks'))
def group_counts(ctx: Ctx, group: str, uses: int, looks: int) -> None:
    found = _reduced(ctx).evaluation.of(group)
    assert (len(found.uses), found.looks) == (uses, looks)


@then(parsers.parse('the conclusion is invalidated, saying "{why}"'))
def invalidated(ctx: Ctx, why: str) -> None:
    assert [(s.stands, s.why) for s in ctx.standing] == [(False, why)]


@then("the conclusion is still listed")
def still_listed(ctx: Ctx) -> None:
    assert [s.conclusion for s in ctx.standing] == ctx.conclusions


@then(parsers.parse("{gone:d} conclusion is invalidated and {stands:d} stands"))
def some_stand(ctx: Ctx, gone: int, stands: int) -> None:
    assert sum(1 for s in ctx.standing if not s.stands) == gone
    assert sum(1 for s in ctx.standing if s.stands) == stands


@then("the snapshot reports mixed versions")
def mixed(ctx: Ctx) -> None:
    assert _reduced(ctx).source.mixed_versions


@then(parsers.parse('it gives "{v1}" {f1:d} failed of {n1:d} and "{v2}" {f2:d} failed of {n2:d}'))
def per_version(ctx: Ctx, v1: str, f1: int, n1: int, v2: str, f2: int, n2: int) -> None:
    found = {v.version: (v.failed, v.cases) for v in _reduced(ctx).source.versions}
    assert found == {v1: (f1, n1), v2: (f2, n2)}
