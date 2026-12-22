# pyright: reportUnknownMemberType=false, reportMissingTypeStubs=false
"""Each component's proposal at GEPA's proposal seam (design note 107 §7).

The adapter owns proposals (`propose_new_texts`), so every component is proposed its own way:
- a module: GEPA's own instruction proposal over the module's records, with the config's
  preamble, exactly as GEPA's default reflection makes it;
- `tool_guides`: the same proposal over the guides as a JSON object, with the agent's tools and
  each record's tool errors; the answer keeps guides for the agent's tools only;
- `playbook`: the curator's deltas, merged deterministically with the counts its lineage has not
  absorbed;
- `exemplars`: the bootstrapped selection over the round's passing train demonstrations, with
  no model call.

Every model call goes through the round's reflection model, which control admits first (design
note 103). A section whose proposal changes nothing proposes no child, so no episode is spent
on it; a module's proposal is GEPA's, whatever it is.
"""

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from gepa.strategies.instruction_proposal import InstructionProposalSignature
from habitat_core.context import Exemplar
from habitat_core.exemplars import next_exemplars
from habitat_core.learning import ContextRequest
from habitat_core.playbook import ItemCount, merge, parse_deltas

from habitat_learn.core.curator import curator_prompt, digest_rules, evidence
from habitat_learn.core.guides import guides_template, read_guides
from habitat_learn.core.sections import (
    exemplars_of,
    exemplars_text,
    guides_text,
    playbook_of,
    playbook_text,
)

Log = Callable[[str], None]
Record = Mapping[str, Any]
Reflect = Callable[[Any], str]


class Absorbing(Protocol):
    """The round's paired ledger as the curator sees it (design note 107 §4)."""

    def pending(self, playbook: str) -> tuple[ItemCount, ...]: ...

    def absorb(self, playbook: str) -> None: ...


def reflection_template(preamble: str | None) -> str | None:
    """GEPA's reflection template under a `gepa` config (note 048): the preamble before GEPA's
    own template, whose placeholders stay; none passes no template, so GEPA uses its default
    exactly as before Phase 7."""
    if preamble is None:
        return None
    return f"{preamble}\n\n{InstructionProposalSignature.default_prompt_template}"


def _rendered(current: str, records: Sequence[Record], template: str | None) -> Any:
    return InstructionProposalSignature.prompt_renderer(
        {
            "current_instruction_doc": current,
            "dataset_with_feedback": list(records),
            "prompt_template": template,
        }
    )


class Proposals:
    """The round's proposals per component; `reflect` is the round's reflection model."""

    def __init__(
        self, request: ContextRequest, reflect: Reflect, ledger: Absorbing, log: Log
    ) -> None:
        self.request = request
        self.reflect = reflect
        self.ledger = ledger
        self.log = log
        self.template = reflection_template(request.reflection_preamble)

    def propose(
        self,
        candidate: Mapping[str, str],
        dataset: Mapping[str, Sequence[Record]],
        components: Sequence[str],
        pool: Sequence[Exemplar],
    ) -> dict[str, str]:
        """New texts for the components GEPA asks for; a component without one is left out."""
        found: dict[str, str] = {}
        for component in components:
            records = list(dataset.get(component, ()))
            match component:
                case "tool_guides":
                    text = self._guides(candidate[component], records)
                case "playbook":
                    text = self._playbook(candidate[component], records)
                case "exemplars":
                    text = self._exemplars(candidate[component], pool)
                case _:
                    text = self._module(candidate[component], records)
            self.log(f"proposed {component}" + ("" if text is not None else ": no change"))
            if text is not None:
                found[component] = text
        return found

    def _module(self, current: str, records: Sequence[Record]) -> str | None:
        """GEPA's default reflection for one component (`StatelessReflectionLM`): no records,
        no proposal; else one call on the rendered prompt, and the text in its ``` block."""
        if not records:
            return None
        answer = self.reflect(_rendered(current, records, self.template))
        return InstructionProposalSignature.output_extractor(answer.strip())["new_instruction"]

    def _guides(self, current: str, records: Sequence[Record]) -> str | None:
        if not records:
            return None
        template = guides_template(self.request.tools, self.request.reflection_preamble)
        answer = self.reflect(_rendered(current, records, template))
        found = read_guides(answer, frozenset(t.name for t in self.request.tools))
        if found is None:
            self.log("tool guides: the answer holds no JSON object; the parent's guides stay")
            return None
        for line in found.dropped:
            self.log(f"tool guides: dropped {line}")
        text = guides_text(found.guides)
        return text if text != current else None

    def _playbook(self, current: str, records: Sequence[Record]) -> str | None:
        """The curator's deltas over the parent's items, merged (design note 107 §4)."""
        if not records:
            return None
        items = playbook_of(current)
        active = self.request.active
        prompt = curator_prompt(
            items,
            records,
            self.request.departments,
            active.digests,
            self.request.reflection_preamble,
        )
        parsed = parse_deltas(self.reflect(prompt))
        merged = merge(
            items,
            parsed.deltas,
            evidence=evidence(records),
            departments=frozenset(self.request.departments),
            rules=digest_rules(active.digests),
            counts=self.ledger.pending(current),
        )
        for line in (*parsed.problems, *merged.dropped):
            self.log(f"playbook: dropped {line}")
        for line in (*merged.pruned, *merged.flagged):
            self.log(f"playbook: {line}")
        if not merged.applied:
            return None
        self.log(f"playbook: {'; '.join(merged.applied)}")
        text = playbook_text(merged.playbook)
        self.ledger.absorb(text)
        return text

    def _exemplars(self, current: str, pool: Sequence[Exemplar]) -> str | None:
        """Bootstrapped selection (design note 107 §5): no model call."""
        chosen = next_exemplars(exemplars_of(current), pool)
        text = exemplars_text(chosen)
        return text if text != current else None
