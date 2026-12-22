"""The Agent page's projection (design note 150 §6): an agent across an experiment's learning
loops. Pure.

Its instructions' new lines name the loop that added them; its failures count by located kind
and tool, with the rest as not located; and it asks nobody unless the workspace declares a
control for its role (B150.41).
"""

import json
import re
from collections.abc import Mapping, Sequence

from habitat_core.episodes import EpisodeArchive
from habitat_core.events import LocatedFailure
from habitat_core.lab_types import JourneyRecord, LabConfig

from habitat_control.core.workbench.cases import Played, listed_cases
from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.experiments import Record, loop_rows
from habitat_control.core.workbench.reading import (
    CaseFact,
    LoopFact,
    RunReading,
    grade_outcome,
)
from habitat_control.core.workbench.types import (
    AgentCase,
    AgentChange,
    AgentDetail,
    AgentHeadline,
    AgentLatest,
    AgentNow,
    AgentRow,
    AgentsView,
    AgentTool,
    AgentVersion,
    FailureBar,
    InstructionLine,
    LoopRow,
    Tally,
    What,
)
from habitat_control.core.workbench.words import humanised

LAST_CASES = 20
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
START_SENTENCE = "As declared at the start"


def roster(readings: Sequence[RunReading]) -> dict[str, str]:
    """Every agent the runs' starts name, with its name."""
    found: dict[str, str] = {}
    for reading in readings:
        for agent, name in reading.agents.items():
            found.setdefault(agent, name)
    return found


def default_agent(experiment: str, record: Record, declared: Declared) -> str | None:
    """The agent shown when none is named: the latest learning loop's (note 147 §5)."""
    loops = loop_rows(experiment, record, declared)
    return next((loop.agent for loop in reversed(loops) if loop.agent), None)


def agent_tally(cases: Sequence[CaseFact], agent: str) -> Tally:
    """The agent's steps ending right of its steps in the cases, with the cases beside them."""
    steps = [step for case in cases for step in case.steps if step.agent == agent]
    return Tally(
        right=sum(step.outcome == "right" for step in steps),
        of=len(steps),
        cases_right=sum(case.outcome == "right" for case in cases),
        cases=len(cases),
    )


def context_lines(content: str | None) -> tuple[str, ...]:
    """What an agent is told, as lines: its instructions sentence by sentence, then its
    lessons and its playbook's entries. A context that is no such document reads as its own
    lines."""
    if not content:
        return ()
    try:
        held: object = json.loads(content)
    except ValueError:
        return tuple(line.strip() for line in content.splitlines() if line.strip())
    if not isinstance(held, dict):
        return ()
    lines: list[str] = []
    instructions: object = held.get("instructions")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if isinstance(instructions, dict):
        for text in instructions.values():  # pyright: ignore[reportUnknownVariableType]
            if isinstance(text, str):
                joined = " ".join(text.split())
                lines.extend(s for s in _SENTENCE.split(joined) if s)
    for key in ("lessons", "playbook"):
        entries: object = held.get(key)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if not isinstance(entries, list):
            continue
        for entry in entries:  # pyright: ignore[reportUnknownVariableType]
            text: object = entry.get("text") if isinstance(entry, dict) else entry  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            if isinstance(text, str) and text.strip():
                lines.append(" ".join(text.split()))
    return tuple(lines)


def context_versions(
    experiment: str, record: Record, agent: str
) -> tuple[tuple[int | None, str], ...]:
    """The agent's context artefacts in order: the one the experiment started with (no loop),
    then each one a loop that adopted left it with, by the loop's number."""

    def context(config: LabConfig) -> str:
        return config.pieces(agent).context

    found: list[tuple[int | None, str]] = []
    for row in record.loops(experiment):
        reading = record.readings.get(row.run)
        if reading is None:
            continue
        loop = reading.loop
        if loop.start is not None and not found:
            found.append((None, context(loop.start.config)))
        adopted = loop.finished is not None and bool(loop.finished.adopted)
        if adopted and loop.after is not None:
            now = context(loop.after.config)
            if not found or found[-1][1] != now:
                found.append((row.position, now))
    return tuple((loop, artefact) for loop, artefact in found if artefact)


def instruction_lines(
    versions: Sequence[tuple[int | None, str]], contents: Mapping[str, str]
) -> tuple[InstructionLine, ...]:
    """The instructions as they stand, each line with the loop that added it: the first
    version after the start that holds it."""
    if not versions:
        return ()
    added: dict[str, int | None] = {}
    for loop, artefact in versions:
        for line in context_lines(contents.get(artefact)):
            added.setdefault(line, loop)
    current = context_lines(contents.get(versions[-1][1]))
    return tuple(
        InstructionLine(n=n, text=line, new_in_loop=added.get(line))
        for n, line in enumerate(current, start=1)
    )


def _located(
    case: CaseFact, agent: str, played: Played, archives: Mapping[str, EpisodeArchive]
) -> list[LocatedFailure | None]:
    """Each of the agent's failed steps in the case, with where the grader located it."""
    found: list[LocatedFailure | None] = []
    for step in case.steps:
        if step.agent != agent or step.outcome != "wrong":
            continue
        located = step.located
        if located is None and step.episode is not None:
            located = played.located.get((case.run, step.episode))
        archive = archives.get(step.archive or "")
        if located is None and archive is not None and archive.grade.turn is not None:
            turn = archive.grade.turn
            located = LocatedFailure(kind=turn.kind, tool=turn.tool, action=turn.action)
        found.append(located)
    return found


def failure_bars(
    cases: Sequence[CaseFact],
    agent: str,
    department: str,
    played: Played,
    archives: Mapping[str, EpisodeArchive],
    declared: Declared,
) -> tuple[tuple[FailureBar, ...], int]:
    """The agent's failed steps by located kind and tool, most first, and how many the
    grader did not locate: together they are its failed steps (B147.25)."""
    counts: dict[tuple[str, str | None], int] = {}
    unlocated = 0
    for case in cases:
        for located in _located(case, agent, played, archives):
            if located is None:
                unlocated += 1
            else:
                key = (located.kind, located.tool)
                counts[key] = counts.get(key, 0) + 1
    bars = tuple(
        FailureBar(kind=kind, tool=tool, title=declared.title(department, tool), count=count)
        for (kind, tool), count in sorted(
            counts.items(), key=lambda held: (-held[1], held[0][0], held[0][1] or "")
        )
    )
    return bars, unlocated


def _changes(loops: Sequence[LoopRow], agent: str) -> tuple[AgentChange, ...]:
    found = [
        AgentChange(
            loop=loop.loop,
            what=change.what,
            sentence=change.sentence,
            mark="now" if change.outcome == "adopted" else "tried",
        )
        for loop in reversed(loops)
        if loop.agent == agent
        for change in loop.changes
    ]
    found.append(AgentChange(what="instructions", sentence=START_SENTENCE, mark="start"))
    return tuple(found)


def _model(loops: Sequence[LoopRow], agent: str, facts: Sequence[LoopFact] = ()) -> str | None:
    """The label of the model option the agent runs on: its latest adopted model change's;
    without one, the experiment memory's option in effect (B153.14, note 144 §1)."""
    for loop in reversed(loops):
        if loop.agent != agent:
            continue
        for change in loop.changes:
            if change.what == "model" and change.outcome == "adopted" and ": " in change.sentence:
                return change.sentence.split(": ", 1)[1]
    for fact in reversed(facts):
        if fact.memory is None:
            continue
        held = next((m for m in fact.memory.agents if m.agent == agent), None)
        if held is not None and held.option_label:
            return held.option_label
    return None


# --- Versions (design note 153 §4) -----------------------------------------------------------

_STEP_OF: dict[What, str] = {
    "model": "models",
    "instructions": "context",
    "tools": "harness",
    "process": "environment",
}
_CLAUSE = re.compile(
    r"The (models|context|harness|environment) step: .*?"
    r"(?=\s+The (?:models|context|harness|environment) step: |\s+In the run of the processes|$)",
    re.DOTALL,
)


def finding_clauses(finding: str | None) -> dict[str, str]:
    """A loop's finding as its steps' clauses, by step: "context" → "The context step: …"."""
    if not finding:
        return {}
    return {match.group(1): match.group(0).strip() for match in _CLAUSE.finditer(finding)}


def visit_tally(journeys: Sequence[JourneyRecord], agent: str) -> Tally:
    """The agent's visits in a run of the processes: right of its visits, with the journeys
    it took part in beside them."""
    mine = [j for j in journeys if any(v.agent == agent for v in j.visits)]
    visits = [v for j in mine for v in j.visits if v.agent == agent]
    return Tally(
        right=sum(grade_outcome(v.outcome) == "right" for v in visits),
        of=len(visits),
        cases_right=sum(all(grade_outcome(v.outcome) == "right" for v in j.visits) for j in mine),
        cases=len(mine),
    )


def _lines_between(
    contexts: Sequence[tuple[int | None, str]], loop: int, contents: Mapping[str, str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The context lines a loop's adoption added and removed: its artefact against the one in
    effect before it; nothing when the loop left the context as it was."""
    at = next((i for i, (made, _) in enumerate(contexts) if made == loop), None)
    if at is None or at == 0:
        return (), ()
    before = context_lines(contents.get(contexts[at - 1][1]))
    after = context_lines(contents.get(contexts[at][1]))
    return (
        tuple(line for line in after if line not in before),
        tuple(line for line in before if line not in after),
    )


def agent_versions(
    agent: str,
    loops: Sequence[LoopRow],
    facts: Mapping[str, LoopFact],
    contexts: Sequence[tuple[int | None, str]],
    contents: Mapping[str, str],
) -> tuple[AgentVersion, ...]:
    """The agent's versions, newest first (B153.13): version 1 the baseline condition's, one
    more per loop that adopted a change for it. A change a loop screened and did not adopt is
    listed under the version that stood while it was tried."""
    built: list[AgentVersion] = [AgentVersion(n=1)]
    for row in loops:
        if row.agent != agent or row.final:
            continue
        refused = tuple(
            AgentChange(loop=row.loop, what=c.what, sentence=c.sentence, mark="tried")
            for c in row.changes
            if c.outcome != "adopted"
        )
        standing = built[-1]
        built[-1] = standing.model_copy(update={"tried": (*refused, *standing.tried)})
        adopted = [c for c in row.changes if c.outcome == "adopted"]
        if row.verdict != "adopted" or not adopted:
            continue
        fact = facts.get(row.run)
        clauses = finding_clauses(row.finding)
        added, removed = _lines_between(contexts, row.loop, contents)
        built.append(
            AgentVersion(
                n=len(built) + 1,
                loop=row.loop,
                changes=tuple(c.sentence for c in adopted),
                evidence=tuple(
                    clauses[_STEP_OF[c.what]] for c in adopted if _STEP_OF[c.what] in clauses
                ),
                added=added,
                removed=removed,
                before=(
                    visit_tally(fact.start.journeys, agent)
                    if fact is not None and fact.start is not None
                    else None
                ),
                after=(
                    visit_tally(fact.after.journeys, agent)
                    if fact is not None and fact.after is not None
                    else None
                ),
            )
        )
    last = len(built) - 1
    return tuple(
        version.model_copy(update={"current": index == last})
        for index, version in reversed(list(enumerate(built)))
    )


def _now(agent: str, running: Sequence[RunReading]) -> AgentNow | None:
    """What the agent is doing, when a run of the experiment is live: working on a case,
    studied by the loop that changes it, or free. The floor's full rule is the page's
    (`agentNow`); these three are the states the record of a learning loop gives."""
    if not running:
        return None
    for reading in running:
        episode = reading.open.get(agent)
        if episode is not None:
            return AgentNow(state="working", run=reading.run, case=reading.case_of(episode))
    for reading in running:
        if reading.loop.agent == agent and reading.loop.finished is None:
            return AgentNow(state="studied", run=reading.run)
    return AgentNow(state="free")


def agent_tools(
    department: str, declared: Declared, archives: Mapping[str, EpisodeArchive]
) -> tuple[AgentTool, ...]:
    """The agent's tools: its department's, with titles and kinds, from the workspace's
    policy; without one, the tools its recorded sessions called, by name alone."""
    policy = declared.policy.departments.get(department) if declared.policy else None
    if policy is not None:
        return tuple(
            AgentTool(tool=tool, title=held.title, kind=held.kind)
            for tool, held in policy.tools.items()
        )
    called = sorted(
        {entry.call.name for archive in archives.values() for entry in archive.record.calls}
    )
    return tuple(AgentTool(tool=tool) for tool in called)


def agent_cases(
    experiment: str, record: Record, agent: str
) -> tuple[tuple[CaseFact, RunReading], ...]:
    """The agent's finished cases in the experiment's runs, newest first."""
    readings = [record.readings[r.run] for r in record.of(experiment) if r.run in record.readings]
    return listed_cases(readings, agent)


def agent_detail(
    agent: str,
    experiment: str,
    record: Record,
    played: Played,
    declared: Declared,
    *,
    archives: Mapping[str, EpisodeArchive],
    contents: Mapping[str, str],
) -> AgentDetail | None:
    """`/api/agents/{agent}`; none for an agent the experiment's runs do not name.
    `archives` are those of its last cases' steps, and `contents` its context artefacts'
    (`context_versions`)."""
    readings = [record.readings[r.run] for r in record.of(experiment) if r.run in record.readings]
    names = roster(readings)
    if agent not in names:
        return None
    loops = loop_rows(experiment, record, declared)
    facts = {reading.run: reading.loop for reading in readings}
    held = agent_cases(experiment, record, agent)
    last = [case for case, _ in held[:LAST_CASES]]
    baseline = record.baseline(experiment)
    at_baseline = [case for case, _ in held if case.run == baseline]
    department = next((loop.department for loop in loops if loop.agent == agent), "")
    if not department:
        department = next(
            (s.department for case, _ in held for s in case.steps if s.agent == agent), ""
        )
    titled = next(
        (r.departments[department] for r in readings if department in r.departments), None
    )
    title = declared.roles.get(agent) or titled or humanised(department)
    bars, unlocated = failure_bars(last, agent, department, played, archives, declared)
    mine = {
        digest: archive
        for digest, archive in archives.items()
        if any(s.archive == digest and s.agent == agent for case in last for s in case.steps)
    }
    return AgentDetail(
        agent=agent,
        name=names[agent],
        department=department,
        title=title,
        now=_now(agent, [r for r in readings if r.run in record.running]),
        model=_model(loops, agent, [reading.loop for reading in readings]),
        tools=agent_tools(department, declared, mine),
        asks=declared.asks.get(agent, ()),
        headline=AgentHeadline(
            last=agent_tally(last, agent), baseline=agent_tally(at_baseline, agent)
        ),
        changes=_changes(loops, agent),
        failures=bars,
        not_located=unlocated,
        last_cases=tuple(
            AgentCase(run=case.run, case=case.case, outcome=case.outcome)
            for case in last
            if case.outcome is not None
        ),
        instructions=instruction_lines(context_versions(experiment, record, agent), contents),
        versions=agent_versions(
            agent, loops, facts, context_versions(experiment, record, agent), contents
        ),
    )


def _processes(
    readings: Sequence[RunReading],
) -> tuple[tuple[JourneyRecord, ...], tuple[JourneyRecord, ...]]:
    """The baseline condition's run of the processes and the latest one, in the chain's order:
    the first loop's start, and the last start or after any loop recorded."""
    first: tuple[JourneyRecord, ...] = ()
    latest: tuple[JourneyRecord, ...] = ()
    for reading in readings:
        loop = reading.loop
        if loop.stopped:
            continue
        if loop.start is not None:
            if not first:
                first = loop.start.journeys
            latest = loop.start.journeys
        if loop.after is not None:
            latest = loop.after.journeys
    return first, latest


def agents_view(experiment: str, record: Record, declared: Declared) -> AgentsView | None:
    """`/api/agents`: every agent the experiment's runs name, with its version now, its latest
    change and its visits now and at the baseline condition (B153.11); none for a name that is
    no experiment."""
    runs = record.of(experiment)
    if not runs:
        return None
    readings = [record.readings[r.run] for r in runs if r.run in record.readings]
    names = roster(readings)
    loops = loop_rows(experiment, record, declared)
    first, latest = _processes(readings)
    stores: dict[str, str] = {}
    for journeys in (first, latest):
        for journey in journeys:
            for visit in journey.visits:
                # D13: a team's seats are the store's too, so an experiment with no learning
                # loop names their departments.
                for seat in (visit.agent, *visit.agents):
                    stores.setdefault(seat, visit.store)
    for loop in loops:
        if loop.agent and loop.department:
            stores[loop.agent] = loop.department
    rows: list[AgentRow] = []
    for agent, name in names.items():
        adopting = [loop for loop in loops if loop.agent == agent and loop.verdict == "adopted"]
        newest = adopting[-1] if adopting else None
        sentence = (
            next((c.sentence for c in newest.changes if c.outcome == "adopted"), None)
            if newest is not None
            else None
        )
        department = stores.get(agent, "")
        titled = next(
            (r.departments[department] for r in readings if department in r.departments), None
        )
        rows.append(
            AgentRow(
                agent=agent,
                name=name,
                department=department,
                title=declared.roles.get(agent) or titled or humanised(department),
                version=1 + len(adopting),
                latest=(
                    AgentLatest(loop=newest.loop, sentence=sentence)
                    if newest is not None and sentence is not None
                    else None
                ),
                now=visit_tally(latest, agent),
                baseline=visit_tally(first, agent),
            )
        )
    return AgentsView(experiment=experiment, agents=tuple(rows))
