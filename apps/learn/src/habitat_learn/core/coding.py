"""The coding agent's loop, its pure parts (design note 109 §5). Pure.

The agent answers each turn with one action, a JSON object: `list(dir)`, `read(path)`,
`write(path, text)` (into `draft/<name>/plugin.py` or `draft/<name>/manifest.json` only),
`check()` and `submit()`. It has no shell and executes nothing: `check` is the static check and
the manifest check on the draft (note 108 §1), with the workshop's refusals (§4), so a draft that
would fail the ladder's first rung is never submitted. A turn without an action, or the eighth
turn, ends the loop (B109.4); a loop that submits nothing answers no child.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, cast

from habitat_core.domain import ToolSpec, Value
from habitat_core.plugin_kinds import Manifest
from habitat_core.plugins import Plugin, plugin_from_source, source_problems
from habitat_core.weakness import Cluster, allowed_kinds
from habitat_core.workshop import Bundle, BundlePlugin, changed, proposal_problems
from pydantic import ValidationError

from habitat_learn.core.workspace import Workspace, cluster_path

TURN_LIMIT = 8
WRITE_LIMIT = 20_000
READ_LIMIT = 12_000
DRAFT = "draft"
DRAFT_FILES = ("plugin.py", "manifest.json")
TOOLS = ("list", "read", "write", "check", "submit")
FENCED = re.compile(r"```[A-Za-z]*\s*\n?(.*?)```", re.DOTALL)
Message = dict[str, str]


class Action(Value):
    """One action: its tool, the path or directory it names, and the text it writes."""

    tool: Literal["list", "read", "write", "check", "submit"]
    path: str = ""
    text: str = ""


@dataclass(frozen=True)
class Loop:
    """The loop so far: the chat it sends, its draft, what each action answered, how many turns
    the model took, and its submission (a checked child bundle) once it made one."""

    workspace: Workspace
    parent: Bundle
    clusters: tuple[Cluster, ...]
    approved: frozenset[str]
    department_tools: frozenset[str] | None
    messages: tuple[Message, ...]
    draft: Mapping[str, str]
    observations: tuple[str, ...] = ()
    turns: int = 0
    ended: bool = False
    submitted: Bundle | None = None


def _objects(text: str) -> list[str]:
    """Candidate JSON texts in an answer: its fenced blocks, itself, and its outermost braces."""
    found = [m.group(1).strip() for m in FENCED.finditer(text)]
    stripped = text.strip()
    start, end = stripped.find("{"), stripped.rfind("}")
    return [*found, stripped, *((stripped[start : end + 1],) if 0 <= start < end else ())]


def parse_action(text: str) -> Action | str | None:
    """The answer's action; text saying why it cannot be one when it names a tool wrongly;
    none when it holds no action at all."""
    for candidate in _objects(text):
        try:
            found: object = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if not isinstance(found, dict) or "tool" not in found:
            continue
        raw = cast("dict[str, object]", found)
        fields = {"path": raw.get("dir", raw.get("path", "")), **raw}
        fields.pop("dir", None)
        written = fields.get("text")
        if written is not None and not isinstance(written, str):
            # A manifest written as a JSON object rather than as its text.
            fields["text"] = json.dumps(written, indent=2)
        try:
            return Action.model_validate(fields)
        except ValidationError as error:
            first = error.errors()[0]
            where = ".".join(str(p) for p in first["loc"])
            return (
                f"refused: an action is one of {', '.join(TOOLS)} with its arguments "
                f"({where}: {first['msg']})"
            )
    return None


def _parts(path: str) -> list[str] | None:
    """A workspace path's parts; none when it climbs or is absolute."""
    parts = [p for p in path.strip().split("/") if p not in ("", ".")]
    if path.strip().startswith("/") or ".." in parts:
        return None
    return parts


def draft_problem(path: str) -> str | None:
    """Why a write may not go to `path`: writes go to the draft's two files only."""
    parts = _parts(path)
    if parts is None or len(parts) != 3 or parts[0] != DRAFT or parts[2] not in DRAFT_FILES:
        return (
            f"refused: writes go under {DRAFT}/ only, as {DRAFT}/<name>/plugin.py or "
            f"{DRAFT}/<name>/manifest.json; {path} is read-only or outside it"
        )
    return None


def files(loop: Loop) -> dict[str, str]:
    """The tree the agent sees: the workspace and its draft."""
    return {**loop.workspace.files, **loop.draft}


def listing(tree: Mapping[str, str], directory: str) -> str:
    parts = _parts(directory)
    if parts is None:
        return f"no such directory: {directory}"
    prefix = "/".join(parts)
    below = [p for p in sorted(tree) if not prefix or p.startswith(prefix + "/")]
    if not below:
        return f"no such directory: {directory or '.'}"
    depth = len(parts)
    entries = sorted(
        {"/".join(p.split("/")[depth:][:1]) + ("/" if p.count("/") > depth else "") for p in below}
    )
    return f"{prefix or '.'}/\n" + "\n".join(f"- {e}" for e in entries)


def reading(tree: Mapping[str, str], path: str) -> str:
    parts = _parts(path)
    text = tree.get("/".join(parts)) if parts is not None else None
    if text is None:
        return f"no such file: {path}"
    return text if len(text) <= READ_LIMIT else f"{text[:READ_LIMIT]}\n[... clipped]"


def draft_plugins(draft: Mapping[str, str]) -> tuple[str, ...]:
    return tuple(sorted({p.split("/")[1] for p in draft}))


def check_draft(
    draft: Mapping[str, str],
    parent: Bundle,
    clusters: Sequence[Cluster],
    approved: frozenset[str] = frozenset(),
    department_tools: frozenset[str] | None = None,
) -> tuple[Bundle | None, tuple[str, ...]]:
    """The child bundle the draft makes, and why it may not be submitted: the static check and
    the manifest's (note 108 §1), and the workshop's refusals (note 109 §4)."""
    names = draft_plugins(draft)
    if len(names) != 1:
        held = f"the draft holds {', '.join(names)}" if names else "the draft holds no plugin"
        return None, (f"a proposal changes one plugin; {held}",)
    (name,) = names
    source = draft.get(f"{DRAFT}/{name}/plugin.py")
    text = draft.get(f"{DRAFT}/{name}/manifest.json")
    missing = [
        f"{DRAFT}/{name}/{file} is missing"
        for file, found in (("plugin.py", source), ("manifest.json", text))
        if found is None
    ]
    if source is None or text is None:
        return None, tuple(missing)
    try:
        manifest = Manifest.model_validate_json(text)
    except ValidationError as error:
        return None, tuple(
            f"manifest.json: {'.'.join(str(p) for p in e['loc']) or 'the manifest'}: {e['msg']}"
            for e in error.errors()
        )
    plugin = plugin_from_source(name, source, manifest)
    if not isinstance(plugin, Plugin):
        return None, (plugin.message,)
    static = tuple(p.render() for p in source_problems(plugin, department_tools))
    child = Bundle(plugins={**parent.plugins, name: BundlePlugin(source=source, manifest=manifest)})
    if not changed(parent, child):
        return None, (*static, f"the draft changes nothing: {name} is the parent's as it is")
    problems = (*static, *proposal_problems(parent, child, clusters, approved))
    return (None if problems else child), problems


def _answer(loop: Loop, action: Action) -> tuple[Loop, str]:
    """What one action does to the loop, and what it answers."""
    match action.tool:
        case "list":
            return loop, listing(files(loop), action.path)
        case "read":
            return loop, reading(files(loop), action.path)
        case "write":
            refused = draft_problem(action.path)
            if refused is not None:
                return loop, refused
            if len(action.text) > WRITE_LIMIT:
                return loop, f"refused: a file is at most {WRITE_LIMIT} characters"
            path = "/".join(_parts(action.path) or ())
            draft = {**loop.draft, path: action.text}
            return replace(loop, draft=draft), f"wrote {path} ({len(action.text)} characters)"
        case "check":
            child, problems = _checked(loop)
            if problems or child is None:
                return loop, "check failed:\n" + "\n".join(f"- {p}" for p in problems)
            return loop, f"check passed: the draft changes {', '.join(changed(loop.parent, child))}"
        case "submit":
            child, problems = _checked(loop)
            if problems or child is None:
                return loop, "submission refused, the check found:\n" + "\n".join(
                    f"- {p}" for p in problems
                )
            return replace(loop, submitted=child, ended=True), "submitted"


def _checked(loop: Loop) -> tuple[Bundle | None, tuple[str, ...]]:
    return check_draft(loop.draft, loop.parent, loop.clusters, loop.approved, loop.department_tools)


def step(loop: Loop, answer: str) -> Loop:
    """B109.4: one model turn. The answer's action is done and answered; a turn without an
    action, a submission, or the eighth turn ends the loop."""
    turns = loop.turns + 1
    messages = (*loop.messages, {"role": "assistant", "content": answer})
    found = parse_action(answer)
    if found is None:
        return replace(loop, messages=messages, turns=turns, ended=True)
    if isinstance(found, str):
        after, observed = loop, found
    else:
        after, observed = _answer(loop, found)
    ended = after.ended or turns >= TURN_LIMIT
    left = TURN_LIMIT - turns
    note = "" if ended else f"\n\n({left} turn{'s' if left != 1 else ''} left)"
    return replace(
        after,
        messages=(*messages, {"role": "user", "content": observed + note}),
        observations=(*after.observations, observed),
        turns=turns,
        ended=ended,
    )


SYSTEM = f"""You are the workshop's coding agent (Habitat design note 109). You write one
version 2 plugin for an agent's harness that fixes one failure cluster routed to harness code:
a minimal change, one plugin, a manifest that cites the cluster. You work in a read-only
workspace and never run code.

Workspace:
- protocol.md: the plugin protocol (hooks, events, decisions, state, the broker, the static check)
- kinds.md: the kinds, the hooks each may define, the manifest's fields
- tools.md: the department's tools and which of them write
- clusters/: each failure cluster routed to harness code, with three records
- traces/: the train conversations of those clusters
- bundle/<name>/plugin.py and manifest.json: the parent's plugins
- candidates/<n>/ and results/<n>.md: earlier proposals of this round and what became of them
- suites/<name>/: the people's suites for plugins

Answer every turn with exactly one action, a JSON object in a ```json block:
- {{"tool": "list", "dir": "clusters"}}
- {{"tool": "read", "path": "clusters/<file>.md"}}
- {{"tool": "write", "path": "draft/<name>/plugin.py", "text": "<the module's source>"}}
- {{"tool": "write", "path": "draft/<name>/manifest.json", "text": "<the manifest as JSON>"}}
- {{"tool": "check"}}
- {{"tool": "submit"}}

Rules:
- One plugin per proposal: add a plugin, or rewrite one of bundle/ under its own name. A plugin a
  person approved is theirs: never rewrite it.
- The manifest's cluster names one cluster's id exactly as its file states it, and train
  episodes of that cluster; predicts.fixes names the episodes you expect to fix.
- Its kind is one its cluster allows.
- A submission that fails the check is refused. A turn without an action ends your work; you
  have at most {TURN_LIMIT} turns. Submitting nothing leaves the parent's plugins as they are."""


def brief(
    clusters: Sequence[Cluster],
    parent: Bundle,
    approved: Sequence[str],
    tools: Sequence[ToolSpec],
) -> str:
    """The first turn's text: the clusters to fix, the parent's plugins, the tools."""
    lines = ["Failure clusters routed to harness code, by support:"]
    lines.extend(
        f"- cluster {c.id}; support {c.support}; kinds {', '.join(sorted(allowed_kinds(c)))}; "
        f"train episodes {', '.join(c.episodes)}; file {cluster_path(c)}"
        for c in clusters
    )
    names = ", ".join(sorted(parent.plugins)) or "none"
    lines.extend(
        (
            "",
            f"The parent's plugins: {names}.",
            f"Plugins a person approved: {', '.join(sorted(approved)) or 'none'}.",
            "The department's tools: "
            + (", ".join(f"{t.name} ({t.kind})" for t in tools) or "see tools.md")
            + ".",
            "",
            "Choose one cluster, read its records and traces, draft one plugin, check it and "
            "submit it.",
        )
    )
    return "\n".join(lines)


def start(
    workspace: Workspace,
    parent: Bundle,
    clusters: Sequence[Cluster],
    approved: Sequence[str] = (),
    tools: Sequence[ToolSpec] = (),
) -> Loop:
    """A loop over the harness-code `clusters`, before its first turn."""
    first = brief(clusters, parent, approved, tools)
    return Loop(
        workspace=workspace,
        parent=parent,
        clusters=tuple(clusters),
        approved=frozenset(approved),
        department_tools=frozenset(t.name for t in tools) if tools else None,
        messages=({"role": "system", "content": SYSTEM}, {"role": "user", "content": first}),
        draft={},
    )
