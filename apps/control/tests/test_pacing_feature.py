"""Step definitions for features/pacing.feature (design note 124, amendment §8). Offline: the
reference workspace with servers of its own, and episodes that only count what is in flight."""

import dataclasses
import threading
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.dev import run_dev
from habitat_control.shell.pacing import (
    Claim,
    episode_claim,
    journey_claim,
    run_paced,
    slot_pools,
)

from .fake_services import REGISTRY, copy_reference, settings_for
from .paced_fakes import PacedFakes

scenarios("pacing.feature")

SERVERS = ("srv_a", "srv_b", "srv_c", "srv_d")
HOSTED = "hosted_x"
TIMEOUT = 5.0


def server(name: str, slots: int = 2) -> dict[str, Any]:
    return {
        "kind": "openai_compatible",
        "base_url_env": f"{name.upper()}_BASE_URL",
        "pacing": {"slots": slots, "ramp_from": slots},
    }


def route(backend: str, model: str) -> dict[str, Any]:
    return {"backend": backend, "model": model, "temperature": 0}


class Flight:
    """What is in flight, per backend and per (backend, arm), and the most seen at once."""

    def __init__(self, gather: int) -> None:
        self.gather = gather
        self.changed = threading.Condition()
        self.now: Counter[Any] = Counter()
        self.peak: Counter[Any] = Counter()
        self.total = 0
        self.finished: list[str] = []
        self.waited_out = False

    def enter(self, claim: Claim) -> None:
        with self.changed:
            self.total += 1
            for backend in claim.backends:
                for key in (backend, (backend, claim.arm)):
                    self.now[key] += 1
                    self.peak[key] = max(self.peak[key], self.now[key])
            self.changed.notify_all()
            # Hold until the run's full width is in flight, so the peaks do not depend on
            # how fast the machine starts threads.
            self.changed.wait_for(lambda: self.total >= self.gather, timeout=0.5)

    def leave(self, claim: Claim, label: str) -> None:
        with self.changed:
            for backend in claim.backends:
                self.now[backend] -= 1
                self.now[(backend, claim.arm)] -= 1
            self.finished.append(label)
            self.changed.notify_all()


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.edits: list[Any] = []
        self.claim: Claim | None = None
        self.flight: Flight | None = None
        self.fakes: PacedFakes | None = None

    def models(self) -> dict[str, Any]:
        return yaml.safe_load((self.root / "models.yaml").read_text())

    def write(self, models: Mapping[str, Any]) -> None:
        (self.root / "models.yaml").write_text(yaml.safe_dump(dict(models), sort_keys=False))

    def workspace(self) -> Workspace:
        loaded = load_workspace(self.root)
        assert isinstance(loaded, Workspace), loaded
        return loaded


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(
    parsers.parse(
        'the reference workspace with a "paced" profile: the agent on "srv_a", the customer on '
        '"srv_c", options "opt-b" on "srv_b" and "opt-a" on "srv_a", simulator "m-d" on '
        '"srv_d", every server paced at 2 slots'
    )
)
def paced_profile(ctx: Ctx) -> None:
    models = ctx.models()
    models["backends"].update({name: server(name) for name in SERVERS})
    models["profiles"]["paced"] = {
        "agent.*": route("srv_a", "model-a"),
        "customer.*": route("srv_c", "model-c"),
        "judge.*": route("srv_c", "model-c"),
        "reflect.*": route("srv_a", "model-a"),
        # Design note 164: every declared role is routed; no episode asks the reading roles.
        "read.*": route("srv_a", "model-a"),
        "design.*": route("srv_a", "model-a"),
        "person.*": route("srv_a", "model-a"),
    }
    models["options"]["paced"] = {
        "opt-b": route("srv_b", "model-b"),
        "opt-a": route("srv_a", "model-a2"),
    }
    models["simulators"]["paced"] = {"m-d": route("srv_d", "model-d")}
    ctx.write(models)


@given(parsers.parse("the customer on a hosted backend paced at {slots:d} slots"))
def hosted_customer(ctx: Ctx, slots: int) -> None:
    models = ctx.models()
    models["backends"][HOSTED] = {
        "kind": "vertex_ai",
        "project_env": "GOOGLE_CLOUD_PROJECT",
        "region": "eu",
        "pacing": {"slots": slots, "ramp_from": slots},
    }
    models["profiles"]["paced"]["customer.*"] = route(HOSTED, "model-h")
    ctx.write(models)


@given(parsers.parse('"{backend}" without pacing'))
def unpaced(ctx: Ctx, backend: str) -> None:
    models = ctx.models()
    del models["backends"][backend]["pacing"]
    ctx.write(models)


@when(parsers.parse('the claim of an episode of "{agent}" on option "{option}" is resolved'))
def claim_on_option(ctx: Ctx, agent: str, option: str) -> None:
    ctx.claim = episode_claim(ctx.workspace(), "paced", agent, option=option)


@when(parsers.parse('the claim of an episode of "{agent}" with simulator "{member}" is resolved'))
def claim_with_member(ctx: Ctx, agent: str, member: str) -> None:
    ctx.claim = episode_claim(ctx.workspace(), "paced", agent, member=member)


@when(
    parsers.parse(
        'the claim of an episode of "{agent}" with module "{module}" on option "{option}" '
        "is resolved"
    )
)
def claim_with_module(ctx: Ctx, agent: str, module: str, option: str) -> None:
    ctx.claim = episode_claim(ctx.workspace(), "paced", agent, options={module: option})


@then(parsers.parse('it holds "{first}" and "{second}" and not "{absent}"'))
def holds_two(ctx: Ctx, first: str, second: str, absent: str) -> None:
    assert ctx.claim is not None
    assert ctx.claim.backends == tuple(sorted((first, second))), ctx.claim
    assert absent not in ctx.claim.backends


@then(parsers.parse('it holds "{first}", "{second}" and "{third}"'))
def holds_three(ctx: Ctx, first: str, second: str, third: str) -> None:
    assert ctx.claim is not None
    assert ctx.claim.backends == tuple(sorted((first, second, third))), ctx.claim


def play(ctx: Ctx, arms: list[tuple[str, str | None]], gather: int) -> None:
    """Every item (label, option) in the claims' slots, on the paced profile."""
    workspace = ctx.workspace()
    flight = Flight(gather)
    ctx.flight = flight

    def claim_of(item: tuple[str, str | None]) -> Claim:
        return episode_claim(workspace, "paced", "ava", option=item[1])

    def work(item: tuple[str, str | None]) -> tuple[str, int, int]:
        found = claim_of(item)
        flight.enter(found)
        flight.leave(found, item[0])
        return item[0], 1, 0

    run_paced(arms, work, slot_pools(workspace), claim_of)


@when(
    parsers.parse(
        '{total:d} episodes play, {first:d} on option "{option}" and {second:d} on the '
        "profile's routes"
    )
)
def two_arms(ctx: Ctx, total: int, first: int, option: str, second: int) -> None:
    items: list[tuple[str, str | None]] = [
        *((f"{option}-{i}", option) for i in range(first)),
        *((f"own-{i}", None) for i in range(second)),
    ]
    assert len(items) == total
    play(ctx, items, gather=4)


@when(parsers.parse("{total:d} episodes play on the profile's routes as two layer arms"))
def layer_arms(ctx: Ctx, total: int) -> None:
    items: list[tuple[str, str | None]] = [
        (f"{layer}-{i}", None) for i in range(total // 2) for layer in ("context", "harness")
    ]
    play(ctx, items, gather=2)


def peak(ctx: Ctx, key: Any) -> int:
    assert ctx.flight is not None
    return ctx.flight.peak[key]


@then(parsers.parse('{a:d} were in flight at once on "{first}" and {b:d} on "{second}"'))
def peaks_two(ctx: Ctx, a: int, first: str, b: int, second: str) -> None:
    assert (peak(ctx, first), peak(ctx, second)) == (a, b)


@then(parsers.re(r'(?P<n>\d+) were in flight at once on "(?P<backend>[^"]+)"$'))
def peaks_one(ctx: Ctx, n: str, backend: str) -> None:
    assert peak(ctx, backend) == int(n)


@then(parsers.parse('{n:d} was in flight at once on "{backend}"'))
def peak_single(ctx: Ctx, n: int, backend: str) -> None:
    assert peak(ctx, backend) == n


@then(parsers.parse("{n:d} were in flight at once on the hosted backend"))
def peak_hosted(ctx: Ctx, n: int) -> None:
    assert peak(ctx, HOSTED) == n


@then(parsers.parse("no arm had more than {n:d} in flight at once"))
def per_arm(ctx: Ctx, n: int) -> None:
    assert ctx.flight is not None
    arms = {k: v for k, v in ctx.flight.peak.items() if isinstance(k, tuple)}
    assert arms
    assert max(arms.values()) <= n, arms


@when(
    parsers.parse(
        "{first:d} episodes on the profile's routes, listed first, wait for an episode on "
        'option "{option}" to finish'
    )
)
def waiting_arm(ctx: Ctx, first: int, option: str) -> None:
    workspace = ctx.workspace()
    flight = Flight(gather=0)
    ctx.flight = flight
    done = threading.Event()
    items: list[tuple[str, str | None]] = [
        *((f"own-{i}", None) for i in range(first)),
        *((f"{option}-{i}", option) for i in range(2)),
    ]

    def claim_of(item: tuple[str, str | None]) -> Claim:
        return episode_claim(workspace, "paced", "ava", option=item[1])

    def work(item: tuple[str, str | None]) -> tuple[str, int, int]:
        label, chosen = item
        found = claim_of(item)
        flight.enter(found)
        if chosen is None and not done.wait(TIMEOUT):
            flight.waited_out = True
        if chosen is not None:
            done.set()
        flight.leave(found, label)
        return label, 1, 0

    run_paced(items, work, slot_pools(workspace), claim_of)


@then("every episode finished")
def all_finished(ctx: Ctx) -> None:
    assert ctx.flight is not None
    assert not ctx.flight.waited_out, "an episode waited behind a full arm"
    assert len(ctx.flight.finished) == 8


@given(
    parsers.parse(
        'the dev check\'s options "{first}" and "{second}" on servers of their own and the '
        "customer on a third, each paced at {slots:d} slots"
    )
)
def bakeoff_servers(ctx: Ctx, first: str, second: str, slots: int) -> None:
    models = ctx.models()
    names = {first: "srv_first", second: "srv_second"}
    models["backends"].update({n: server(n, slots) for n in (*names.values(), "srv_customer")})
    for option, backend in names.items():
        models["options"]["local"][option]["backend"] = backend
    for pattern in ("customer.*", "judge.*"):
        models["profiles"]["local"][pattern] = route("srv_customer", "model-c")
    ctx.write(models)
    ctx.edits = [first, second]


@when("the dev check runs with both options")
def bakeoff(ctx: Ctx) -> None:
    found = settings_for(ctx.root, ctx.tmp / "runs")
    environ = {f"{n.upper()}_BASE_URL": "http://fake" for n in ("srv_first", "srv_second")}
    settings = dataclasses.replace(
        found, environ={**environ, "SRV_CUSTOMER_BASE_URL": "http://fake"}
    )
    ctx.fakes = PacedFakes(gather=18)
    run_dev(settings, REGISTRY, options=tuple(ctx.edits), client=ctx.fakes.client)


@then(parsers.parse("{n:d} episodes were in flight at once"))
def bakeoff_peak(ctx: Ctx, n: int) -> None:
    assert ctx.fakes is not None
    assert ctx.fakes.peak == n


# --- B143.38 ---------------------------------------------------------------------------------


@when("a journey of the workspace's first two agents is claimed")
def journey_claimed(ctx: Ctx) -> None:
    workspace = ctx.workspace()
    agents = [a.id for a in workspace.agents][:2]
    ctx.claim = journey_claim(workspace, "paced", agents)


@then(
    parsers.parse(
        'it holds "{first}" and "{second}", and {width:d} such journeys may be in flight at once'
    )
)
def journey_width(ctx: Ctx, first: str, second: str, width: int) -> None:
    assert ctx.claim is not None
    assert set(ctx.claim.backends) == {first, second}
    assert slot_pools(ctx.workspace()).width([ctx.claim] * 3) == width
