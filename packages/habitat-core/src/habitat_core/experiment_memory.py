"""The experiment memory: what an experiment over the environment's processes remembers per
agent, which agent is open, the model shortlist's checks and the deadline (design note 144
§1, §2, §3, §5, §6, as §9 amends them). Pure.

Each learning loop appends `MemoryUpdated`, the memory as it leaves it; the next loop folds
the latest one with its own records (`LoopSeen`). An agent is open when it has a failure point
not marked unmeasurable and a layer not yet tried at its current failures (the context,
harness and environment steps, and its model while unsettled), or no located failure and a
model not yet settled; the ranking takes the top open agent, most located failures first,
then the most seconds a visit. The chain stops for the agents only when no agent is open, or
for the deadline: loops that adopted nothing never stop it (B144.17, amended 27 Oct). The
memory decides what is asked and what is skipped, never an adoption: the screen decides
that.

(`habitat_core.memory` is the agents' memory stream of note 033; this is the experiment's.)
"""

import math
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Final

from pydantic import Field

from .domain import Value
from .events import AgentLoopFinished, ChainResumed, ChainStopped, Log, MemoryUpdated
from .lab_types import (
    AgentMemory,
    AgentPieces,
    AgentRank,
    JourneyRecord,
    LabConfig,
    LabLayer,
    LayerTried,
    MemoryStatus,
    OptionScreen,
    OptionSettings,
    RefusedCandidate,
    ScreenVerdict,
    SettledHow,
    ShortlistedOption,
)
from .scenarios import (
    SCENARIO_WORDS,
    STEP_WORDS,
    failure_key,
    failure_keys,
    failure_patterns,
    failure_points,
    failures_of,
    pattern_words,
    point_key,
    seconds_a_visit,
    store_word,
    visit_key,
)

# §5: the plugin route closes after this many refused plugins in an experiment.
PLUGIN_REFUSALS: Final = 2
# §6, §8: the deadline's guard before any loop has adopted, the final checkpoint's minutes and
# the baseline condition's (research note 14's measured parts).
GUARD_MINUTES: Final = 90.0
FINAL_CHECKPOINT_MINUTES: Final = 35.0
BASELINE_MINUTES: Final = 31.0
# §9 (B144.30): the layers a learning loop writes a change at, after its models step.
WRITING_LAYERS: Final[tuple[LabLayer, ...]] = ("prompt", "harness", "environment")
SETTLED_WORDS: Final[Mapping[SettledHow, str]] = {
    "adopted": "adopted",
    "kept": "kept: no option was positive",
    "none_shortlisted": "kept: the shortlist named no option",
}


class LoopSeen(Value):
    """§1: what one learning loop adds to its agent's memory: the failures it started from,
    the options its models step screened, how it settled the model (none: it did not), the
    agent's option after it and in words, each layer it tried, the failure points its screens
    found no arm right at (`point_key`), its pieces in words, and, for the experiment, the
    plugins its harness step had refused and the stores its environment search found
    barren."""

    loop: int = Field(ge=1)
    agent: str
    store: str
    failures: tuple[str, ...] = ()
    screened: tuple[OptionScreen, ...] = ()
    settled: SettledHow | None = None
    option: str | None = None
    option_label: str = ""
    tried: tuple[LayerTried, ...] = ()
    unmeasurable: tuple[str, ...] = ()
    context: str = ""
    harness: str = ""
    refused_plugins: int = Field(default=0, ge=0)
    barren_stores: tuple[str, ...] = ()
    # Design note 154 §3: the failure keys where no arm answered right at any point its
    # screens asked, and those where some arm did (`failure_measures`).
    unmeasurable_failures: tuple[str, ...] = ()
    measured_failures: tuple[str, ...] = ()
    # Design note 154 §6: the changes its screens refused.
    refused: tuple[RefusedCandidate, ...] = ()


# --- The fold (§1) ------------------------------------------------------------------------------


def fold_memory(
    previous: MemoryUpdated | None,
    loop: int,
    stores: Mapping[str, str],
    journeys: Sequence[JourneyRecord],
    seen: LoopSeen | None = None,
    *,
    models: bool = True,
    writing: Sequence[LabLayer] = WRITING_LAYERS,
    unguarded: Collection[str] = (),
) -> MemoryUpdated:
    """The memory as loop `loop` leaves it: the latest record's (none: the experiment's
    first loop), with `seen` added to its agent, every agent's status read against
    `journeys` (the run of the processes the next loop starts from), and the top open agent.
    `models`: whether the spec has a models step, so a model can be unsettled; `writing`: the
    layers the loops write at; `unguarded`: the agents whose screen could ask no canary on
    `journeys` (B144.12), set aside while they would be open."""
    before = {m.agent: m for m in previous.agents} if previous is not None else {}
    agents: list[AgentMemory] = []
    for agent, store in stores.items():
        mine = before.get(agent) or AgentMemory(agent=agent, store=store)
        if seen is not None and seen.agent == agent:
            mine = _with_loop(mine, seen)
        found = with_status(mine, journeys, models=models, writing=writing)
        if found.status == "open" and agent in unguarded:
            found = found.model_copy(update={"status": "unguarded", "status_text": UNGUARDED})
        agents.append(found)
    _, chosen, _ = rank_open(journeys, agents)
    refused = (previous.refused_plugins if previous is not None else 0) + (
        seen.refused_plugins if seen is not None else 0
    )
    barren = (
        *(previous.barren_stores if previous is not None else ()),
        *(seen.barren_stores if seen is not None else ()),
    )
    return MemoryUpdated(
        loop=loop, agents=tuple(agents), next=chosen, refused_plugins=refused,
        plugin_route_closed=refused >= PLUGIN_REFUSALS, barren_stores=tuple(dict.fromkeys(barren)),
    )  # fmt: skip


def _with_loop(mine: AgentMemory, seen: LoopSeen) -> AgentMemory:
    update: dict[str, object] = {
        "screened": (*mine.screened, *seen.screened),
        "tried": (*mine.tried, *seen.tried),
        "unmeasurable": tuple(dict.fromkeys((*mine.unmeasurable, *seen.unmeasurable))),
        # B154.5, B154.19: a key joins when no arm was right there, and leaves when one was.
        "unmeasurable_failures": tuple(
            k
            for k in dict.fromkeys((*mine.unmeasurable_failures, *seen.unmeasurable_failures))
            if k not in seen.measured_failures
        ),
        "loops": mine.loops if seen.loop in mine.loops else (*mine.loops, seen.loop),
        "refused": tuple({(r.layer, r.key): r for r in (*mine.refused, *seen.refused)}.values()),
        "option": seen.option,
        "option_label": seen.option_label or mine.option_label,
        "context": seen.context or mine.context,
        "harness": seen.harness or mine.harness,
    }
    if seen.settled is not None and mine.settled_loop is None:
        # §2: whatever the agent's first models step finds settles its model, once.
        update |= {"settled_loop": seen.loop, "settled_how": seen.settled}
    return mine.model_copy(update=update)


def failure_measures(
    journeys: Sequence[JourneyRecord], agent: str, verdicts: Sequence[ScreenVerdict]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Design note 154 §3 (B154.5, B154.19): the agent's failure keys in `journeys` judged not
    measurable by its screens (`verdicts`), and those where some arm answered right at a
    point, each in the journeys' order. Design note 155 §3 (B155.5, B155.6): an arm answered
    right where any screen's answers (or the start's top-up) say so, the models step's
    included; a point every arm was wrong at and no writing step judged is neither."""
    keyed = {
        point_key(p): failure_key(j, v)
        for p, (j, _, v) in zip(
            failure_points(journeys, agent), failures_of(journeys, agent), strict=True
        )
    }
    right = {
        point_key(verdict.points[a.point])
        for verdict in verdicts
        for a in (*verdict.answers, *verdict.topped_up)
        if a.point < len(verdict.points) and verdict.points[a.point].failure
        and (a.start_right or a.candidate_right)
    }  # fmt: skip
    unmeasured = {k for verdict in verdicts for k in verdict.unmeasurable}
    measured = tuple(dict.fromkeys(keyed[k] for k in keyed if k in right))
    left = tuple(
        dict.fromkeys(keyed[k] for k in keyed if k in unmeasured and keyed[k] not in measured)
    )
    return left, measured


def candidate_key(layer: LabLayer, pieces: AgentPieces | LabConfig) -> str:
    """Design note 154 §6: the piece a change writes at its layer: its context, harness
    profile or curriculum ids (none written: empty)."""
    match layer:
        case "prompt":
            return pieces.context or ""
        case "harness":
            return pieces.harness or ""
        case "environment":
            return ",".join(pieces.curriculum or ())
        case _:
            return pieces.option or ""


def refused_lines(mine: AgentMemory, layer: LabLayer) -> tuple[str, ...]:
    """B154.10: the changes refused for the agent at `layer`, as its learners read them."""
    return tuple(
        f"refused in learning loop {r.loop}: {r.label or 'a change'} (won {r.wins}, lost "
        f"{r.losses} at its screen); do not propose it again"
        for r in mine.refused
        if r.layer == layer
    )


def refused_match(mine: AgentMemory, layer: LabLayer, key: str) -> RefusedCandidate | None:
    """B154.10, B154.21: the refused change at `layer` that wrote the same piece, if any."""
    if not key:
        return None
    return next((r for r in mine.refused if r.layer == layer and r.key == key), None)


def tried_at(mine: AgentMemory, layer: LabLayer, keys: Sequence[str]) -> bool:
    """Whether `layer` was tried for the agent at exactly these failures."""
    wanted = tuple(sorted(keys))
    return any(t.layer == layer and tuple(sorted(t.failures)) == wanted for t in mine.tried)


def with_status(
    mine: AgentMemory,
    journeys: Sequence[JourneyRecord],
    *,
    models: bool = True,
    writing: Sequence[LabLayer] = WRITING_LAYERS,
) -> AgentMemory:
    """B144.16: the agent's failures in `journeys` and its status: open when it has a failure
    point not marked unmeasurable and a layer not yet tried at its current failures (its
    model's when unsettled), or no located failure and a model not settled; not measurable
    when no failure point is; done otherwise."""
    keys = failure_keys(journeys, mine.agent)
    points = failure_points(journeys, mine.agent)
    unsettled = models and mine.settled_loop is None
    status: MemoryStatus
    if not points:
        if unsettled:
            status, text = "open", "open: no located failure, and its model is not yet settled"
        else:
            status, text = "done", "done: no located failure"
            if mine.settled_loop is not None:
                text += f", its model settled in learning loop {mine.settled_loop}"
    else:
        # B154.5: a point is not measurable when it, or its failure key, is so marked.
        marked = set(mine.unmeasurable)
        unmeasured = set(mine.unmeasurable_failures)
        keyed = {
            point_key(p): failure_key(j, v)
            for p, (j, _, v) in zip(points, failures_of(journeys, mine.agent), strict=True)
        }
        measurable = [
            p
            for p in points
            if point_key(p) not in marked and keyed[point_key(p)] not in unmeasured
        ]
        untried: list[LabLayer] = [
            *(("model",) if unsettled else ()),
            *(layer for layer in writing if not tried_at(mine, layer, keys)),
        ]
        if not measurable:
            status = "not_measurable"
            text = (
                "not measurable at its failures: no answer at its "
                f"{_count(len(points), 'failure point')} was right"
            )
        elif not untried:
            status, text = "done", "done: every layer tried at its failures"
        else:
            steps = ", ".join(f"the {STEP_WORDS[layer]} step" for layer in untried)
            status = "open"
            text = f"open: {steps} not yet tried at its {_count(len(keys), 'located failure')}"
    return mine.model_copy(update={"failures": keys, "status": status, "status_text": text})


# --- The ranking (B144.16) ------------------------------------------------------------------------


def rank_open(
    journeys: Sequence[JourneyRecord],
    memories: Sequence[AgentMemory],
    plays: Sequence[Sequence[JourneyRecord]] = (),
    out_of_reach: Collection[str] = (),
) -> tuple[tuple[AgentRank, ...], str | None, str]:
    """B144.16, replacing note 143's set-aside rule: every agent (its memory, status read),
    the open ones first, most located failures, then the most seconds a visit, then by id; an
    agent that is not open is set aside with its status in words. The chosen agent (none: no
    agent is open) and why. Design note 156 §1 (B156.1, B156.4): with more than one play of
    the start (`plays`, the first being `journeys`), the open agents rank by the most plays
    one visit failed in at them, then their failures over every play; a visit out of reach is
    not counted."""
    many = len(plays) > 1
    ranks: list[AgentRank] = []
    for mine in memories:
        failed = sum(
            1
            for j, _, v in failures_of(journeys, mine.agent)
            if visit_key(j, v) not in out_of_reach
        )
        seconds = seconds_a_visit(journeys, mine.agent)
        aside = mine.status != "open"
        patterns = failure_patterns(plays, mine.agent, out_of_reach) if many else ()
        top = patterns[0] if patterns else None
        counted = _count(failed, "located failure") + (
            f", {seconds:.0f} s a visit" if seconds is not None else ", no visit timed"
        )
        if top is not None:
            counted = f"{pattern_words(top)}; {counted}"
        ranks.append(
            AgentRank(
                agent=mine.agent, store=mine.store, failures=failed, seconds=seconds,
                set_aside=aside, why=mine.status_text if aside else counted,
                reproducible=top.plays if top is not None else 0,
                over_plays=sum(p.plays for p in patterns),
                pattern=pattern_words(top) if top is not None else "",
            )
        )  # fmt: skip
    ordered = tuple(
        sorted(
            ranks,
            key=lambda r: (
                r.set_aside,
                -r.reproducible,
                -r.over_plays,
                -r.failures,
                -(r.seconds or 0.0),
                r.agent,
            ),
        )
    )
    chosen = next((r for r in ordered if not r.set_aside), None)
    if chosen is None:
        # B154.6: with an agent set aside as not measurable, nothing is measurable.
        if any(m.status == "not_measurable" for m in memories):
            return ordered, None, NOTHING_MEASURABLE
        return ordered, None, NO_OPEN_AGENT
    if chosen.reproducible:
        # B156.4: "Kai failed travel abroad's Telco visit in 3 of 3 plays".
        reason = f"{chosen.agent.title()} has the most reproducible failure: {chosen.pattern}"
        if any(
            r.agent != chosen.agent and not r.set_aside and r.reproducible == chosen.reproducible
            for r in ordered
        ):
            reason += f", and the most failures over the plays ({chosen.over_plays})"
        return ordered, chosen.agent, reason
    if chosen.failures:
        reason = f"{chosen.agent.title()} has the most located failures ({chosen.failures})"
        if any(
            r.agent != chosen.agent and not r.set_aside and r.failures == chosen.failures
            for r in ordered
        ):
            reason += f", and the most seconds a visit of the agents tied at {chosen.failures}"
    else:
        reason = (
            f"no open agent has a located failure; {chosen.agent.title()} costs the most "
            "seconds a visit and its model is not yet settled"
        )
    return ordered, chosen.agent, reason


UNGUARDED: Final = "set aside: no decision it got right to guard"
NOTHING_MEASURABLE: Final = (
    "nothing measurable: no arm answered right at the failures of the agents that have them, "
    "and no other agent is open"
)
NO_OPEN_AGENT: Final = (
    "no agent is open: each one's layers were tried at its failures, its failures are not "
    "measurable at one decision, or it has none and its model is settled"
)


# --- The deadline (B144.18) -----------------------------------------------------------------------


def final_checkpoint_minutes(played: Iterable[float]) -> float:
    """Design note 156 §4 (D4, B156.18): a final checkpoint's minutes a play: the longest run
    of the processes the experiment has recorded, in whole minutes, never less than the 35
    assumed before one."""
    return float(max([FINAL_CHECKPOINT_MINUTES, *(math.ceil(m) for m in played)]))


def guard_minutes(history: Sequence[AgentLoopFinished]) -> float:
    """B144.18 (amended by note 144 §9): the longest loop the experiment has measured, whether
    it adopted or not, since every loop now has an environment step and up to three asks a
    step; 90 minutes before one."""
    return max((r.minutes for r in history), default=GUARD_MINUTES)


def deadline_of(until: str) -> float:
    """An ISO 8601 time (naive: UTC) as seconds since the epoch."""
    found = datetime.fromisoformat(until)
    if found.tzinfo is None:
        found = found.replace(tzinfo=UTC)
    return found.timestamp()


def minutes_left(now: float, until: float) -> float:
    return round((until - now) / 60, 1)


def loop_fits(
    now: float, until: float, guard: float, *, final: float = FINAL_CHECKPOINT_MINUTES
) -> bool:
    """B144.18: a loop starts only when a loop as long as the guard and the final checkpoint
    (`final` minutes: note 155 §4, all its plays) end by the deadline."""
    return now + (guard + final) * 60 <= until


def deadline_text(
    now: float, until: str, guard: float, *, final: float = FINAL_CHECKPOINT_MINUTES
) -> str:
    left = minutes_left(now, deadline_of(until))
    return (
        f"the chain stops for the deadline ({until}): {left:g} minutes are left, and a loop "
        f"({guard:g} minutes) and the final checkpoint ({final:g}) need {guard + final:g}"
    )


def after_resume(log: Log) -> Log:
    """Design note 159 (B159.47): a run's log from its last `ChainResumed` on; the whole log
    of a run that was never resumed. What a run records once after its chain's stop (the stop,
    its ranking, its final checkpoint, its end) is counted here only."""
    last = next(
        (i for i in range(len(log) - 1, -1, -1) if isinstance(log[i].payload, ChainResumed)),
        None,
    )
    return log if last is None else log[last + 1 :]


def standing_stop(log: Log) -> ChainStopped | None:
    """B159.47: the chain's stop a run recorded that no later `ChainResumed` of the run
    follows; none without one."""
    found = [e.payload for e in after_resume(log) if isinstance(e.payload, ChainStopped)]
    return found[-1] if found else None


def resumed(log: Log) -> ChainResumed | None:
    """B159.47: a run's last `ChainResumed`, whose deadline is the one in force; none for a
    run that was never resumed."""
    return next((e.payload for e in reversed(log) if isinstance(e.payload, ChainResumed)), None)


def normal_until(until: str) -> str:
    """A deadline as the plan records it: ISO 8601 in UTC, to the second ("...Z")."""
    found = datetime.fromtimestamp(deadline_of(until), UTC)
    return found.strftime("%Y-%m-%dT%H:%M:%SZ")


def submission_refusal(now: float, until: str) -> str | None:
    """B144.2: why a submission's deadline is refused (none: it leaves room for the baseline
    condition and the final checkpoint)."""
    try:
        deadline = deadline_of(until)
    except ValueError:
        return f"the deadline {until!r} is not an ISO 8601 time (e.g. 2026-10-27T04:45:00Z)"
    need = BASELINE_MINUTES + FINAL_CHECKPOINT_MINUTES
    left = minutes_left(now, deadline)
    if left < need:
        return (
            f"the deadline {until} leaves {left:g} minutes; the baseline condition "
            f"({BASELINE_MINUTES:g}) and the final checkpoint ({FINAL_CHECKPOINT_MINUTES:g}) "
            f"need {need:g}"
        )
    return None


# --- The shortlist (B144.1, B144.4, B144.5) -------------------------------------------------------

SIZE: Final = re.compile(r"(\d+(?:\.\d+)?)b", re.IGNORECASE)


def model_size(model: str) -> float | None:
    """A model's size in billions of parameters, read from its name ("gemma4:e4b-16k": 4)."""
    tag = model.split(":", 1)[-1]
    found = SIZE.search(tag)
    return float(found.group(1)) if found is not None else None


def family_of(model: str) -> str:
    """A model's family from its name: its letters before the version ("qwen3.5:4b": qwen)."""
    found = re.match(r"[A-Za-z]+", model)
    return found.group(0).lower() if found is not None else model


def option_card(option: str, label: str, settings: OptionSettings | None) -> str:
    """§3: an option's card in words, from the profile's settings."""
    if settings is None:
        return f"{option}: {label}"
    size = model_size(settings.model)
    parts = [
        f"family {family_of(settings.model)}",
        f"size {size:g}B" if size is not None else "size unknown",
        f"reasoning {settings.reasoning or 'default'}",
    ]
    if settings.thinking_budget is not None:
        parts.append(f"thinking budget {settings.thinking_budget} tokens")
    if settings.context_window is not None:
        parts.append(f"context window {settings.context_window} tokens")
    if settings.max_tokens is not None:
        parts.append(f"answer limit {settings.max_tokens} tokens")
    return f"{option}: {label} ({', '.join(parts)})"


def option_screens(memories: Sequence[AgentMemory], option: str, agent: str) -> tuple[str, ...]:
    """§3: the memory's screens of `option` for other agents, in words."""
    found: list[str] = []
    for mine in memories:
        if mine.agent == agent:
            continue
        for s in mine.screened:
            if s.option != option:
                continue
            verdict = "adopted" if s.adopted else "positive" if s.positive else "not positive"
            line = (
                f"{mine.agent.title()} at the {store_word(mine.store)}, learning loop {s.loop}: "
                f"{verdict}, won {s.wins}, lost {s.losses}"
            )
            if s.seconds is not None:
                line += f", {s.seconds:.1f} s a decision"
            found.append(line)
    return tuple(found)


def net_wins(memories: Sequence[AgentMemory], option: str, agent: str) -> int:
    return sum(
        s.wins - s.losses
        for m in memories
        if m.agent != agent
        for s in m.screened
        if s.option == option
    )


def fixed_shortlist(
    candidates: Sequence[str],
    sizes: Mapping[str, float | None],
    memories: Sequence[AgentMemory],
    agent: str,
    size: int,
) -> tuple[str, ...]:
    """B144.1: the fixed shortlist: the options with the most net wins for other agents in
    the experiment, then the larger models first, then the catalogue's order; at most
    `size`."""
    order = {o: n for n, o in enumerate(candidates)}
    ranked = sorted(
        candidates,
        key=lambda o: (-net_wins(memories, o, agent), -(sizes.get(o) or 0.0), order[o]),
    )
    return tuple(ranked[:size])


def checked_shortlist(
    named: Sequence[tuple[str, str]],
    *,
    catalogue: Sequence[str],
    declared: Collection[str],
    own: Collection[str],
    labels: Mapping[str, str],
    size: int,
) -> tuple[tuple[ShortlistedOption, ...], tuple[ShortlistedOption, ...]]:
    """B144.1: the planner's options checked, in its order: one the profile does not declare,
    whose server the plan does not serve (not in the catalogue), or the agent already runs
    (`own`) is discarded with its reason, as is one past `size`. The chosen and the
    discarded."""
    chosen: list[ShortlistedOption] = []
    discarded: list[ShortlistedOption] = []
    for option, reason in named:
        label = labels.get(option, option)
        why: str | None = None
        if option in own:
            why = "discarded: the agent already runs it"
        elif option not in declared:
            why = "discarded: the profile declares no such option"
        elif option not in catalogue:
            why = "discarded: its server is not in the plan (left out of the catalogue)"
        elif any(c.option == option for c in chosen):
            continue
        elif len(chosen) >= size:
            why = f"discarded: beyond the shortlist of {size}"
        if why is not None:
            discarded.append(ShortlistedOption(option=option, label=label, reason=why))
            continue
        chosen.append(
            ShortlistedOption(option=option, label=label, reason=reason or "named by the planner")
        )
    return tuple(chosen), tuple(discarded)


# --- The memory in words (B144.20) ----------------------------------------------------------------


def failure_words(key: str) -> str:
    """A failure key ("shopping_trip/retail/missing_write") in words."""
    parts = key.split("/")
    if len(parts) != 3:
        return key
    scenario, store, kind = parts
    where = SCENARIO_WORDS.get(scenario, scenario)
    return f"{where} at the {store_word(store)}, a {kind.replace('_', ' ')}"


def memory_lines(mine: AgentMemory) -> tuple[str, ...]:
    """B144.20: the agent's memory in words for the planner's dossier: its model and when it
    was settled, what each layer tried at which failures, and the points not measurable at
    one decision."""
    name = mine.agent.title()
    lines: list[str] = []
    if mine.settled_loop is not None and mine.settled_how is not None:
        lines.append(
            f"{name}'s model: {mine.option_label or 'the profile route'}, settled in learning "
            f"loop {mine.settled_loop} ({SETTLED_WORDS[mine.settled_how]}); it is not screened "
            "again."
        )
    else:
        lines.append(
            f"{name}'s model: not yet settled; this loop's models step screens a shortlist."
        )
    for tried in mine.tried:
        at = "; ".join(failure_words(k) for k in tried.failures) or "no located failure"
        lines.append(
            f"{name}, learning loop {tried.loop}, the {STEP_WORDS[tried.layer]} step at {at}: "
            f"{tried.outcome}."
        )
    if mine.unmeasurable:
        lines.append(
            f"Not measurable at one decision ({_count(len(mine.unmeasurable), 'failure point')}"
            f"): {', '.join(mine.unmeasurable)}; the screens do not ask there again."
        )
    return tuple(lines)


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


# --- A lab runner that cannot answer (B144.23) ----------------------------------------------------

# The harness bridge answers 502 with type `harness_error` when its harness fails (a usage
# limit included), and a call can time out; any other failure is a defect for a person.
UNANSWERED: Final = re.compile(
    r"harness_error|\b502\b|bad gateway|timed out|time ?out|ran past", re.IGNORECASE
)


def lab_runner_unanswered(text: str) -> bool:
    """B144.23: whether a learner's or the planner's failure is the lab runner's route not
    answering (the bridge's 502, or a timeout), rather than a defect."""
    return UNANSWERED.search(text) is not None
