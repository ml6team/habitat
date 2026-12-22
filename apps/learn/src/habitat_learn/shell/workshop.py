"""The workshop's state in a harness round that searches code (design note 109).

One object the round's evaluator, the coding agent and the admission criterion share:
- every episode the round ran, by candidate, from which weakness mining builds the round's
  clusters (train failures only) and retirement reads the best's selection episodes;
- each bundle proposal's parent, so the ladder compares a child with the bundle it came from;
- each bundle's climb, memoised by its text: refused before the ladder by the workshop's rules
  (§4, a fast local refusal), failed at a rung, or passed with the plugin ids control
  registered, which the child's profile then names (§1);
- every admission decision on a second minibatch (§7).
"""

import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from habitat_core.harness import HarnessProfile
from habitat_core.learning import (
    HarnessRequest,
    JobResult,
    LadderRequest,
    LadderResult,
    RoutedCluster,
)
from habitat_core.weakness import Cluster
from habitat_core.workshop import Bundle, bundle_text, changed, parse_bundle, proposal_problems

from habitat_learn.core.bundles import Admission, known_ids, merged_plugins
from habitat_learn.core.harness import CandidateBundle
from habitat_learn.core.mining import routed_clusters
from habitat_learn.core.workspace import Earlier, Workspace, build_workspace
from habitat_learn.shell.jobs import JobError

Log = Callable[[str], None]


def _stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


class LadderJobs(Protocol):
    """Control's job API as the workshop sees it: the ladder's offline rungs (note 109 §6)."""

    def ladder(self, request: LadderRequest) -> LadderResult: ...


@dataclass(frozen=True)
class Climb:
    """A bundle's way up: the plugins its profile names when it passed, else why it did not,
    and the text the coding agent reads about it."""

    plugins: dict[str, str] | None
    reasons: tuple[str, ...]
    text: str


def _rungs(result: LadderResult) -> list[str]:
    return [
        f"- {r.rung}: {'passed' if r.passed else 'failed'}"
        + (f": {'; '.join(r.reasons)}" if r.reasons else "")
        for r in result.rungs
    ]


class Workshop:
    def __init__(
        self, request: HarnessRequest, jobs: LadderJobs | None, log: Log = _stderr
    ) -> None:
        self.request = request
        self.jobs = jobs
        self.log = log
        self.seed_bundle = Bundle(plugins=dict(request.bundle))
        self.seed = bundle_text(self.seed_bundle)
        self.writes = frozenset(t.name for t in request.tools if t.kind == "write")
        self.results: list[JobResult] = []
        self.by_candidate: dict[str, list[JobResult]] = {}
        self.parents: dict[str, str] = {}
        self.order: list[str] = []
        self.climbs: dict[str, Climb] = {}
        self.known = known_ids(self.seed_bundle, request.active.settings.plugins)
        self.admissions: list[Admission] = []
        self.verdicts: dict[str, bool] = {}

    # --- What the round ran -------------------------------------------------------------------

    def seen(self, candidate: str, result: JobResult) -> None:
        """An episode the round ran for `candidate` (its key)."""
        self.results.append(result)
        self.by_candidate.setdefault(candidate, []).append(result)

    def selection(self, candidate: str) -> tuple[JobResult, ...]:
        """The candidate's selection episodes this attempt ran."""
        return tuple(r for r in self.by_candidate.get(candidate, ()) if r.split == "validation")

    def clusters(self) -> tuple[RoutedCluster, ...]:
        """B109.8, B109.9: the round's clusters so far, each with its surface."""
        return routed_clusters(self.results, self.writes)

    def harness_clusters(self) -> tuple[Cluster, ...]:
        return tuple(c.cluster for c in self.clusters() if c.surface == "harness_code")

    # --- Proposals ----------------------------------------------------------------------------

    def bundle(self, text: str) -> Bundle:
        found = parse_bundle(text)
        return found if isinstance(found, Bundle) else Bundle()

    def proposed(self, child: str, parent: str) -> None:
        """A bundle the coding agent submitted, and the bundle it came from."""
        self.parents.setdefault(child, parent)
        if child not in self.order:
            self.order.append(child)

    def workspace(self, parent: str) -> Workspace:
        """B109.3: the coding agent's tree for a proposal from the bundle `parent`."""
        earlier: list[Earlier] = []
        for text in self.order:
            child, before = self.bundle(text), self.bundle(self.parents.get(text, self.seed))
            names = [n for n in changed(before, child) if n in child.plugins]
            earlier.append(
                Earlier(plugins={n: child.plugins[n] for n in names}, result=self._outcome(text))
            )
        return build_workspace(
            clusters=self.clusters(),
            results=self.results,
            parent=self.bundle(parent),
            earlier=earlier,
            suites=self.request.suites,
            tools=self.request.tools,
        )

    def _outcome(self, text: str) -> str:
        climb = self.climbs.get(text)
        if climb is None:
            return "Not climbed yet."
        verdict = self.verdicts.get(text)
        admitted = (
            ""
            if verdict is None
            else "\n\nAdmitted on a second minibatch."
            if verdict
            else "\n\nNot admitted: it lost to its parent on a second minibatch."
        )
        return climb.text + admitted

    # --- The ladder and the profile -----------------------------------------------------------

    def plugins(self, text: str) -> dict[str, str] | tuple[str, ...]:
        """The plugins a candidate with this bundle runs with, or why it may run no episode
        (B109.1, B109.2). Climbed once per distinct bundle text."""
        if text == self.seed:
            return dict(self.request.active.settings.plugins)
        climb = self.climbs.get(text)
        if climb is None:
            climb = self._climb(text)
            self.climbs[text] = climb
        return climb.plugins if climb.plugins is not None else climb.reasons

    def profile(self, found: HarnessProfile, text: str) -> HarnessProfile | tuple[str, ...]:
        """The profile a checked candidate runs with: its settings, with its bundle's plugins
        (design note 109 §1); or why it runs none."""
        plugins = self.plugins(text)
        if isinstance(plugins, tuple):
            return plugins
        settings = found.settings.model_copy(update={"plugins": plugins})
        return found.model_copy(update={"settings": settings})

    def candidate_bundle(self, text: str) -> CandidateBundle | None:
        plugins = self.plugins(text)
        if isinstance(plugins, tuple):
            return None
        return CandidateBundle(bundle=dict(self.bundle(text).plugins), plugins=plugins)

    def _climb(self, text: str) -> Climb:
        child = parse_bundle(text)
        if not isinstance(child, Bundle):
            return Climb(None, (f"the bundle is not valid: {child}",), f"Not a bundle: {child}")
        parent = self.bundle(self.parents.get(text, self.seed))
        # The fast local refusal (§4) reads this attempt's clusters, so it judges only what this
        # attempt proposed; a bundle restored from a resumed round's saved state goes to the
        # ladder, whose first rung applies the same rules to every episode the round ran.
        problems = (
            proposal_problems(
                parent,
                child,
                [c.cluster for c in self.clusters()],
                frozenset(self.request.approved),
            )
            if text in self.order
            else ()
        )
        if problems:
            self.log(f"bundle refused before the ladder: {'; '.join(problems)}")
            lines = "\n".join(f"- {p}" for p in problems)
            return Climb(
                None, problems, f"Refused before the ladder (the workshop's rules):\n{lines}"
            )
        if self.jobs is None:
            return Climb(None, ("no job API to climb the ladder",), "Not climbed: no job API.")
        try:
            result = self.jobs.ladder(LadderRequest(bundle=child.plugins, parent=parent.plugins))
        except JobError as error:
            return Climb(None, (str(error),), f"Refused by control: {error}")
        rungs = "\n".join(_rungs(result))
        if not result.passed:
            failed = next((r for r in result.rungs if not r.passed), None)
            reasons = result.reasons or (failed.reasons if failed is not None else ())
            why = (f"failed at the {failed.rung} rung" if failed else "failed the ladder",)
            self.log(f"bundle failed the ladder: {'; '.join((*why, *reasons))}")
            return Climb(None, (*why, *reasons), f"Failed the ladder:\n{rungs}")
        merged = merged_plugins(
            self.request.active.settings.plugins,
            self.seed_bundle,
            child,
            result.plugins,
            self.known,
        )
        if isinstance(merged, str):
            return Climb(None, (merged,), f"Passed the ladder, but {merged}")
        self.known = known_ids(child, merged, self.known)
        self.log(f"bundle passed every offline rung: {', '.join(changed(parent, child))}")
        return Climb(merged, (), f"Passed every offline rung:\n{rungs}")

    # --- Admission ----------------------------------------------------------------------------

    def cluster_tasks(self, child: str, parent: str) -> tuple[str, ...]:
        """The tasks (`department/task`) of the cluster the child's changed plugin cites."""
        before, after = self.bundle(parent), self.bundle(child)
        cited = {
            p.manifest.cluster.id
            for n in changed(before, after)
            if (p := after.plugins.get(n)) is not None and p.manifest.cluster is not None
        }
        return tuple(t for c in self.clusters() if c.cluster.id in cited for t in c.cluster.tasks)

    def admitted(self, child: str, decision: Admission) -> None:
        self.admissions.append(decision)
        self.verdicts[child] = decision.admitted
        verdict = "admitted" if decision.admitted else "not admitted"
        self.log(
            f"second minibatch {', '.join(decision.second) or 'empty'}: parent "
            f"{sum(decision.parent):g}, child {sum(decision.child):g}: {verdict}"
        )
