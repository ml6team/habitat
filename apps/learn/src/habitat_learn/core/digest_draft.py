"""A model's first draft of a department's policy digest (design note 107 §6). Pure.

The prompt shows the policy's clauses with the ids the coverage check names them by, and the
kinds a rule may have. The answer is read back as a digest of the current policy text; a draft
that fails the coverage check carries the check's report as its problems, for the person who
edits it. A draft is never registered.
"""

from collections.abc import Sequence
from typing import get_args

from habitat_core.digest import (
    RULE_LIMIT,
    RULE_TEXT_LIMIT,
    PolicyDigest,
    RuleKind,
    coverage,
    coverage_lines,
    policy_clauses,
    policy_digest_of,
)
from habitat_core.episodes import Usage
from habitat_core.learning import DigestDraft
from pydantic import ValidationError

from habitat_learn.core.answers import json_object

KINDS: dict[str, str] = {
    "precondition": "what must hold before the agent may act",
    "action": "what the agent does, and how",
    "confirmation": "what the agent must confirm with the customer before it acts",
    "limit": "a bound the agent may not exceed",
    "handoff": "when the agent hands the customer to a person",
}


def digest_prompt(department: str, policy: str) -> str:
    """The digest draft's prompt: the clauses with their ids, the rule kinds, the answer."""
    clauses = "\n".join(f"- {c.id}: {c.text}" for c in policy_clauses(policy))
    kinds = "\n".join(f"- {kind}: {KINDS[kind]}" for kind in get_args(RuleKind))
    return f"""Write a digest of the {department} department's policy for a customer service \
agent: the policy as short rules with ids, each citing the clauses it rests on. The agent reads \
the digest beside the policy, never instead of it, and a person reviews the digest before it is \
used.

### The policy's clauses

{clauses or "- none"}

### Rule kinds

{kinds}

### Answer

Answer with one JSON object inside one ``` block, and nothing else:
{{"rules": [{{"id": "R1", "kind": "...", "text": "...", "clauses": ["..."]}}], \
"background": ["..."]}}
Rule ids are R1, R2 and so on, each used once. Each rule has one kind from the list above, a \
text under {RULE_TEXT_LIMIT} characters that keeps the policy's own values (amounts, days, \
conditions) exactly, and cites at least one clause by its id. Every clause is cited by a rule \
or listed in "background" when it states no rule (an introduction, a definition). At most \
{RULE_LIMIT} rules."""


def read_digest(
    department: str, policy: str, answer: str, usage: Sequence[Usage] = ()
) -> DigestDraft:
    """The answer as a draft of the current policy's digest, with the coverage check's report
    as its problems when it does not pass; without a readable digest, why not."""

    def draft(digest: PolicyDigest | None, problems: Sequence[str]) -> DigestDraft:
        return DigestDraft(
            department=department,
            digest=digest,
            text=answer,
            problems=tuple(problems),
            usage=tuple(usage),
        )

    found = json_object(answer)
    if found is None:
        return draft(None, ("the answer holds no JSON object",))
    try:
        digest = PolicyDigest.model_validate(
            {
                "policy": policy_digest_of(policy),
                "rules": found.get("rules"),
                "background": found.get("background") or [],
            }
        )
    except ValidationError as error:
        return draft(
            None,
            tuple(
                f"not a digest: {'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
                for e in error.errors()
            ),
        )
    checked = coverage(digest, policy)
    return draft(digest, () if checked.passed else coverage_lines(checked))
