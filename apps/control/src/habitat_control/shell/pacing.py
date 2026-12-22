"""Episodes in parallel, in each backend's slots (design notes 069 and 124, amendment §8).

An episode claims a slot on every backend its own routes reach: its agent's modules on the
arm's options, its customers on the simulator member, if any. A paced local server keeps one
pool per arm (the agent's model choice), so a server k arms call carries k times its slots;
a hosted backend, or one without pacing, keeps one pool for the run. An episode starts when
every pool of its claim has a free slot and takes them together, the first item in plan
order that fits first, so no episode holds a slot while it waits for another. A pool's limit
ramps up as episodes finish and halves under sustained throttling (`habitat_core.pacing`);
without pacing a backend has one slot. Results come back by their place in the plan.
"""

import threading
from collections.abc import Callable, Hashable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from habitat_core.gateway import resolve_routes
from habitat_core.pacing import Pacing, Slots, admit, finish, opened
from habitat_core.workspace import Route, Workspace

# An arm for pacing: each module's option, in module order; () is the profile's own routes.
type Arm = tuple[tuple[str, str], ...]
LOCAL_KINDS = frozenset({"ollama", "openai_compatible"})


@dataclass(frozen=True)
class Claim:
    """The backends one episode calls, and the arm it plays."""

    backends: tuple[str, ...]
    arm: Arm = ()


class SlotPool:
    """One pool's slots in this process; changed only under the pools' lock."""

    def __init__(self, pacing: Pacing | None) -> None:
        self.pacing = pacing
        self.slots: Slots = opened(pacing)

    @property
    def ceiling(self) -> int:
        return self.slots.ceiling


class SlotPools:
    """Every pool, made on first use: per (backend, arm) on the `per_arm` backends, per
    backend on the others."""

    def __init__(
        self, pacing: Mapping[str, Pacing | None], per_arm: frozenset[str] = frozenset()
    ) -> None:
        self._pacing = dict(pacing)
        self._per_arm = per_arm
        self._pools: dict[tuple[str, Hashable], SlotPool] = {}
        self.changed = threading.Condition()

    def _key(self, backend: str, arm: Arm) -> tuple[str, Hashable]:
        return (backend, arm if backend in self._per_arm else None)

    def pools(self, claim: Claim) -> list[SlotPool]:
        found: list[SlotPool] = []
        for backend in sorted(set(claim.backends)):
            key = self._key(backend, claim.arm)
            if key not in self._pools:
                self._pools[key] = SlotPool(self._pacing.get(backend))
            found.append(self._pools[key])
        return found

    def width(self, claims: Sequence[Claim]) -> int:
        """How many episodes of these claims can be in flight at most: per arm, its
        narrowest pool, summed over the arms."""
        with self.changed:
            per_arm: dict[Arm, int] = {}
            for claim in claims:
                narrowest = min((p.ceiling for p in self.pools(claim)), default=1)
                per_arm[claim.arm] = max(per_arm.get(claim.arm, 0), narrowest)
            return max(1, sum(per_arm.values()))

    def try_take(self, claim: Claim) -> bool:
        """Every slot of the claim, or none; call with `changed` held."""
        pools = self.pools(claim)
        admitted = [admit(p.slots) for p in pools]
        if any(a is None for a in admitted):
            return False
        for pool, slots in zip(pools, admitted, strict=True):
            assert slots is not None
            pool.slots = slots
        return True

    def give(self, claim: Claim, calls: int, throttled: int) -> None:
        with self.changed:
            for pool in self.pools(claim):
                pool.slots = finish(pool.slots, pool.pacing, calls, throttled)
            self.changed.notify_all()


def backend_pacing(workspace: Workspace) -> dict[str, Pacing | None]:
    return {name: backend.pacing for name, backend in workspace.models.backends.items()}


def slot_pools(workspace: Workspace) -> SlotPools:
    """The run's pools: per arm on the paced local backends (B124.22)."""
    per_arm = frozenset(
        name
        for name, backend in workspace.models.backends.items()
        if backend.kind in LOCAL_KINDS and backend.pacing is not None
    )
    return SlotPools(backend_pacing(workspace), per_arm)


def _routes(workspace: Workspace, profile: str) -> dict[str, Route] | None:
    patterns = resolve_routes(workspace.models, profile)
    if isinstance(patterns, tuple):
        return None
    table = workspace.models.profiles[profile]
    return {role: table[pattern] for role, pattern in patterns.items()}


def role_backends(
    workspace: Workspace,
    profile: str,
    roles: Sequence[str],
    *,
    options: Mapping[str, str] | None = None,
    member: str | None = None,
) -> tuple[str, ...]:
    """The backends `roles` route to under `profile`, in name order: a role named in
    `options` on that option's route (note 099), a customer role on the simulator `member`'s
    (note 122 §2), every other role on the profile's own."""
    routes = _routes(workspace, profile)
    if routes is None:
        return ()
    chosen = options or {}
    declared = workspace.models.options.get(profile, {})
    members = workspace.models.simulators.get(profile, {})
    found: set[str] = set()
    for role in roles:
        route = routes.get(role)
        if route is None:
            continue
        if role in chosen and chosen[role] in declared:
            route = declared[chosen[role]]
        elif member is not None and role.startswith("customer.") and member in members:
            route = members[member]
        found.add(route.backend)
    return tuple(sorted(found))


def episode_claim(
    workspace: Workspace,
    profile: str,
    agent: str,
    *,
    option: str | None = None,
    options: Mapping[str, str] | None = None,
    member: str | None = None,
) -> Claim:
    """What one episode of `agent` claims (B124.21): its modules' backends, each module on its
    option in `options`, else on `option`, else on the profile's route; its customers' on
    `member`, if any; and its arm, the modules' options."""
    found = next((a for a in workspace.agents if a.id == agent), None)
    if found is None:
        return Claim(backends=())
    chosen = options or {}
    modules = {
        module: picked
        for module in found.modules
        if (picked := chosen.get(module, option)) is not None
    }
    by_role = {f"agent.{agent}.{module}": picked for module, picked in modules.items()}
    roles = (
        *workspace.agent_roles(found),
        *(f"customer.{department}" for department in found.badges),
    )
    return Claim(
        backends=role_backends(workspace, profile, roles, options=by_role, member=member),
        arm=tuple(sorted(modules.items())),
    )


def journey_claim(workspace: Workspace, profile: str, agents: Sequence[str]) -> Claim:
    """B143.38: what one journey of a baseline holds while it plays: the servers its visits'
    agents and their customers call, so a lineage's journeys play at once, as a run of the
    processes plays them, at most as many as the narrowest of those servers allows."""
    backends = {b for agent in agents for b in episode_claim(workspace, profile, agent).backends}
    return Claim(backends=tuple(sorted(backends)))


def agent_backends(workspace: Workspace, profile: str, agent: str) -> tuple[str, ...]:
    """The backends one agent's episodes call on the profile's own routes: its modules' roles
    and its customers'."""
    return episode_claim(workspace, profile, agent).backends


def narrowest(workspace: Workspace, backends: Sequence[str]) -> Pacing | None:
    """The pacing of the backend with the fewest slots: what a sealed request carries."""
    paced = [p for b in backends if (p := workspace.models.backends[b].pacing) is not None]
    if len(paced) < len(set(backends)):
        return None
    return min(paced, key=lambda p: p.slots, default=None)


def run_paced[T, R](
    items: Sequence[T],
    work: Callable[[T], tuple[R, int, int]],
    pools: SlotPools,
    claims: Callable[[T], Claim],
) -> list[R]:
    """`work` for every item in its claim's slots; results in the items' order. The first
    failure stops what has not started and is raised once the started items finish."""
    found = run_paced_until(items, work, pools, claims)
    return [found[i] for i in range(len(items))]


def run_paced_until[T, R](
    items: Sequence[T],
    work: Callable[[T], tuple[R, int, int]],
    pools: SlotPools,
    claims: Callable[[T], Claim],
    stop: Callable[[Mapping[int, R]], bool] | None = None,
    on_stop: Callable[[], None] | None = None,
) -> dict[int, R]:
    """`work` for the items in their claims' slots, the first in the items' order that fits
    first, until `stop` holds on the results so far (by the items' positions) with nothing in
    flight: an item that finishes while it holds can make it false again, and the items
    resume (design note 137). `on_stop` is called once, the first time `stop` holds, so the
    caller can abort what is in flight (design note 138 §2); it must not block. The first
    failure stops what has not started and is raised once the started items finish."""
    if not items:
        return {}
    planned = [claims(item) for item in items]
    pending = list(range(len(items)))
    results: dict[int, R] = {}
    failures: list[BaseException] = []
    flying = [0]
    told = [False]

    def next_item() -> int | None:
        with pools.changed:
            while True:
                if failures or not pending:
                    return None
                if stop is not None and stop(dict(results)):
                    if on_stop is not None and not told[0]:
                        told[0] = True
                        on_stop()
                    if flying[0] == 0:
                        return None
                    pools.changed.wait()
                    continue
                index = next((i for i in pending if pools.try_take(planned[i])), None)
                if index is not None:
                    pending.remove(index)
                    flying[0] += 1
                    return index
                pools.changed.wait()

    def worker() -> None:
        while (index := next_item()) is not None:
            calls = throttled = 0
            try:
                result, calls, throttled = work(items[index])
                with pools.changed:
                    results[index] = result
                    # Design note 138 §2 (B138.6): the stop is asked after every result too,
                    # so once every item has started, a stop still aborts what is in flight.
                    if (
                        stop is not None
                        and on_stop is not None
                        and not told[0]
                        and stop(dict(results))
                    ):
                        told[0] = True
                        on_stop()
            except BaseException as error:  # raised below, in the caller
                with pools.changed:
                    failures.append(error)
            finally:
                with pools.changed:
                    flying[0] -= 1
                pools.give(planned[index], calls, throttled)

    width = min(len(items), pools.width(planned))
    with ThreadPoolExecutor(max_workers=width, thread_name_prefix="episode") as executor:
        for future in [executor.submit(worker) for _ in range(width)]:
            future.result()
    if failures:
        raise failures[0]
    return dict(sorted(results.items()))
