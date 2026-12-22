"""An agent of the harness run from control (design note 159 §3, B159.42 and B159.45).

The four agents are recursive language models on the learn service. Control starts one with
`run_agent`, which does what every agent's start has in common:

- **Admission.** Beside a metered run the agent is admitted as a learner's call is (note 103
  §5), at the cost of its token cap. Not admitted, it is not started: the answer holds the
  meter's reason and the learn service is asked nothing.
- **The tag.** Both of its models send the run's meter tag for the work `<agent>-<loop>`. A
  call without a tag, answered while a run is metered, stops that run for good (note 103 §1).
- **The spend.** The tokens the agent reports are recorded as the run's learner spend for that
  work, whether it returned an answer or an error.

With no run beside it (the command line) there is no budget to admit against: the agent is
capped, not admitted, and its calls are tagged to the account `harness`.
"""

import dataclasses
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, cast

import httpx
from habitat_core.domain import ModelEndpoint
from habitat_core.episodes import Usage
from pydantic import ValidationError

from habitat_control.shell.meter import RunMeter, episode_tag
from habitat_control.shell.runner import Settings, meter_price, resolve, tagged

# The learners' role (note 142): on the run's lab runner model it is an agent's model.
AGENT_ROLE: Final = "reflect.gepa"
# Design note 164: an agent's second model is the profile's route for a role of its own,
# `read.<agent>`, never the reflector's. The reviewer is the diagnostic agent's second pass;
# a plan and its change set are both the performance agent's.
READ_ROLES: Final[Mapping[str, str]] = {
    "diagnose": "read.diagnostic",
    "review": "read.diagnostic",
    "plan": "read.performance",
    "implement": "read.performance",
    "track": "read.tracker",
    "lab": "read.lab",
}
# An agent may take the lab runner model many slow iterations.
AGENT_TIMEOUT_S: Final = 4 * 3600.0
NOT_ADMITTED: Final = "not admitted"

# The learn service as `run_agent` asks it: a path and a JSON body in, the JSON answer out.
# It raises `httpx.HTTPError` when the service does not answer.
Post = Callable[[str, Mapping[str, object]], Mapping[str, object]]


@dataclass(frozen=True, slots=True)
class AgentCaps:
    """An agent's caps as control sets them (design note 159 §3): the input and output tokens
    of both its models together, its iterations, and its calls to the second model. The learn
    service holds the same defaults and enforces them."""

    tokens: int = 2_000_000
    iterations: int = 20
    second_model_calls: int = 50

    def payload(self) -> dict[str, int]:
        return dataclasses.asdict(self)


@dataclass(frozen=True, slots=True)
class AgentRun:
    """What one start of an agent came to. `work` is its work unit on the meter. Not admitted:
    `admitted` is false, `reason` is "not admitted: " and the meter's reason, and nothing was
    asked. Otherwise `result` is the learn service's answer (none when it did not answer),
    `error` the agent's own error or why the service did not answer, `usage` what the agent
    reported using and `usd` its price as recorded on the meter (none with no run beside)."""

    work: str
    admitted: bool = True
    reason: str = ""
    result: Mapping[str, object] | None = None
    error: str | None = None
    usage: tuple[Usage, ...] = ()
    usd: float | None = None


def agent_work(agent: str, loop: str) -> str:
    """B159.45: an agent's work unit, `<agent>-<loop>`."""
    return f"{agent}-{loop}"


def agent_tag(meter: RunMeter | None, work: str) -> str:
    """B159.45: the meter tag every model call of an agent's work unit carries: the run's
    account beside a run, the account `harness` on the command line. A learner the agent
    calls sends the same tag (B159.58)."""
    if meter is None:
        from habitat_control.shell.pg.dataset import HARNESS_RUN

        return episode_tag(HARNESS_RUN, work)
    return meter.tag(work)


def read_role(agent: str) -> str:
    """B164.1: the role an agent's second model is served under. An agent this module does
    not know reads under its own name, which a workspace declares or the agent is not
    started (B164.2)."""
    return READ_ROLES.get(agent, f"read.{agent}")


def agent_endpoints(
    settings: Settings, tag: str, agent: str
) -> tuple[ModelEndpoint, ModelEndpoint]:
    """An agent's model (the settings' lab runner model, when they name one) and its second
    model (the profile's route for the agent's reading role, design note 164), each sending
    `tag` with every call. Raises `EpisodeError` when the profile serves no model for the
    agent, or the workspace declares no reading role for it (B164.2): there is no fallback
    to the reflector's route."""
    model = resolve(settings, AGENT_ROLE)
    second = resolve(dataclasses.replace(settings, lab_runner=None), read_role(agent))
    return tagged(model, tag), tagged(second, tag)


def cap_cost(settings: Settings, tokens: int, roles: Sequence[str]) -> float:
    """The most `tokens` tokens can cost on the meter: all of them as input or all as output,
    on whichever of `roles` is dearest. A role the meter has no price for counts nothing, as
    its calls do."""
    shapes = [
        Usage(role=role, calls=1, input_tokens=given, output_tokens=tokens - given)
        for role in roles
        for given in (0, tokens)
    ]
    return max((meter_price(settings, shape) or 0.0 for shape in shapes), default=0.0)


def usage_of(result: Mapping[str, object]) -> tuple[Usage, ...]:
    """The usage an agent's result reports, per role; none of it when it is not readable."""
    found = result.get("usage")
    if not isinstance(found, list):
        return ()
    try:
        return tuple(Usage.model_validate(item) for item in cast(list[object], found))
    except ValidationError:
        return ()


def learn_post(url: str, timeout: float = AGENT_TIMEOUT_S) -> Post:
    """The learn service at `url` as `run_agent` asks it."""

    def post(path: str, body: Mapping[str, object]) -> Mapping[str, object]:
        answer = httpx.post(f"{url}{path}", json=dict(body), timeout=timeout)
        answer.raise_for_status()
        return cast(Mapping[str, object], answer.json())

    return post


def learn_get(url: str, timeout: float = 5.0) -> Callable[[str], Mapping[str, object]]:
    """The learn service at `url` asked for one of its own answers (its harness contract)."""

    def get(path: str) -> Mapping[str, object]:
        answer = httpx.get(f"{url}{path}", timeout=timeout)
        return cast(Mapping[str, object], answer.json())

    return get


def run_agent(
    settings: Settings,
    meter: RunMeter | None,
    *,
    agent: str,
    loop: str,
    caps: AgentCaps,
    body: Mapping[str, object],
    post: Post,
    path: str | None = None,
) -> AgentRun:
    """One start of `agent` for `loop`, beside the run `meter` meters (none: the command
    line). `body` is the agent's own request (its scope, its question, its servers); the two
    models and the caps are added here. `path` is the agent's route on the learn service,
    `/<agent>` unless given. Raises `EpisodeError` when the profile serves no model for it."""
    work = agent_work(agent, loop)
    tag = agent_tag(meter, work)
    model, second = agent_endpoints(settings, tag, agent)
    if meter is not None:
        estimate = cap_cost(settings, caps.tokens, (model.role, second.role))
        admission = meter.admit_call(work, estimate, 0.0)
        if not admission.admitted:
            return AgentRun(work=work, admitted=False, reason=f"{NOT_ADMITTED}: {admission.text}")
    request = {
        **body,
        "model": model.model_dump(mode="json"),
        "second_model": second.model_dump(mode="json"),
        "caps": caps.payload(),
    }
    try:
        result = post(path or f"/{agent}", request)
    except httpx.HTTPError as error:
        return AgentRun(work=work, error=f"the learn service did not answer: {error}")
    usage = usage_of(result)
    usd: float | None = None
    if meter is not None:
        # The agent's own count is the floor of its spend while the stream catches up, and
        # all of it on a meter that reads no stream (note 103 §4).
        usd = round(sum(meter_price(settings, found) or 0.0 for found in usage), 9)
        meter.learner(work, usd)
    said = result.get("error")
    return AgentRun(
        work=work,
        result=result,
        error=said if isinstance(said, str) and said else None,
        usage=usage,
        usd=usd,
    )
