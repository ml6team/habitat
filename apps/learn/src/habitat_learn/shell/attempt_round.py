"""A learning loop's planner and a phase's attempt (design note 138 §3, §4).

`run_plan` asks the reflection model once for the loop's plan; an answer cut off at its token
limit, or one that cannot be read, is discarded and control runs the fixed plan (B138.2).

`run_attempt` analyses the failed train episodes, then makes one change to the surface the
analysis chose: a module's instructions, the playbook (the curator's deltas, merged as note
107 §4 has it), the profile's settings (checked against the envelope as a harness round's
candidate is, note 042), or a plugin the coding agent writes (note 109 §5) and checks with
the workshop's static check. Control climbs the ladder itself, with the diagnosis's episodes
as its evidence, before any episode plays a plugin. An analysis or a change cut off,
unreadable or unchanged is asked again once, saying why; failing again, the attempt is
refused before its panel (B138.3). A bad answer never raises: only the job API's stops and
failures do, as in every round.

Every reflection and coding call is admitted on the job API (design note 103) through
`Models`, and the result carries what they used (design note 100).
"""

import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import cast

from habitat_core.context import PlaybookItem
from habitat_core.envelope import HarnessEnvelope
from habitat_core.harness import HarnessProfile
from habitat_core.lab_types import Analysis
from habitat_core.learning import (
    AttemptRequest,
    AttemptResult,
    AttemptVariant,
    PlanRequest,
    PlanResult,
    RoutedCluster,
)
from habitat_core.playbook import merge, parse_deltas
from habitat_core.workshop import Bundle, changed

from habitat_learn.core.attempts import (
    LINES_LIMIT,
    PROMPT_LIMIT,
    RECORD_LIMIT,
    WHY_CUT_OFF,
    analysis_prompt,
    available_surfaces,
    complete_answer,
    current_instructions,
    departments_of,
    episodes_of,
    failing,
    instructions_prompt,
    measured_text,
    plan_prompt,
    playbook_lines,
    read_analysis,
    read_instructions,
    read_plan,
    repeated,
    settings_lines,
    settings_prompt,
    settings_text,
    text_lines,
    tried_patterns,
)
from habitat_learn.core.coding import TURN_LIMIT, start, step
from habitat_learn.core.curator import curator_prompt, digest_rules, evidence
from habitat_learn.core.harness import background, check_candidate
from habitat_learn.core.mining import routed_clusters
from habitat_learn.core.reflective import records
from habitat_learn.core.workspace import build_workspace
from habitat_learn.shell.models import Models, TextModel

Log = Callable[[str], None]


def _stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


# --- The planner --------------------------------------------------------------------------------


def run_plan(request: PlanRequest, models: Models, log: Log = _stderr) -> PlanResult:
    """B138.2: one call; a cut-off or unreadable answer is discarded, never acted on."""
    reflect = models.reflection(request.reflection)
    answer = reflect(plan_prompt(request))
    cut = models.cut_off(request.reflection.role)
    if cut:
        block = complete_answer(answer)
        if block is None:
            log(f"plan for loop {request.loop}: {WHY_CUT_OFF}; discarded")
            return PlanResult(discarded=WHY_CUT_OFF, truncated=1, usage=models.usage())
        answer = block
    # Design note 156, D7: one hypothesis per writing step when the loop names its steps.
    found = read_plan(
        answer, len(request.steps) or request.attempts, request.shortlist, request.classes
    )
    if isinstance(found, str):
        log(f"plan for loop {request.loop}: {found}; discarded")
        return PlanResult(discarded=found, truncated=int(cut), usage=models.usage())
    log(f"plan for loop {request.loop}: {found.summary}")
    return found.model_copy(update={"usage": models.usage(), "truncated": int(cut)})


# --- An attempt ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Asked[T]:
    """What a question gave: its value, or why its second answer could not be used."""

    value: T | None
    why: str = ""


class Asker:
    """One model's calls on a role, each answer read strictly and asked again once with the
    reason (B138.3); it counts the calls that stopped at their token limit."""

    def __init__(self, models: Models, reflect: TextModel, role: str, log: Log) -> None:
        self.models, self.reflect, self.role, self.log = models, reflect, role, log
        self.truncated = 0

    def ask[T](
        self, what: str, prompt: Callable[[str], str], read: Callable[[str], T | tuple[str]]
    ) -> Asked[T]:
        """The value `read` makes of the answer; a value is never a tuple, which is how `read`
        says why an answer cannot be used."""
        note: str = ""
        for _ in range(2):
            answer = self.reflect(prompt(note))
            block: str | None = answer
            if self.models.cut_off(self.role):
                self.truncated += 1
                block = complete_answer(answer)
            if block is None:
                note = WHY_CUT_OFF
            else:
                found = read(block)
                if not isinstance(found, tuple):
                    return Asked(value=found)
                note = str(cast(tuple[object, ...], found)[0])
            self.log(f"{what}: {note}")
        return Asked(value=None, why=note)


# The coding loop's chat within the 4B's window: older observations are clipped to this much
# once the chat is past the prompt budget (note 138, amended 25 Oct 2026).
CLIPPED_OBSERVATION = 600


def fitted(messages: list[dict[str, object]]) -> list[dict[str, object]]:
    """The chat with its older replies and observations clipped, oldest first, until it fits
    `PROMPT_LIMIT`; the system message, the brief and the last two messages stay whole."""
    found = [dict(m) for m in messages]

    def size() -> int:
        return sum(len(str(m.get("content", ""))) for m in found)

    for index in range(2, max(2, len(found) - 2)):
        if size() <= PROMPT_LIMIT:
            break
        text = str(found[index].get("content", ""))
        if len(text) > CLIPPED_OBSERVATION:
            found[index]["content"] = text[:CLIPPED_OBSERVATION] + " [... clipped]"
    return found


def run_attempt(request: AttemptRequest, models: Models, log: Log = _stderr) -> AttemptResult:
    """B138.3: the analysis, then one change to the surface it chose; refused with the reason
    when either cannot be used after one more try."""
    writes = frozenset(t.name for t in request.tools if t.kind == "write")
    clusters = routed_clusters(request.failures, writes)
    harness_code = any(c.surface == "harness_code" for c in clusters)
    available = available_surfaces(request, harness_code)
    if not available:
        return _refused(models, None, 0, "no surface this attempt may change")
    asker = Asker(models, models.reflection(request.reflection), request.reflection.role, log)
    # B156.21: the episodes the prompts show (the passed ones on the efficiency route, B144.33).
    episodes = frozenset(r.episode_id for r in episodes_of(request)[1])
    tried = tried_patterns(request.earlier, request.layer)

    def read(text: str) -> Analysis | tuple[str]:
        found = read_analysis(text, available, episodes)
        why = (
            repeated(found.pattern, found.aim, request.layer, tried, clusters)
            if isinstance(found, Analysis)
            else None
        )
        return (why,) if why else _or_why(found)

    asked = asker.ask(
        "analysis", lambda note: analysis_prompt(request, available, clusters, note), read
    )
    analysis = asked.value
    if analysis is None:
        return _refused(models, None, asker.truncated, f"the analysis: {asked.why}")
    log(f"attempt {request.attempt}: {analysis.surface}: {analysis.aim}")
    match analysis.surface:
        case "resolve" | "triage":
            return _instructions(request, models, asker, analysis, analysis.surface)
        case "playbook":
            return _playbook(request, models, asker, analysis)
        case "settings":
            return _settings(request, models, asker, analysis)
        case "code":
            return _code(request, models, asker, analysis, clusters, log)
        case "curriculum":
            # Control owns the curriculum (note 138 §4): never one of `available_surfaces`.
            return _refused(models, analysis, asker.truncated, "control changes the curriculum")


def _or_why(found: Analysis | str) -> Analysis | tuple[str]:
    return (found,) if isinstance(found, str) else found


def _refused(models: Models, analysis: Analysis | None, truncated: int, why: str) -> AttemptResult:
    return AttemptResult(
        analysis=analysis,
        surface=analysis.surface if analysis is not None else None,
        refused=why,
        truncated=truncated,
        usage=models.usage(),
    )


def _instructions(
    request: AttemptRequest, models: Models, asker: Asker, analysis: Analysis, module: str
) -> AttemptResult:
    current = current_instructions(request, module)
    asked = asker.ask(
        f"{module} instructions",
        lambda note: instructions_prompt(request, analysis, module, note),
        lambda text: read_instructions(text, current),
    )
    if asked.value is None:
        return _refused(
            models, analysis, asker.truncated, f"the {module} instructions: {asked.why}"
        )
    return AttemptResult(
        analysis=analysis,
        surface=analysis.surface,
        instructions={module: asked.value},
        lines=text_lines(f"instructions for {module}", current, asked.value),
        truncated=asker.truncated,
        usage=models.usage(),
    )


@dataclass(frozen=True)
class PlaybookChange:
    """The merged playbook and its change in lines."""

    playbook: tuple[PlaybookItem, ...]
    lines: tuple[str, ...]


def _playbook(
    request: AttemptRequest, models: Models, asker: Asker, analysis: Analysis
) -> AttemptResult:
    """The curator's deltas over the start's playbook, merged (note 107 §4), with the
    analysis as its preamble: the change addresses one pattern, not the whole playbook."""
    context = request.context
    departments = departments_of(request)
    preamble = (
        f"An analysis of the agent's {'failed ' if failing(request) else ''}episodes found: "
        f"{analysis.pattern}. The change "
        f"should: {analysis.aim}. Make the few operations that serve this aim."
    ) + measured_text(request).rstrip()
    # Note 138, amended 25 Oct 2026: the analysis's evidence first, and only as many records
    # as fit the 4B's window (the curator's prompt over every failure held 14,652 tokens).
    cited = [r for r in episodes_of(request)[1] if r.episode_id in analysis.evidence]
    chosen = (cited or list(episodes_of(request)[1]))[:RECORD_LIMIT]
    shown = records(chosen, "playbook")
    while (
        len(shown) > 1
        and len(curator_prompt(context.playbook, shown, departments, context.digests, preamble))
        > PROMPT_LIMIT
    ):
        shown = shown[:-1]

    def prompt(note: str) -> str:
        text = curator_prompt(context.playbook, shown, departments, context.digests, preamble)
        text = text if len(text) <= PROMPT_LIMIT else text[:PROMPT_LIMIT] + "\n[... clipped]"
        return text if not note else f"{text}\n\nYour previous answer could not be used: {note}."

    def read(text: str) -> PlaybookChange | tuple[str]:
        parsed = parse_deltas(text)
        if not parsed.deltas:
            return (parsed.problems[0] if parsed.problems else "the answer changes nothing",)
        merged = merge(
            context.playbook,
            parsed.deltas,
            evidence=evidence(shown),
            departments=frozenset(departments),
            rules=digest_rules(context.digests),
        )
        if not merged.applied:
            return (
                f"the playbook is unchanged ({'; '.join(merged.dropped) or 'nothing applied'})",
            )
        return PlaybookChange(
            playbook=merged.playbook, lines=playbook_lines(context.playbook, merged)
        )

    asked = asker.ask("playbook", prompt, read)
    if asked.value is None:
        return _refused(models, analysis, asker.truncated, f"the playbook: {asked.why}")
    more = _variants(
        request, asker, "playbook", asked.value, prompt, read,
        same=lambda a, b: a.playbook == b.playbook, lines=lambda v: v.lines,
    )  # fmt: skip
    return AttemptResult(
        analysis=analysis,
        surface="playbook",
        playbook=asked.value.playbook,
        lines=asked.value.lines,
        truncated=asker.truncated,
        usage=models.usage(),
        variants=tuple(AttemptVariant(playbook=v.playbook, lines=v.lines) for v in more),
    )


def _variants[T](
    request: AttemptRequest,
    asker: Asker,
    what: str,
    first: T,
    prompt: Callable[[str], str],
    read: Callable[[str], T | tuple[str]],
    *,
    same: Callable[[T, T], bool],
    lines: Callable[[T], tuple[str, ...]],
) -> list[T]:
    """Design note 141 §2: up to `request.variants - 1` more changes for the same aim, each
    asked for with the earlier variants' changes and refused when it repeats one; the first
    that cannot be used ends the variants (the attempt keeps the ones it has)."""
    found: list[T] = [first]
    for number in range(2, request.variants + 1):
        earlier = "\n".join(
            f"Variant {n}:\n" + "\n".join(lines(v)) for n, v in enumerate(found, start=1)
        )
        ask = (
            f"\n\nThis is variant {number}: make a different change for the same aim than the "
            f"earlier variants below, which a cheap test will compare.\n{earlier}"
        )

        def check(text: str) -> T | tuple[str]:
            value = read(text)
            if isinstance(value, tuple):
                return cast(tuple[str], value)
            repeat = next((n for n, v in enumerate(found, start=1) if same(value, v)), None)
            return (f"the same change as variant {repeat}",) if repeat is not None else value

        asked = asker.ask(
            f"{what} variant {number}",
            lambda note, ask=ask: prompt(note) + ask,
            check,
        )
        if asked.value is None:
            break
        found.append(asked.value)
    return found[1:]


def _settings(
    request: AttemptRequest, models: Models, asker: Asker, analysis: Analysis
) -> AttemptResult:
    """The complete settings, checked as a harness round's candidate is (note 042): valid for
    the schema, inside the envelope against the start's profile, and changed."""
    envelope = request.envelope or HarnessEnvelope()
    profile = request.profile
    text = background(envelope, None, request.sessions)

    def read(answer: str) -> HarnessProfile | tuple[str]:
        found = check_candidate(settings_text(answer), profile, envelope, request.sessions)
        if not isinstance(found, HarnessProfile):
            return (found.message,)
        # Plugins are code (note 053): a settings change keeps the start's plugins.
        found = found.model_copy(
            update={
                "settings": found.settings.model_copy(
                    update={"plugins": dict(profile.settings.plugins)}
                )
            }
        )
        if found.settings == profile.settings:
            return ("the settings are unchanged",)
        return found

    def prompt(note: str) -> str:
        return settings_prompt(request, analysis, text, note)

    asked = asker.ask("settings", prompt, read)
    if asked.value is None:
        return _refused(models, analysis, asker.truncated, f"the settings: {asked.why}")

    def lines(found: HarnessProfile) -> tuple[str, ...]:
        return ("settings:", *settings_lines(profile.settings, found.settings))

    more = _variants(
        request, asker, "settings", asked.value, prompt, read,
        same=lambda a, b: a.settings == b.settings, lines=lines,
    )  # fmt: skip
    return AttemptResult(
        analysis=analysis,
        surface="settings",
        settings=asked.value.settings,
        lines=lines(asked.value),
        truncated=asker.truncated,
        usage=models.usage(),
        variants=tuple(AttemptVariant(settings=v.settings, lines=lines(v)) for v in more),
    )


def _code(
    request: AttemptRequest,
    models: Models,
    asker: Asker,
    analysis: Analysis,
    clusters: tuple[RoutedCluster, ...],
    log: Log,
) -> AttemptResult:
    """The coding agent's loop (note 109 §5), its brief led by the analysis: at most
    `TURN_LIMIT` calls on the coding model, a draft that passes the workshop's static check
    submitted as the parent's bundle with one plugin changed. Control climbs it."""
    assert request.coding is not None, "available_surfaces offers code only with a coding model"
    seed = Bundle(plugins=dict(request.bundle))
    harness = tuple(c.cluster for c in clusters if c.surface == "harness_code")
    workspace = build_workspace(
        clusters=clusters,
        results=request.failures,
        parent=seed,
        suites=request.suites,
        tools=request.tools,
    )
    loop = start(workspace, seed, harness, request.approved, request.tools)
    system, brief = loop.messages
    focus = (
        f"\n\nAn analysis of the {'failed ' if failing(request) else ''}episodes found: "
        f"{analysis.pattern}\n"
        f"The change should: {analysis.aim}\n"
        f"Episodes that show it: {', '.join(analysis.evidence) or 'none named'}"
    )
    loop = replace(loop, messages=(system, {**brief, "content": brief["content"] + focus}))
    code = models.reflection(request.coding)
    truncated = asker.truncated
    while not loop.ended:
        loop = step(loop, code(fitted([dict(m) for m in loop.messages])))
        if models.cut_off(request.coding.role):
            truncated += 1
    log(f"coding agent: {loop.turns} turns" + (", a child submitted" if loop.submitted else ""))
    if loop.submitted is None:
        last = loop.observations[-1] if loop.observations else "no action"
        return _refused(
            models,
            analysis,
            truncated,
            f"the coding agent submitted nothing in {loop.turns} of {TURN_LIMIT} turns ({last})",
        )
    child = loop.submitted
    names = changed(seed, child)
    lines: list[str] = [f"plugin {', '.join(names)}:"]
    for name in names:
        before = seed.plugins.get(name)
        after = child.plugins[name]
        lines.extend(text_lines(f"{name}/plugin.py", before.source if before else "", after.source))
        lines.append(f"{name}/manifest.json: kind {after.manifest.kind}")
    return AttemptResult(
        analysis=analysis,
        surface="code",
        bundle=dict(child.plugins),
        lines=tuple(lines)[:LINES_LIMIT],
        truncated=truncated,
        usage=models.usage(),
    )
