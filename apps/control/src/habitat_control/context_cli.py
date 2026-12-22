# The command line's shared helpers (settings, run ids, failure codes) live in `cli`, whose
# module registers these commands; they are private there and shared here on purpose.
# pyright: reportPrivateUsage=false
"""`habitat context` (design note 107): a person reads an agent's context and composes the
next one.

    habitat context show --agent A [--context ID]
    habitat context compose --agent A [--digest DEPT=FILE]... [--seed-reviews]
                            [--guides-from-profile] [--drop-lessons]
    habitat context digest draft --department D --out FILE
    habitat context digest check --department D --file FILE

`compose` proposes a person's candidate (improver `person`); the gate and a person's promotion
take it live, and `habitat baseline adopt` takes it into a baseline version. `digest draft`
asks the `reflect.gepa` model for a first draft and registers nothing. Registered on the main
command line by `habitat_control.cli`.
"""

from pathlib import Path
from typing import Annotated

import typer
from habitat_core.context import context_id, section_tokens
from habitat_core.registry import active_artefact, registry

from habitat_control.shell import services
from habitat_control.shell.runner import EpisodeError

context_app = typer.Typer(
    help="Contexts: what an agent knows, its sections and their tokens; a person composes the "
    "next one (design note 107).",
    no_args_is_help=True,
)
digest_app = typer.Typer(
    help="Policy digests: a model's first draft, and the coverage check a person reads.",
    no_args_is_help=True,
)
context_app.add_typer(digest_app, name="digest")

WorkspaceOption = Annotated[Path, typer.Option(help="Workspace directory.")]
AgentOption = Annotated[str, typer.Option(help="The agent.")]
RunOption = Annotated[str | None, typer.Option(help="Run id (default: the workspace's run).")]


def _refused(error: Exception, code: int = 1) -> typer.Exit:
    typer.echo(f"refused: {error}", err=True)
    return typer.Exit(code=code)


@context_app.command("show")
def show_command(
    agent: AgentOption,
    context: Annotated[str | None, typer.Option(help="A context id (default: the active).")] = None,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """The context's sections, with each section's estimated tokens (B107.18)."""
    from habitat_control.cli import _run_id, _settings
    from habitat_control.shell.artefacts import get_context
    from habitat_control.shell.runner import artefact_store, ensure_run

    settings = _settings(workspace, "local", True)
    found = context or active_artefact(
        registry(ensure_run(settings, _run_id(settings, run)).read()), agent, "context"
    )
    if found is None:
        raise _refused(EpisodeError(f"{agent} has no active context"))
    shown = get_context(artefact_store(settings), found)
    typer.echo(f"context {context_id(shown)}")
    for section, tokens in section_tokens(shown).items():
        typer.echo(f"  {section}: about {tokens} tokens")
    for module, text in sorted(shown.instructions.items()):
        typer.echo(f"  instructions[{module}]: {text[:80]}")
    for department, digest in sorted(shown.digests.items()):
        typer.echo(f"  digest[{department}]: {len(digest.rules)} rules")
    for item in shown.playbook:
        counted = f"{item.helpful} helpful, {item.harmful} harmful"
        typer.echo(f"  {item.id} {item.type} ({item.source}, {counted}): {item.text}")
    for exemplar in shown.exemplars:
        chain = ", ".join(s.tool for s in exemplar.steps)
        typer.echo(f"  {exemplar.id} from {exemplar.episode}: {chain}")
    for tool, guide in sorted(shown.tool_guides.items()):
        typer.echo(f"  guide[{tool}]: {guide[:80]}")


@context_app.command("compose")
def compose_command(
    agent: AgentOption,
    digest: Annotated[
        list[str] | None, typer.Option(help="DEPARTMENT=FILE: a reviewed digest to set.")
    ] = None,
    seed_reviews: Annotated[
        bool, typer.Option("--seed-reviews", help="Items from real people's reviews.")
    ] = False,
    guides_from_profile: Annotated[
        bool, typer.Option("--guides-from-profile", help="The profile's tool notes as guides.")
    ] = False,
    drop_lessons: Annotated[
        bool, typer.Option("--drop-lessons", help="Drop the legacy lessons.")
    ] = False,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """Propose the agent's active context with a person's changes (B107.19)."""
    from habitat_control.cli import _run_id, _settings
    from habitat_control.shell.compose import compose_context
    from habitat_control.shell.contexts import operator

    pairs = [entry.split("=", 1) for entry in digest or ()]
    if any(len(pair) != 2 for pair in pairs):
        raise _refused(ValueError("--digest takes DEPARTMENT=FILE"), 2)
    settings = _settings(workspace, "local", True)
    try:
        running = (
            services.require(settings.data_dir)
            if pairs
            else services.Registry(workspace=settings.workspace.habitat.name, services={})
        )
        found = compose_context(
            settings, running, _run_id(settings, run), agent,
            digests={d: Path(f) for d, f in pairs}, seed_reviews=seed_reviews,
            guides_from_profile=guides_from_profile, drop_lessons=drop_lessons, actor=operator(),
        )  # fmt: skip
    except (EpisodeError, services.ServiceError) as error:
        raise _refused(error) from error
    typer.echo(
        f"proposed {found.removeprefix('sha256:')[:12]}. "
        f"Next: habitat gate --agent {agent} --layer context"
    )


@digest_app.command("draft")
def draft_command(
    department: Annotated[str, typer.Option(help="The department whose policy to digest.")],
    out: Annotated[Path, typer.Option(help="Where to write the draft for a person to edit.")],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: Annotated[str, typer.Option(help="Profile in models.yaml.")] = "local",
    run: RunOption = None,
) -> None:
    """A model's first draft of a digest (B107.20); nothing is registered."""
    from habitat_control.cli import _run_id, _settings
    from habitat_control.shell.compose import draft_digest

    settings = _settings(workspace, profile, False)
    try:
        draft = draft_digest(
            settings, services.require(settings.data_dir), _run_id(settings, run), department, out
        )
    except (EpisodeError, services.ServiceError) as error:
        raise _refused(error) from error
    typer.echo(f"draft written to {out}; a person edits it, then runs habitat context digest check")
    for line in draft.problems:
        typer.echo(f"  {line}")


@digest_app.command("check")
def check_command(
    department: Annotated[str, typer.Option(help="The department whose policy it digests.")],
    file: Annotated[Path, typer.Option(help="The digest to check.")],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
) -> None:
    """The coverage check against the department's current policy (B107.5)."""
    from habitat_core.digest import coverage

    from habitat_control.cli import _settings
    from habitat_control.shell.compose import department_policies, digest_report, read_digest

    settings = _settings(workspace, "local", True)
    try:
        policies = department_policies(services.require(settings.data_dir))
        digest = read_digest(file)
    except (EpisodeError, services.ServiceError) as error:
        raise _refused(error) from error
    if department not in policies:
        raise _refused(EpisodeError(f"no department {department!r}"))
    for line in digest_report(digest, policies[department]):
        typer.echo(line)
    if not coverage(digest, policies[department]).passed:
        raise typer.Exit(code=1)
