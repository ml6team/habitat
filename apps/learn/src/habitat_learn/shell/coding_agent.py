"""The coding agent: GEPA's `reflection_strategy` for a harness round that searches code
(design note 109 §5; ADR plugins).

A `ReflectionLM` (GEPA 0.1.4), so GEPA's lineage, budget and acceptance hold:
- for the `settings` component it is GEPA's own reflection, `StatelessReflectionLM` with the
  template `optimize_anything` builds from the round's objective and background, over the
  round's admitted reflection model: the prompt and the parsing are GEPA's, unchanged;
- for the `bundle` component it runs a loop of at most 8 calls on the coding model (`reflect.code`,
  every call admitted on the meter like any reflection call, note 103) over a read-only workspace
  of train evidence (`core/workspace.py`); its actions are pure (`core/coding.py`). A submitted
  child becomes the component's new text; a loop that submits nothing proposes nothing, so GEPA
  spends no episode on an unchanged child.
"""

# pyright: reportUnknownMemberType=false, reportMissingTypeStubs=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false

import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from gepa.proposer.reflective_mutation.reflection_lm import ReflectionLM, ReflectionProposal
from habitat_core.workshop import bundle_text

from habitat_learn.core.coding import Loop, start, step
from habitat_learn.shell.models import TextModel
from habitat_learn.shell.workshop import Workshop

Log = Callable[[str], None]
BUNDLE = "bundle"


def _stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


class CodingAgent:
    """`settings` is GEPA's own reflection for every other component (none: they propose
    nothing); `code` is the round's admitted model on the coding endpoint. `last` is the last
    loop it ran, for its log and for tests."""

    def __init__(
        self,
        workshop: Workshop,
        code: TextModel,
        settings: ReflectionLM | None,
        log: Log = _stderr,
    ) -> None:
        self.workshop = workshop
        self.code = code
        self.settings = settings
        self.log = log
        self.last: Loop | None = None

    def reflect(
        self,
        candidate: dict[str, str],
        reflective_dataset: Mapping[str, Sequence[Mapping[str, Any]]],
        components_to_update: list[str],
    ) -> tuple[ReflectionProposal, "CodingAgent"]:
        proposal = ReflectionProposal(new_texts={})
        for component in components_to_update:
            if component == BUNDLE:
                self._bundle(candidate[BUNDLE], proposal)
                continue
            if self.settings is None:
                continue
            found, self.settings = self.settings.reflect(candidate, reflective_dataset, [component])
            proposal.new_texts.update(found.new_texts)
            proposal.prompts.update(found.prompts)
            proposal.raw_lm_outputs.update(found.raw_lm_outputs)
        return proposal, self

    def _bundle(self, parent: str, proposal: ReflectionProposal) -> None:
        clusters = self.workshop.harness_clusters()
        if not clusters:
            self.log("coding agent: no cluster is routed to harness code; the bundle stays")
            self.last = None
            return
        request = self.workshop.request
        loop = start(
            self.workshop.workspace(parent),
            self.workshop.bundle(parent),
            clusters,
            request.approved,
            request.tools,
        )
        while not loop.ended:
            loop = step(loop, self.code([dict(m) for m in loop.messages]))
        self.last = loop
        proposal.prompts[BUNDLE] = [dict(m) for m in loop.messages]
        answers = [m["content"] for m in loop.messages if m["role"] == "assistant"]
        proposal.raw_lm_outputs[BUNDLE] = answers[-1] if answers else ""
        proposal.metadata["coding:turns"] = loop.turns
        if loop.submitted is None:
            self.log(f"coding agent: {loop.turns} turns, nothing submitted; the bundle stays")
            return
        child = bundle_text(loop.submitted)
        self.workshop.proposed(child, parent)
        self.log(f"coding agent: {loop.turns} turns, a child submitted")
        proposal.new_texts[BUNDLE] = child
