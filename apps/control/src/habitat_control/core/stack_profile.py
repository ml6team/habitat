"""The stack runs its gateway's profile (design note 101). Pure.

The gateway's render records the profile it routes for, beside the keys. Control in the stack
refuses work on the gateway's models under another profile, so no episode carries a profile
whose models did not answer it.
"""

import json
from typing import Final

from habitat_core.jobs import AnySpec, PersonJob, calls_models

RENDER_RECORD: Final = "render.json"


def render_record(profile: str) -> str:
    """The record the render writes beside the keys."""
    return json.dumps({"profile": profile}, sort_keys=True) + "\n"


def rendered_profile(text: str) -> str | None:
    """The profile a render record names; none when the text is not a render record."""
    try:
        found: object = json.loads(text)
    except ValueError:
        return None
    if not isinstance(found, dict):
        return None
    profile = found.get("profile")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return profile if isinstance(profile, str) and profile else None


def profile_refusal(asked: str, rendered: str) -> str | None:
    """Why work under `asked` may not run on a gateway rendered for `rendered`; none when they
    are the same profile."""
    if asked == rendered:
        return None
    return (
        f"the stack's gateway routes models for the {rendered} profile, not {asked}: run with "
        f"--profile {rendered} (make ... PROFILE={rendered}), or make down and make up "
        f"PROFILE={asked} first"
    )


def unreadable_record(path: str) -> str:
    return (
        f"cannot tell which profile the stack's gateway routes: {path} is not a render record; "
        "render it again with make up"
    )


def on_profile_models(spec: AnySpec) -> bool:
    """Whether a job's work calls models under its profile: what `calls_models` counts, and
    the watcher that does without holding a slot, a person on its personas."""
    match spec:
        case PersonJob(script=script):
            return script is None
        case _:
            return calls_models(spec)
