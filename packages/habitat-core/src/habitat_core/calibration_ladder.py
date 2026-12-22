"""The calibration ladder (design note 145 §1, B145.3). Pure.

Before a proof run registers, the agent's model is chosen by measurement: the department's
validation tasks are played at a few seeds with the agent on each rung, a profile of the
workspace, smallest model first. The smallest rung that passes between 30 and 70% overall,
and at least one task whose gold makes a write, is the proof run's profile: a learner then has
both competence to build on and room to improve.

Tasks that need a write are reported apart from the others, because grading on the database
alone rewards doing nothing on a task whose gold writes nothing (first runs, finding 4). When
no rung lands in the band, nothing is picked and the report says which rung came nearest:
that is a finding about the department, not a failed build.

A ladder decides which profile a claim is made on, never the claim: its episodes are
validation tasks, which a learner may see, and no number of it is a finding (ADR-019).
"""

from collections.abc import Iterable, Sequence
from typing import Literal, Self

from pydantic import Field, ValidationError, model_validator

from .domain import Value
from .problems import Problem, Problems

NOT_KNOWN = "not known"


class LadderBand(Value):
    """The share of episodes a rung must pass, both ends included."""

    low: float = Field(default=0.30, ge=0, le=1)
    high: float = Field(default=0.70, ge=0, le=1)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.low > self.high:
            raise ValueError(f"the band's low {self.low:g} is above its high {self.high:g}")
        return self


class LadderSpec(Value):
    """`constitution/experiments/<name>.yaml` with `kind: ladder`: the agent and the department
    it is calibrated on, the split and seeds every rung plays, and the rungs, each a profile of
    the workspace, smallest model first."""

    version: Literal[0]
    kind: Literal["ladder"]
    agent: str
    department: str
    split: Literal["validation"] = "validation"
    seeds: tuple[int, ...] = Field(default=(0, 1), min_length=1)
    rungs: tuple[str, ...] = Field(min_length=1)
    band: LadderBand = LadderBand()

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        if len(set(self.seeds)) != len(self.seeds):
            raise ValueError("a seed is named once")
        if len(set(self.rungs)) != len(self.rungs):
            raise ValueError("a rung is named once")
        return self


def load_ladder_spec(
    data: object, file: str, *, profiles: Iterable[str] | None = None
) -> LadderSpec | Problems:
    """The spec, or every problem naming its field; a rung that is no profile of the workspace
    is refused naming it, when the profiles are given."""
    try:
        spec = LadderSpec.model_validate(data)
    except ValidationError as error:
        return tuple(
            Problem(
                code="invalid_experiment",
                message=item["msg"],
                file=file,
                path=".".join(str(part) for part in item["loc"]) or None,
            )
            for item in error.errors(include_input=False, include_url=False)
        )
    known = None if profiles is None else frozenset(profiles)
    unknown = [r for r in spec.rungs if known is not None and r not in known]
    if unknown:
        return (
            Problem(
                code="invalid_experiment",
                message=f"no profile {', '.join(map(repr, unknown))} in models.yaml: a rung "
                "is a profile of the workspace",
                file=file,
                path="rungs",
            ),
        )
    return spec


class LadderEpisode(Value):
    """One episode of a rung: its task and seed, whether it passed (none: ungradable, which
    counts as played and not passed), and whether its task's gold makes a write, as the grader
    reported it (none: the record does not say)."""

    task_id: str
    seed: int
    passed: bool | None
    write_required: bool | None = None


class Tally(Value):
    passes: int = Field(default=0, ge=0)
    episodes: int = Field(default=0, ge=0)

    @property
    def rate(self) -> float | None:
        return self.passes / self.episodes if self.episodes else None

    def text(self) -> str:
        if not self.episodes:
            return "0 of 0"
        return f"{self.passes} of {self.episodes} ({self.passes / self.episodes:.1%})"


def _tally(episodes: Iterable[LadderEpisode]) -> Tally:
    """Passes over every episode given: an ungradable one is in the count and never a pass."""
    found = tuple(episodes)
    return Tally(passes=sum(1 for e in found if e.passed), episodes=len(found))


class RungResult(Value):
    """One rung's results: passes and episodes overall, on write-required tasks and on the
    others (both none when any graded episode's record does not say which it is), the episodes
    the rung was to play, those it played, and those the grader could not grade.

    An ungradable episode is a played episode that did not pass (decided after the review of
    16 Nov 2026): it stays in the overall count, and in its class's when its record says which
    that is, so a rung is never judged on the few episodes that happened to be gradable."""

    rung: str
    overall: Tally = Tally()
    writes: Tally | None = None
    others: Tally | None = None
    expected: int = Field(default=0, ge=0)
    played: int = Field(default=0, ge=0)
    ungradable: int = Field(default=0, ge=0)

    @property
    def complete(self) -> bool:
        """Every task at every seed was played; a rung that was not is never judged."""
        return self.expected > 0 and self.played >= self.expected


def rung_result(rung: str, episodes: Sequence[LadderEpisode], expected: int) -> RungResult:
    """A rung's results from its episodes. An episode played twice (a run started again)
    counts once, its first record."""
    first: dict[tuple[str, int], LadderEpisode] = {}
    for episode in episodes:
        first.setdefault((episode.task_id, episode.seed), episode)
    found = tuple(first.values())
    graded = [e for e in found if e.passed is not None]
    known = all(e.write_required is not None for e in graded) and bool(graded)
    return RungResult(
        rung=rung,
        overall=_tally(found),
        writes=_tally(e for e in found if e.write_required is True) if known else None,
        others=_tally(e for e in found if e.write_required is False) if known else None,
        expected=expected,
        played=len(found),
        ungradable=len(found) - len(graded),
    )


Standing = Literal["picked", "in_band", "below", "above", "no_write", "unknown", "incomplete"]


def standing(band: LadderBand, result: RungResult) -> Standing:
    """Where one rung stands against the rule, on its own."""
    rate = result.overall.rate
    if not result.complete or rate is None:
        return "incomplete"
    if rate < band.low:
        return "below"
    if rate > band.high:
        return "above"
    if result.writes is None:
        return "unknown"
    return "in_band" if result.writes.passes >= 1 else "no_write"


class LadderPick(Value):
    """The ladder's decision: the rung picked, or none with the rung that came nearest (none
    when no rung was played in full), and why, in one sentence."""

    picked: str | None = None
    nearest: str | None = None
    why: str


def _distance(band: LadderBand, result: RungResult) -> float:
    rate = result.overall.rate or 0.0
    return max(band.low - rate, rate - band.high, 0.0)


def pick_rung(spec: LadderSpec, results: Sequence[RungResult]) -> LadderPick:
    """B145.3: the smallest rung that passes within the band overall and at least one
    write-required task. A smaller rung not played in full blocks the pick, and so does one
    inside the band whose record does not say which tasks need a write: either might have been
    the smallest. When no rung qualifies, the nearest is the rung played in full whose pass rate
    is closest to the band (inside it counts as closest), the smaller on a tie."""
    by_rung = {r.rung: r for r in results}
    band = spec.band
    low, high = f"{band.low:.0%}", f"{band.high:.0%}"
    ordered = [by_rung.get(rung, RungResult(rung=rung)) for rung in spec.rungs]
    for result in ordered:
        found = standing(band, result)
        if found == "incomplete":
            return LadderPick(
                why=f"rung {result.rung} is not played in full ({result.played} of "
                f"{result.expected or 'its'} episodes): a smaller rung is judged before a "
                "larger one is picked",
                nearest=_nearest(band, ordered),
            )
        if found == "unknown":
            return LadderPick(
                why=f"rung {result.rung} is inside the band ({result.overall.text()}) and its "
                f"record does not say which tasks need a write, so its write-required passes "
                f"are {NOT_KNOWN}: it might have been the smallest, and no larger rung is "
                "picked on a guess",
                nearest=_nearest(band, ordered),
            )
        if found == "in_band":
            assert result.writes is not None
            return LadderPick(
                picked=result.rung,
                why=f"rung {result.rung} is the smallest that passes {low} to {high} overall "
                f"({result.overall.text()}) and a write-required task "
                f"({result.writes.text()})",
            )
    nearest = _nearest(band, ordered)
    return LadderPick(
        nearest=nearest,
        why=f"no rung passes {low} to {high} overall with at least one write-required pass"
        + (f"; {nearest} came nearest" if nearest is not None else ""),
    )


def _nearest(band: LadderBand, ordered: Sequence[RungResult]) -> str | None:
    played = [r for r in ordered if r.complete and r.overall.rate is not None]
    if not played:
        return None
    return min(played, key=lambda r: _distance(band, r)).rung


WORDS: dict[Standing, str] = {
    "picked": "picked",
    "in_band": "inside the band, with a write-required pass",
    "below": "below the band",
    "above": "above the band",
    "no_write": "inside the band, and no write-required task passed",
    "unknown": f"inside the band; write-required tasks {NOT_KNOWN}, so no rung is picked",
    "incomplete": "not played in full",
}


def render_ladder(name: str, spec: LadderSpec, results: Sequence[RungResult]) -> str:
    """The ladder's report: the decision in its first line, then each rung with its tasks
    that need a write apart from the others."""
    pick = pick_rung(spec, results)
    by_rung = {r.rung: r for r in results}
    head = (
        f"# Rung picked: {pick.picked}"
        if pick.picked is not None
        else "# No rung picked"
        + (f": {pick.nearest} came nearest" if pick.nearest is not None else "")
    )
    lines = [
        head,
        "",
        f"Calibration ladder `{name}`: agent {spec.agent}, department {spec.department}, the "
        f"{spec.split} split at seeds {', '.join(str(s) for s in spec.seeds)}; a rung passes "
        f"at {spec.band.low:.0%} to {spec.band.high:.0%} overall with at least one "
        "write-required pass (design note 145).",
        f"{pick.why[0].upper()}{pick.why[1:]}.",
        "A ladder chooses the profile a claim is made on; none of its numbers is a finding "
        "(ADR-019).",
        "",
        "## Rungs, smallest first",
        "",
    ]
    for rung in spec.rungs:
        result = by_rung.get(rung, RungResult(rung=rung))
        if not result.played:
            lines.append(f"- {rung}: not played.")
            continue
        found = "picked" if rung == pick.picked else standing(spec.band, result)
        split = (
            f"write-required tasks {result.writes.text()}, other tasks {result.others.text()}"
            if result.writes is not None and result.others is not None
            else f"write-required tasks and the others apart: {NOT_KNOWN}"
        )
        lines.append(
            f"- {rung}: {result.overall.text()} overall; {split}; {result.played} of "
            f"{result.expected} episodes played"
            + (
                f", {result.ungradable} ungradable and counted as not passed"
                if result.ungradable
                else ""
            )
            + f": {WORDS[found]}."
        )
    return "\n".join(lines) + "\n"
