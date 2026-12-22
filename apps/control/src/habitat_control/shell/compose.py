"""A person's context commands (design note 107 §6): compose a new context from the active
one, with digests a coverage check passed, playbook items seeded from real people's reviews,
guides moved from the profile's tool notes and the legacy lessons dropped; and draft a digest
with a model for a person to edit. Composing proposes; it never promotes. Drafting registers
nothing."""

import json
from collections.abc import Callable, Mapping
from pathlib import Path

import httpx
from habitat_core.context import AgentContext, context_id
from habitat_core.digest import PolicyDigest, coverage, coverage_lines
from habitat_core.events import Actor
from habitat_core.learning import DigestDraft, DigestRequest
from habitat_core.playbook import seed_items
from habitat_core.registry import active_artefact, registry
from pydantic import ValidationError

from habitat_control.core.compose import guides_from_notes, review_seeds
from habitat_control.shell.artefacts import get_context, get_profile
from habitat_control.shell.contexts import propose
from habitat_control.shell.improve import learn_subprocess
from habitat_control.shell.meter import episode_tag
from habitat_control.shell.runner import (
    EpisodeError,
    Settings,
    artefact_store,
    ensure_run,
    resolve,
    tagged,
)
from habitat_control.shell.services import Registry

PERSON_IMPROVER = "person"
COMPOSE_ROUND = "person"
DIGEST_WORK = "digest"

Client = Callable[[], httpx.Client]
Drafter = Callable[[DigestRequest], DigestDraft]


class ComposeRefusedError(EpisodeError):
    """A composition a person asked for that cannot be proposed; nothing was registered."""


def _client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(60, connect=10))


def department_policies(services: Registry, client: Client = _client) -> dict[str, str]:
    """Each department's policy text, from the environment runtime's listing."""
    with client() as http:
        response = http.get(f"{services.services['env'].url}/departments")
    if response.status_code >= 400:
        raise EpisodeError(f"listing departments failed: {response.text[:200]}")
    return {str(d["id"]): str(d.get("policy", "")) for d in response.json()}


def read_digest(path: Path) -> PolicyDigest:
    try:
        return PolicyDigest.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as error:
        raise ComposeRefusedError(f"{path} is not a policy digest: {error}") from error


def digest_report(digest: PolicyDigest, policy: str) -> tuple[str, ...]:
    """The coverage check's lines for a person (B107.5)."""
    return coverage_lines(coverage(digest, policy))


def compose_context(
    settings: Settings,
    services: Registry,
    run_id: str,
    agent: str,
    *,
    digests: Mapping[str, Path] | None = None,
    seed_reviews: bool = False,
    guides_from_profile: bool = False,
    drop_lessons: bool = False,
    actor: Actor,
    client: Client = _client,
) -> str:
    """Propose the agent's active context with the person's changes (B107.19), as a person's
    candidate with improver `person`; its id. Refused, with nothing registered, when a digest
    fails its coverage check against the department's current policy, or nothing changes."""
    store = ensure_run(settings, run_id)
    log = store.read()
    found = registry(log)
    active_id = active_artefact(found, agent, "context")
    if active_id is None:
        raise ComposeRefusedError(f"{agent} has no active context in {run_id}: run an episode")
    active = get_context(artefact_store(settings), active_id)
    composed = active
    if digests:
        policies = department_policies(services, client)
        read = {department: read_digest(path) for department, path in digests.items()}
        gaps = [
            f"{department}: {line}"
            for department, digest in read.items()
            for line in (
                digest_report(digest, policies[department])
                if department in policies
                else (f"no department {department!r}",)
            )
            if not coverage(digest, policies.get(department, "")).passed
        ]
        if gaps:
            raise ComposeRefusedError("the digest does not pass its check: " + "; ".join(gaps))
        composed = composed.model_copy(update={"digests": {**composed.digests, **read}})
    if seed_reviews:
        seeded = seed_items(composed.playbook, review_seeds(log, agent))
        composed = composed.model_copy(update={"playbook": seeded.playbook})
    if guides_from_profile:
        profile_id = active_artefact(found, agent, "harness")
        notes = (
            get_profile(artefact_store(settings), profile_id).settings.tool_notes
            if profile_id is not None
            else {}
        )
        composed = composed.model_copy(update={"tool_guides": guides_from_notes(composed, notes)})
    if drop_lessons:
        composed = composed.model_copy(update={"lessons": ()})
    if context_id(composed) == active_id:
        raise ComposeRefusedError("nothing to propose: the composed context is the active one")
    composed = AgentContext.model_validate(composed.model_dump(mode="json"))
    return propose(
        settings, run_id, agent, composed, parent=active_id, improver=PERSON_IMPROVER,
        round_id=COMPOSE_ROUND, actor=actor,
    )  # fmt: skip


def subprocess_drafter(request: DigestRequest) -> DigestDraft:
    """`python -m habitat_learn digest` in the learn app's environment."""
    return DigestDraft.model_validate_json(
        learn_subprocess("digest", request.model_dump_json(), {})
    )


def draft_digest(
    settings: Settings,
    services: Registry,
    run_id: str,
    department: str,
    out: Path,
    *,
    drafter: Drafter = subprocess_drafter,
    client: Client = _client,
) -> DigestDraft:
    """A model's first draft of the department's digest, written to `out` for a person to edit
    and check (B107.20). Its call carries the meter tag `<run>/digest/-`; nothing is
    registered."""
    policies = department_policies(services, client)
    if department not in policies:
        raise ComposeRefusedError(f"no department {department!r}")
    reflection = tagged(resolve(settings, "reflect.gepa"), episode_tag(run_id, DIGEST_WORK))
    draft = drafter(
        DigestRequest(department=department, policy=policies[department], reflection=reflection)
    )
    body = (
        draft.digest.model_dump(mode="json")
        if draft.digest is not None
        else {"text": draft.text, "problems": list(draft.problems)}
    )
    out.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return draft
