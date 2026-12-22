"""What a job waiting for its models is probed with (design note 161, B161.16).

The gateway's readiness endpoint, unless the job calls its models directly, then `GET /models`
at every backend the job's profile reaches whose address this process's environment names. No
model is called: an untagged call the gateway answers would make the run's meter refuse (note
103, B103.1). A backend whose address is not known here is not asked; in the Compose stack
that is every backend, and the job's next attempt is the test of its routes.
"""

from collections.abc import Callable, Mapping
from pathlib import Path

import httpx
from habitat_core.jobs import Job
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace

from habitat_control.shell.probes import gateway_ready_url

# A status code, or what went wrong in a few words.
Get = Callable[[str, float], int | str]
TIMEOUT = 5.0
OK = 200


def http_get(url: str, timeout: float) -> int | str:
    try:
        return httpx.get(url, timeout=timeout).status_code
    except httpx.TimeoutException:
        return f"no answer within {timeout:g} s"
    except httpx.HTTPError as error:
        return f"unreachable: {type(error).__name__}"


def reached_backends(workspace: Workspace, profile: str) -> tuple[str, ...]:
    """The backends a profile's routes, options, simulators and lab runners reach, sorted."""
    models = workspace.models
    routes = (
        *models.profiles.get(profile, {}).values(),
        *models.options.get(profile, {}).values(),
        *models.simulators.get(profile, {}).values(),
        *models.lab_runners.get(profile, {}).values(),
    )
    return tuple(sorted({route.backend for route in routes}))


def _found(answer: int | str) -> str | None:
    if answer == OK:
        return None
    return f"HTTP {answer}" if isinstance(answer, int) else answer


def probe_models(
    job: Job,
    *,
    workspace: Workspace | None,
    environ: Mapping[str, str],
    get: Get = http_get,
    timeout: float = TIMEOUT,
) -> str | None:
    """None when the job's model routes answer as far as this process can see, else the first
    thing that does not, in a few words. Without a workspace only the gateway is asked."""
    if not job.direct:
        found = _found(get(gateway_ready_url(environ), timeout))
        if found is not None:
            return f"the gateway is not ready: {found}"
    if workspace is None:
        return None
    for backend in reached_backends(workspace, job.profile):
        declared = workspace.models.backends.get(backend)
        variable = declared.base_url_env if declared is not None else None
        address = environ.get(variable, "").strip() if variable else ""
        if not address:
            continue
        found = _found(get(f"{address.rstrip('/')}/models", timeout))
        if found is not None:
            return f"backend {backend} does not list its models: {found}"
    return None


def models_probe(environ: Mapping[str, str], get: Get = http_get) -> Callable[[Job], str | None]:
    """The orchestrator's probe: a job's workspace is read from where the job names it."""

    def probe(job: Job) -> str | None:
        loaded = load_workspace(Path(job.workspace))
        workspace = None if isinstance(loaded, tuple) else loaded
        return probe_models(job, workspace=workspace, environ=environ, get=get)

    return probe
