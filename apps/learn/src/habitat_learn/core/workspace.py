"""The coding agent's workspace: a read-only file tree built in memory (design note 109 §5). Pure.

- `protocol.md`, `kinds.md`, `tools.md`: protocol v2, the kinds' grammar and the manifest's
  fields, the department's tools;
- `clusters/<id>.md`: each harness-code cluster: signature, support, episode ids, three records;
- `traces/<episode>.md`: those clusters' train conversations, clipped as reflection's are;
- `bundle/<name>/plugin.py`, `manifest.json`: the parent's plugins;
- `candidates/<n>/<name>/...`, `results/<n>.md`: the round's earlier proposals and their climbs;
- `suites/<name>/<name>.feature`: the people's suites (public).

B109.3: it is built only from what the round may show: train episodes of clusters routed to
harness code, the people's suites, the parent's plugins and the round's own proposals. It never
holds a selection, held-out or sealed trace, a cluster routed elsewhere, the reward file, the
grader or the sealed properties: none of them is an input.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from habitat_core.domain import ToolSpec, Value
from habitat_core.learning import JobResult, RoutedCluster
from habitat_core.plugin_kinds import (
    CALLERS,
    PROVIDERS,
    RESERVED,
    STATE_LIMIT,
    WRITERS,
    Manifest,
)
from habitat_core.plugin_rules import ALLOWED, KIND_HOOKS, PARAMETERS_V2
from habitat_core.weakness import Cluster, allowed_kinds
from habitat_core.workshop import Bundle, BundlePlugin

from habitat_learn.core.reflective import conversation, feedback

RECORDS = 3


@dataclass(frozen=True)
class Workspace:
    """Path to text. Nothing in it is ever executed."""

    files: Mapping[str, str]


class Earlier(Value):
    """An earlier proposal of the round: the plugins it changed and what became of it."""

    plugins: dict[str, BundlePlugin]
    result: str


def slug(cluster_id: str) -> str:
    """A cluster's file name: its id, with its parts joined by dots."""
    return cluster_id.replace("/", ".")


def cluster_path(cluster: Cluster) -> str:
    return f"clusters/{slug(cluster.id)}.md"


def manifest_text(manifest: Manifest) -> str:
    return json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"


def _plugin_files(prefix: str, plugins: Mapping[str, BundlePlugin]) -> dict[str, str]:
    return {
        path: text
        for name, plugin in sorted(plugins.items())
        for path, text in (
            (f"{prefix}/{name}/plugin.py", plugin.source),
            (f"{prefix}/{name}/manifest.json", manifest_text(plugin.manifest)),
        )
    }


def _where(result: JobResult) -> str:
    task = result.archive.record.task
    return f"{task.department} task {task.id}"


def trace_text(result: JobResult) -> str:
    return (
        f"# Episode {result.episode_id}: {_where(result)} (train)\n\n"
        f"## Conversation\n\n{conversation(result)}\n\n## Feedback\n\n{feedback(result)}\n"
    )


def cluster_text(cluster: Cluster, records: Sequence[JobResult]) -> str:
    found = cluster.signature
    kinds = ", ".join(sorted(allowed_kinds(cluster)))
    chain = " -> ".join(cluster.chain)
    lines = [
        f"# Cluster {cluster.id}",
        "",
        f"- Signature: check {found.check}, behaviour {found.behaviour}, "
        f"mechanism {found.mechanism}",
        f"- Support: {cluster.support} train episodes",
        f"- Tasks: {', '.join(cluster.tasks)}",
        f"- Episodes: {', '.join(cluster.episodes)}",
        f"- Kinds a proposal for it may be: {kinds}",
        *((f"- The read chain most of its episodes repeat: {chain}",) if chain else ()),
        f"- Traces: {', '.join(f'traces/{e}.md' for e in cluster.episodes)}",
        "",
        "## Three records",
    ]
    for result in records[:RECORDS]:
        lines.extend(
            (
                "",
                f"### {result.episode_id} ({_where(result)})",
                "",
                conversation(result),
                "",
                f"Feedback: {feedback(result)}",
            )
        )
    return "\n".join(lines) + "\n"


def tools_text(tools: Sequence[ToolSpec]) -> str:
    lines = ["# The department's tools", ""]
    for tool in tools:
        lines.extend(
            (
                f"## {tool.name} ({tool.kind})",
                "",
                tool.description,
                "",
                f"Parameters: {json.dumps(tool.parameters, sort_keys=True)}",
                "",
            )
        )
    if not tools:
        lines.append("The round named no tools.")
    return "\n".join(lines)


def kinds_text() -> str:
    """The closed grammar of kinds and the manifest's fields (design note 108 §1)."""
    rows = "\n".join(
        f"| `{kind}` | {', '.join(f'`{h}`' for h in hooks)} | "
        f"{'yes' if kind in CALLERS else 'no'} | {'yes' if kind in PROVIDERS else 'no'} | "
        f"{'one, declared' if kind in WRITERS else 'no'} |"
        + (" reserved: refused in this version" if kind in RESERVED else "")
        for kind, hooks in KIND_HOOKS.items()
    )
    parameters = ", ".join(f"`{h}` takes {n}" for h, n in PARAMETERS_V2.items())
    schema = json.dumps(Manifest.model_json_schema(), indent=2, sort_keys=True)
    return f"""# Kinds and manifests (protocol version 2)

A plugin's module defines exactly the hooks its manifest's kind allows: no other hook.

| Kind | Hooks | Calls tools through the broker | Offers tools | Writes |
|---|---|---|---|---|
{rows}

Hooks' positional parameters: {parameters}. `run`'s third parameter is named `broker`.

## The manifest (`manifest.json`)

- `kind`: one kind of the table.
- `tools`: the department's tools the plugin may call through the broker (callers only).
- `provides`: the tools it offers the agent (name, description, parameters as a JSON Schema
  object, effect `read` or `write`); offering kinds only; never a department tool's name.
- `writes`: 0, or 1 for `composite_tool` with a provided tool whose effect is `write`.
- `state_bytes`: the cap on its state, at most {STATE_LIMIT}.
- `cluster`: the cluster it addresses: `id` (the cluster's id, as `clusters/` names it) and
  `episodes` (train episode ids of that cluster).
- `predicts`: `fixes` (the train episodes it expects to fix) and `risks` (the regressions it
  risks, in words).

## Its JSON Schema

{schema}
"""


PROTOCOL = f"""# Plugin protocol version 2 (design note 108)

A plugin is one Python module: plain top-level functions (its hooks), imports, constants and
helpers. No other statements run at its top level. It is checked statically before anything
runs, and each hook call runs in a fresh interpreter: a module keeps nothing between calls.

## Hooks and events

Every hook but `tools` receives `(event, state)`; `run` receives `(event, state, broker)`.
`state` is the plugin's own JSON object for the episode, `{{}}` at its start. A hook answers
`None` (pass) or a JSON object holding its decision and, optionally, `"state"`: the plugin's next
state (a JSON object, at most its manifest's `state_bytes` as canonical JSON).

- `on_call`: the event holds `call` (`name`, `arguments`), `tool` (`name`, `description`,
  `parameters`, `kind`: read or write) and `history`. Decisions: `{{"arguments": {{...}}}}` (the
  same tool, new arguments) or `{{"refusal": text}}`.
- `on_result`: `call` and `result` (`content`, `error`). Decisions: `{{"content": text}}` (a view
  of the result; its error flag stays) or `{{"note": text}}`.
- `on_reply`: `draft` (the agent's reply), `history`, `rules`. Decision: `{{"note": text}}`; never
  a new reply.
- `before_model`: `turns` (each `index`, `kind`, `role`, `text`, `call_id`, `pinned`). Decision:
  `{{"edits": [...]}}`: `clear` a tool result, `summarise` a span, append a `note`.
- `tools()`: no event; it answers the list of tools it offers, exactly its manifest's `provides`.
- `run`: `tool`, `arguments`, `history`. Decisions: `{{"content": text}}` or
  `{{"content": text, "error": true}}`.

`history` is the agent's earlier calls in the episode, in order, each `name`, `arguments`,
`content` and `error`. Texts (refusals, notes) are 1 to 500 characters.

## The broker

`run` may call the manifest's `tools` only as `broker.call(tool, arguments)`, which answers
`{{"content": text, "error": bool}}` or `{{"refused": reason}}`. The broker refuses a tool outside
the allow-list, arguments the tool's schema does not name, a handoff tool, a write without an
earlier successful read, more than 8 calls per hook call or 40 per episode, and writes past the
manifest's `writes`. `broker` may never be stored, returned or passed on.

## What the static check refuses

Imports outside: {", ".join(sorted(ALLOWED))}. Names that reach code, I/O or the environment
(`open`, `eval`, `exec`, `getattr`, `__import__`, `print`, ...), every attribute starting with
`_`, async code, and a source over 20,000 characters.
"""


def build_workspace(
    *,
    clusters: Sequence[RoutedCluster],
    results: Sequence[JobResult],
    parent: Bundle,
    earlier: Sequence[Earlier] = (),
    suites: Mapping[str, str] | None = None,
    tools: Sequence[ToolSpec] = (),
) -> Workspace:
    """B109.3: the tree from the round's clusters (harness code only), its results (train
    episodes of those clusters only), the parent's plugins, the round's earlier proposals and
    the people's suites."""
    harness = [c.cluster for c in clusters if c.surface == "harness_code"]
    wanted = {e for c in harness for e in c.episodes}
    train = {r.episode_id: r for r in results if r.split == "train" and r.episode_id in wanted}
    files: dict[str, str] = {
        "protocol.md": PROTOCOL,
        "kinds.md": kinds_text(),
        "tools.md": tools_text(tools),
    }
    for cluster in harness:
        records = [train[e] for e in cluster.episodes if e in train]
        files[cluster_path(cluster)] = cluster_text(cluster, records)
        files.update({f"traces/{r.episode_id}.md": trace_text(r) for r in records})
    files.update(_plugin_files("bundle", parent.plugins))
    for n, proposal in enumerate(earlier, start=1):
        files.update(_plugin_files(f"candidates/{n}", proposal.plugins))
        files[f"results/{n}.md"] = f"# Candidate {n}\n\n{proposal.result}\n"
    files.update(
        {f"suites/{name}/{name}.feature": text for name, text in sorted((suites or {}).items())}
    )
    return Workspace(files=files)
