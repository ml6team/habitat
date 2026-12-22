"""Writes one recorded response per endpoint of design note 150 §6 from the workbench's
fixture, validated against the response models as it is written (B150.43).

    uv run --project apps/control python web/tests/fixtures/workbench/make_responses.py

Step 0 of the overnight build: these are hand-made from the fixture by the rules of note 150,
for the pages to be built against before control's projections exist. After the join they are
regenerated from the real projections. `verification.json` is synthetic: no recorded run has
a verification map, so its rows are made from the commerce demo's policy to show the shape.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import yaml
from habitat_control.core.workbench import types as t
from habitat_control.shell.export import load_export
from habitat_core.events import (
    AgentLoopFinished,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    JourneyStarted,
    LabStepStarted,
    Log,
    RunStarted,
    ScenariosRan,
    ScreenRan,
)
from habitat_core.record import episode_keys
from habitat_core.trace_record import speaker_of, turns

HERE = Path(__file__).parent
OUT = HERE / "responses"
REPO = HERE.parents[3]
POLICY = REPO / "examples" / "commerce-demo" / "constitution" / "verification.yaml"
EPISODE = "processes-after-3-0-shopping_trip-117d05-1"
WHAT: dict[str, t.What] = {
    "models": "model",
    "model": "model",
    "prompt": "instructions",
    "context": "instructions",
    "harness": "tools",
    "environment": "process",
}
WORDS = {"model": "a new model", "instructions": "new instructions", "tools": "new tools"}


def outcome_of(grade: str, handed: bool = False) -> t.Outcome:
    if handed:
        return "to_person"
    return "right" if grade == "pass" else "wrong" if grade == "fail" else "not_verified"


def title_of(process: str) -> str:
    return process.replace("_", " ").capitalize()


class Run:
    def __init__(self, name: str, log: Log) -> None:
        self.name = name
        self.log = log
        self.keys = {k.episode: k for k in episode_keys(log)}
        self.handed = {
            e.payload.episode_id
            for e in log
            if isinstance(e.payload, EpisodeCompleted) and e.payload.handed_off
        }
        self.graded = {e.payload.episode_id: e for e in log if isinstance(e.payload, EpisodeGraded)}
        self.numbers: dict[str, int] = {}
        for key in self.keys.values():
            self.numbers.setdefault(key.case, len(self.numbers) + 1)


def main() -> None:
    loaded = load_export(HERE / "experiment")
    stores = loaded.stores
    experiment = loaded.manifest.experiment or ""
    rows = [r for r in stores.runs.experiments() if r.experiment == experiment]
    runs: dict[str, Run] = {}
    for row in rows:
        store = stores.runs.log(row.run)
        assert store is not None
        runs[row.run] = Run(row.run, store.read())
    baseline = next(r.run for r in rows if r.part == "baseline")
    loops = [r for r in rows if r.part == "loop"]
    started = next(e.payload for e in runs[baseline].log if isinstance(e.payload, RunStarted))
    names = {a.id: a.name for a in started.agents}
    policy = yaml.safe_load(POLICY.read_text(encoding="utf-8"))["departments"]

    def marks(journeys: object, fresh: bool = False) -> t.Marks:
        cases = []
        for journey in journeys:  # type: ignore[attr-defined]
            steps = []
            for visit in journey.visits:
                steps.append(outcome_of(visit.outcome, visit.episode in runs[visit.run].handed))
            first = journey.visits[0]
            cases.append(
                t.CaseMarks(
                    run=first.run,
                    case=runs[first.run].keys[first.episode].case,
                    outcome=outcome_of(journey.outcome),
                    steps=tuple(steps),
                )
            )
        flat = [s for c in cases for s in c.steps]
        return t.Marks(
            tally=t.Tally(
                right=flat.count("right"),
                of=len(flat),
                cases_right=sum(c.outcome == "right" for c in cases),
                cases=len(cases),
            ),
            fresh=fresh,
            cases=tuple(cases),
        )

    def scenarios(run: str, purpose: str) -> ScenariosRan | None:
        found = [
            e.payload
            for e in runs[run].log
            if isinstance(e.payload, ScenariosRan) and e.payload.purpose == purpose
        ]
        return found[-1] if found else None

    loop_rows: list[t.LoopRow] = []
    chart: list[t.ChartPoint] = []
    first_start = scenarios(loops[0].run, "start")
    assert first_start is not None
    baseline_marks = marks(first_start.journeys)
    chart.append(t.ChartPoint(label="baseline", tally=baseline_marks.tally))
    now = baseline_marks
    adopted_total = 0
    for row in loops:
        log = runs[row.run].log
        end = next(e.payload for e in log if isinstance(e.payload, AgentLoopFinished))
        layers = {
            e.payload.step: e.payload.layer for e in log if isinstance(e.payload, LabStepStarted)
        }
        changes = []
        for step in end.steps:
            what = WHAT.get(str(layers.get(step)))
            if what is None:
                continue
            outcome: t.ChangeOutcome = (
                "withdrawn"
                if step in end.withdrawn
                else "adopted"
                if step in end.adopted
                else "not_adopted"
            )
            sentence = f"{WORDS.get(what, 'a change to the process')} for {names[end.agent]}"
            changes.append(
                t.LoopChange(step=step, what=what, sentence=sentence.capitalize(), outcome=outcome)
            )
        screens = [e.payload for e in log if isinstance(e.payload, ScreenRan)]
        reason = None
        if screens:
            answers = screens[-1].answers
            reason = t.LoopReason(
                asks=sum(a.asks for a in answers),
                right_before=sum(a.start_right for a in answers),
                right_after=sum(a.candidate_right for a in answers),
            )
        start, after = scenarios(row.run, "start"), scenarios(row.run, "after")
        assert start is not None
        adopted = not end.nothing_adopted
        old = marks(start.journeys)
        new = marks(after.journeys) if after is not None else None
        if new is not None:
            now = new
        adopted_total += len(end.adopted)
        loop_rows.append(
            t.LoopRow(
                loop=row.position,
                run=row.run,
                agent=end.agent,
                agent_name=names[end.agent],
                department=end.store,
                changes=tuple(changes),
                verdict="adopted" if adopted else "no_better",
                adopted_by=end.adopted_by,
                reason=reason,
                disagrees=adopted and new is not None and new.tally.right <= old.tally.right,
                old_way=old if adopted and new is not None else None,
                new_way=new if adopted else None,
                as_found=None if adopted else old,
            )
        )
        chart.append(
            t.ChartPoint(label=str(row.position), tally=(new or old).tally, adopted=adopted)
        )
    processes = tuple(
        title_of(e.payload.template)
        for e in runs[baseline].log
        if isinstance(e.payload, JourneyStarted)
    )
    view = t.ExperimentView(
        experiment=experiment,
        title=experiment,
        honesty=t.Honesty(mode="replay"),
        headline=t.Headline(
            changes_adopted=adopted_total,
            now=now.tally,
            baseline=baseline_marks.tally,
            learned=adopted_total > 0 and now.tally.right > baseline_marks.tally.right,
        ),
        chart=tuple(chart),
        loops=tuple(reversed(loop_rows)),
        baseline=t.BaselineRow(run=baseline, processes=processes, marks=baseline_marks),
    )
    last = max(e.at for run in runs.values() for e in run.log[-1:])
    experiments = t.ExperimentsView(
        default=experiment,
        experiments=(
            t.ExperimentRow(experiment=experiment, title=experiment, loops=len(loops), last=last),
        ),
    )

    # Cases: every case of a run of the processes, addressed by the run that played it.
    def played(run: str) -> tuple[int | None, t.PlayedAs | None, dict[str, str]]:
        row = next(r for r in rows if r.run == run)
        return (
            None if row.part == "baseline" else row.position,
            "baseline" if row.part == "baseline" else "new",
            {},
        )

    def case_row(run: Run, case: str) -> t.CaseListRow | None:
        keys = sorted((k for k in run.keys.values() if k.case == case), key=lambda k: k.step)
        if not keys or keys[0].journey is None or any(k.episode not in run.graded for k in keys):
            return None
        steps = []
        decided = None
        why = ""
        for key in keys:
            grade = run.graded[key.episode].payload
            assert isinstance(grade, EpisodeGraded)
            outcome = outcome_of(grade.outcome, key.episode in run.handed)
            if decided is None and outcome in ("wrong", "to_person"):
                decided = key.step
                failed = [c for c in grade.checks if not c.passed]
                why = failed[0].detail or f"the check {failed[0].name} failed" if failed else ""
            steps.append(
                t.CaseStep(
                    step=key.step,
                    department=key.department,
                    agent=key.agent,
                    outcome=outcome,
                    decided=decided == key.step,
                )
            )
        outcomes = [s.outcome for s in steps]
        overall: t.Outcome = (
            "right"
            if all(o == "right" for o in outcomes)
            else "to_person"
            if "to_person" in outcomes and "wrong" not in outcomes
            else "not_verified"
            if "not_verified" in outcomes and "wrong" not in outcomes
            else "wrong"
        )
        loop, as_, _ = played(run.name)
        process = keys[0].journey.split("~")[0]
        return t.CaseListRow(
            run=run.name,
            case=case,
            number=run.numbers[case],
            title=title_of(process),
            process=process,
            outcome=overall,
            why=why,
            finished_at=run.graded[keys[-1].episode].at,
            loop=loop,
            played_as=as_,
            steps=tuple(steps),
        )

    cases = [
        found
        for run in runs.values()
        for case in dict.fromkeys(k.case for k in run.keys.values())
        if (found := case_row(run, case)) is not None
    ]
    cases.sort(key=lambda c: c.finished_at or datetime.min.replace(tzinfo=UTC), reverse=True)
    page = t.CasesPage(
        counts=t.CaseCounts(
            all=len(cases),
            wrong=sum(c.outcome == "wrong" for c in cases),
            not_verified=sum(c.outcome == "not_verified" for c in cases),
            to_person=sum(c.outcome == "to_person" for c in cases),
        ),
        cases=tuple(cases),
    )

    def tool_of(department: str, tool: str) -> tuple[str | None, bool | None]:
        found = policy.get(department, {}).get("tools", {}).get(tool)
        if found is None:
            return None, None
        return found["title"], found["kind"] != "irreversible_write"

    def lines(run: str, episode: str, department: str) -> tuple[t.ActionLine, ...]:
        grade = runs[run].graded[episode].payload
        assert isinstance(grade, EpisodeGraded)
        archive = stores.archives.read(grade.trajectory)
        if archive is None:
            return ()
        found: list[t.ActionLine] = []
        errors = {
            c.result.call_id: c.result.error for c in archive.record.calls if c.result is not None
        }
        for turn in archive.record.transcript:
            data = turn.model_dump(mode="json")
            if data.get("kind") == "call" and data.get("side") == "agent":
                title, undoable = tool_of(department, data["name"])
                found.append(
                    t.ActionLine(
                        kind="action",
                        text=title or data["name"],
                        tool=data["name"],
                        title=title,
                        arguments=data.get("arguments"),
                        undoable=undoable,
                        failed=bool(errors.get(data.get("id"), False)),
                    )
                )
            elif data.get("kind") == "message" and data.get("content"):
                kind = "sent" if data.get("role") == "agent" else "received"
                found.append(t.ActionLine(kind=kind, text=str(data["content"])))
        return tuple(found)

    # One picked case: the shopping trip after loop 3's adoption, whose second step is the
    # episode with recorded spans; its other way is the same journey in the loop's start.
    picked_run = runs[next(r.run for r in rows if r.position == 3 and r.part == "loop")]
    picked = next(c for c in cases if c.run == picked_run.name and c.process == "shopping_trip")
    counts = stores.traces.counts(picked_run.name, list(picked_run.keys))
    detail_steps = []
    for step in picked.steps:
        key = next(
            k for k in picked_run.keys.values() if k.case == picked.case and k.step == step.step
        )
        detail_steps.append(
            t.CaseDetailStep(
                **step.model_dump(),
                episode=key.episode,
                did=f"{names[key.agent]} handled the {key.department} step",
                recorded=key.episode in counts,
            )
        )
    start = scenarios(picked_run.name, "start")
    assert start is not None
    journey = next(j for j in start.journeys if j.journey.startswith("shopping_trip"))
    decided_step = next((s.step for s in picked.steps if s.decided), None)
    decided = None
    other = None
    if decided_step is not None:
        key = next(
            k for k in picked_run.keys.values() if k.case == picked.case and k.step == decided_step
        )
        decided = t.Decided(
            step=decided_step,
            lines=lines(picked_run.name, key.episode, key.department),
            why=picked.why,
        )
        visit = journey.visits[decided_step]
        other = t.OtherWay(
            run=visit.run,
            case=runs[visit.run].keys[visit.episode].case,
            played_as="old",
            outcome=outcome_of(journey.outcome),
            lines=lines(visit.run, visit.episode, key.department),
        )
    detail = t.CaseDetail(row=picked, steps=tuple(detail_steps), decided=decided, other_way=other)

    def at(nanos: int) -> datetime:
        return datetime.fromtimestamp(nanos / 1e9, tz=UTC)

    calls = stores.traces.calls(picked_run.name, EPISODE, payloads=True)
    department = picked_run.keys[EPISODE].department

    def call_view(call: object) -> t.Call:
        c = call  # type: ignore[assignment]
        title, undoable = tool_of(department, c.tool) if c.kind == "tool" else (None, None)
        return t.Call(
            span=c.span,
            kind=c.kind,
            role=c.role,
            started_at=at(c.started_ns),
            seconds=round((c.ended_ns - c.started_ns) / 1e9, 3),
            failed=c.failed,
            http_status=c.http_status,
            model=c.model,
            input_tokens=c.input_tokens,
            cached_input_tokens=c.cached_input_tokens,
            output_tokens=c.output_tokens,
            reasoning_tokens=c.reasoning_tokens,
            tool=c.tool,
            title=title,
            undoable=undoable,
            sent=c.sent,
            answered=c.answered,
        )

    totals: dict[str, dict[str, float]] = {}
    for call in calls:
        if call.kind != "model":
            continue
        held = totals.setdefault(
            call.role or "", dict.fromkeys(("calls", "i", "c", "o", "r", "s"), 0)
        )
        held["calls"] += 1
        held["i"] += call.input_tokens or 0
        held["c"] += call.cached_input_tokens or 0
        held["o"] += call.output_tokens or 0
        held["r"] += call.reasoning_tokens or 0
        held["s"] += (call.ended_ns - call.started_ns) / 1e9
    session = t.SessionTrace(
        run=picked_run.name,
        episode=EPISODE,
        recorded=True,
        complete=True,
        totals=tuple(
            t.RoleTotals(
                role=role,
                calls=int(h["calls"]),
                input_tokens=int(h["i"]),
                cached_input_tokens=int(h["c"]),
                output_tokens=int(h["o"]),
                reasoning_tokens=int(h["r"]),
                seconds=round(h["s"], 3),
            )
            for role, h in sorted(totals.items())
        ),
        turns=tuple(
            t.TraceTurn(
                turn=turn.turn,
                speaker=turn.speaker,
                agent=turn.agent,
                part=turn.part,
                failed=turn.failed,
                calls=tuple(call_view(c) for c in turn.calls),
            )
            for turn in turns(calls)
        ),
        next_after=str(calls[-1].started_ns),
    )
    sessions = []
    for step in detail_steps:
        assert step.episode is not None
        models, tools = counts.get(step.episode, (0, 0))
        begun = next(
            e
            for e in picked_run.log
            if isinstance(e.payload, EpisodeStarted) and e.payload.episode_id == step.episode
        )
        ended = picked_run.graded[step.episode]
        sessions.append(
            t.TraceSession(
                step=step.step,
                episode=step.episode,
                department=step.department,
                agent=step.agent,
                started_at=begun.at,
                ended_at=ended.at,
                seconds=round((ended.at - begun.at).total_seconds(), 3),
                model_calls=models,
                tool_calls=tools,
                complete=True if models else None,
            )
        )
    case_trace = t.CaseTrace(
        run=picked_run.name, case=picked.case, recorded=bool(counts), sessions=tuple(sessions)
    )

    # An agent: the one the latest loop changed.
    agent = loop_rows[-1].agent
    mine = [c for c in cases if any(s.agent == agent for s in c.steps)]

    def tally(found: list[t.CaseListRow]) -> t.Tally:
        steps = [s for c in found for s in c.steps if s.agent == agent]
        return t.Tally(
            right=sum(s.outcome == "right" for s in steps),
            of=len(steps),
            cases_right=sum(c.outcome == "right" for c in found),
            cases=len(found),
        )

    bars: dict[tuple[str, str | None], int] = {}
    located = 0
    failed_cases = 0
    for row in rows:
        ran = scenarios(row.run, "after") or (
            scenarios(row.run, "start") if row.position == 1 else None
        )
        for journey in ran.journeys if ran is not None else ():
            for visit in journey.visits:
                if visit.agent != agent or visit.outcome != "fail":
                    continue
                failed_cases += 1
                failure = visit.failure
                if failure is None:
                    continue
                located += 1
                key = (failure.turn.kind, failure.turn.tool)
                bars[key] = bars.get(key, 0) + 1
    department = next(
        k.department for r in runs.values() for k in r.keys.values() if k.agent == agent
    )
    changes = [
        t.AgentChange(
            loop=row.loop,
            what=change.what,
            sentence=change.sentence,
            mark="now" if change.outcome == "adopted" else "tried",
        )
        for row in reversed(loop_rows)
        if row.agent == agent
        for change in row.changes
    ]
    changes.append(
        t.AgentChange(what="instructions", sentence="As declared in the workspace", mark="start")
    )
    agent_view = t.AgentDetail(
        agent=agent,
        name=names[agent],
        department=department,
        title=f"Handles the {department} step",
        model=None,
        tools=tuple(
            t.AgentTool(tool=tool, title=found["title"], kind=found["kind"])
            for tool, found in policy.get(department, {}).get("tools", {}).items()
        ),
        headline=t.AgentHeadline(
            last=tally(mine[:20]), baseline=tally([c for c in mine if c.run == baseline])
        ),
        changes=tuple(changes),
        failures=tuple(
            t.FailureBar(
                kind=kind, tool=tool, title=tool_of(department, tool or "")[0], count=count
            )
            for (kind, tool), count in sorted(bars.items(), key=lambda b: -b[1])
        ),
        not_located=failed_cases - located,
        last_cases=tuple(t.AgentCase(run=c.run, case=c.case, outcome=c.outcome) for c in mine[:20]),
        instructions=(
            t.InstructionLine(n=1, text="Verify the customer's identity before any change."),
            t.InstructionLine(
                n=2,
                text="Check every reservation the customer names before you act.",
                new_in_loop=1,
            ),
        ),
    )
    tools_view = t.ToolsView(
        departments=tuple(
            t.DepartmentTools(
                department=name,
                tools=tuple(
                    t.ToolRow(tool=tool, title=found["title"], kind=found["kind"])
                    for tool, found in held.get("tools", {}).items()
                ),
            )
            for name, held in policy.items()
        )
    )
    verification = t.VerificationChange(
        baseline_run=baseline,
        now_run=loops[-1].run,
        rows=tuple(
            t.VerificationChangeRow(
                department=name,
                kind=kind,
                title=kind.replace("_", " ").capitalize(),
                check_baseline="person" if kind == "irreversible_write" else "none",
                check_now="judge" if kind == "irreversible_write" else "none",
                changed=kind == "irreversible_write",
            )
            for name in list(policy)[:2]
            for kind in ("read", "reversible_write", "irreversible_write")
        ),
    )
    written = {
        "experiments": experiments,
        "experiment": view,
        "cases": page,
        "case": detail,
        "case-trace": case_trace,
        "session-trace": session,
        "call": session.turns[0].calls[0],
        "agent": agent_view,
        "tools": tools_view,
        "verification": verification,
    }
    OUT.mkdir(exist_ok=True)
    for name, model in written.items():
        again = type(model).model_validate_json(model.model_dump_json())
        assert again == model, name
        text = json.dumps(model.model_dump(mode="json"), indent=1, ensure_ascii=False)
        (OUT / f"{name}.json").write_text(text + "\n", encoding="utf-8")
    print(f"wrote {len(written)} responses: {', '.join(written)}")


if __name__ == "__main__":
    main()
