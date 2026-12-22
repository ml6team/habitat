"""The curator's prompt (design note 107 §4, §7). Pure.

The curator is one reflection call. It reads the parent's playbook (ids, scopes, texts,
citations and counters), train records that carry their episode ids, the agent's departments
and the digest's rules, and answers with a JSON list of add, update and delete operations,
never a playbook: ACE's lesson is that a whole rewrite collapses a context. `merge` in
`habitat_core.playbook` applies the operations; the episodes shown are the only evidence an
operation may cite.
"""

from collections.abc import Mapping, Sequence
from typing import cast

from habitat_core.context import ITEM_LIMIT, PlaybookItem, scope_label
from habitat_core.digest import PolicyDigest, rules_text

Record = Mapping[str, object]


def evidence(records: Sequence[Record]) -> frozenset[str]:
    """The episode ids of the records the curator is shown: what its operations may cite."""
    return frozenset(str(r["Episode"]) for r in records if "Episode" in r)


def digest_rules(digests: Mapping[str, PolicyDigest]) -> frozenset[str]:
    """Every rule id the context's digests hold: the rules an item may cite."""
    return frozenset(rule.id for digest in digests.values() for rule in digest.rules)


def item_line(item: PlaybookItem) -> str:
    rules = f"; rules {', '.join(item.rules)}" if item.rules else ""
    return (
        f"- {item.id} ({item.type}; {scope_label(item.scope)}; source {item.source}; "
        f"helpful {item.helpful}, harmful {item.harmful}; episodes {', '.join(item.episodes)}"
        f"{rules}): {item.text}"
    )


def _render(value: object, level: int) -> str:
    """A record's value as markdown, the way GEPA renders a module's records."""
    if isinstance(value, Mapping):
        found = ""
        for key, inner in cast(Mapping[object, object], value).items():
            found += f"{'#' * level} {key}\n{_render(inner, min(level + 1, 6))}"
        return found or "\n"
    return f"{str(value).strip()}\n\n"


def records_text(records: Sequence[Record]) -> str:
    return "\n\n".join(
        f"# Example {n}\n" + "".join(f"## {key}\n{_render(v, 3)}" for key, v in record.items())
        for n, record in enumerate(records, start=1)
    )


def curator_prompt(
    playbook: Sequence[PlaybookItem],
    records: Sequence[Record],
    departments: Sequence[str],
    digests: Mapping[str, PolicyDigest],
    preamble: str | None = None,
) -> str:
    """The curator's prompt; the config's reflection preamble goes first, as for a module."""
    rules = (
        "\n".join(f"{dept}:\n{rules_text(digest)}" for dept, digest in sorted(digests.items()))
        if digests
        else "The agent has no policy digest: cite no rules."
    )
    items = "\n".join(item_line(i) for i in playbook) or "The playbook is empty."
    prompt = f"""I keep a playbook for a customer service agent: short items it reads before it \
acts, each a strategy, a pitfall or a tool recipe, scoped to one of its departments and \
optionally narrowed to one process (triage's label for the customer's need) and one tool. You \
curate it. You never rewrite the playbook: you answer with operations on the playbook's items, \
and a deterministic merge applies them.

### The agent's departments

{chr(10).join(f"- {d}" for d in departments) or "- none"}

### The policy digest's rules

{rules}

### The playbook

{items}

### Train episodes

The following are episodes the agent played with this playbook, each with its episode id, the \
conversation and feedback on how the agent's work could be better:
```
{records_text(records)}
```

### Answer

Answer with a JSON list of operations inside one ``` block, and nothing else. Each operation is \
one of:
- {{"op": "add", "type": "strategy" | "pitfall" | "recipe", "scope": {{"department": "...", \
"process": "...", "tool": "..."}}, "text": "...", "episodes": ["..."], "rules": ["..."]}}: a new \
item; the scope's process and tool are optional.
- {{"op": "update", "id": "...", "text": "...", "episodes": ["..."]}}: a better text for an item.
- {{"op": "delete", "id": "...", "reason": "..."}}: an item that misleads the agent.

Every add and update cites, by id, the episodes above that show it; one that cites none of them \
is dropped. Cite only the rules listed above. Scope an item to one of the agent's departments. \
Keep each text under {ITEM_LIMIT} characters, one lesson per item, general enough to help with \
the next customer. An item whose source is person is a person's: never update or delete it. \
Never answer with the whole playbook. Prefer a few precise operations to many; an empty list [] \
changes nothing."""
    return prompt if preamble is None else f"{preamble}\n\n{prompt}"
