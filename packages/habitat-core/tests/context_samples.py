"""Small builders for context v2's sections, shared by its step definitions (design note 107)."""

from habitat_core.context import AgentContext, Exemplar, ExemplarStep, PlaybookItem, Scope
from habitat_core.digest import PolicyDigest, PolicyRule

AGENT = "ava"
HARNESS = "habitat.dspy_react"
INSTRUCTIONS = {"triage": "Name what the customer needs.", "resolve": "Follow the policy."}


def item(
    item_id: str = "p1",
    text: str = "Look up the order before cancelling it.",
    *,
    source: str = "reflection",
    department: str = "retail",
    process: str | None = None,
    tool: str | None = None,
    episodes: tuple[str, ...] = ("e0",),
    helpful: int = 0,
    harmful: int = 0,
    kind: str = "strategy",
) -> PlaybookItem:
    return PlaybookItem.model_validate(
        {
            "id": item_id,
            "type": kind,
            "scope": {"department": department, "process": process, "tool": tool},
            "text": text,
            "source": source,
            "episodes": list(episodes),
            "helpful": helpful,
            "harmful": harmful,
        }
    )


def exemplar(
    exemplar_id: str = "e-1a2b3c4d",
    tools: tuple[str, ...] = ("find_user", "get_order"),
    *,
    department: str = "retail",
    process: str | None = None,
    request: str = "Please cancel my order.",
    episode: str = "t1",
) -> Exemplar:
    return Exemplar(
        id=exemplar_id,
        scope=Scope(department=department, process=process),
        request=request,
        steps=tuple(ExemplarStep(tool=t, arguments="{}") for t in tools),
        closing="Done.",
        episode=episode,
    )


def digest(policy: str = "sha256:" + "0" * 64) -> PolicyDigest:
    return PolicyDigest(
        policy=policy,
        rules=(
            PolicyRule(
                id="R1",
                kind="confirmation",
                text="Ask the user to confirm before cancelling.",
                clauses=("cancel.1",),
            ),
        ),
    )


def context(**sections: object) -> AgentContext:
    return AgentContext.model_validate(
        {"agent": AGENT, "harness": HARNESS, "instructions": dict(INSTRUCTIONS), **sections}
    )
