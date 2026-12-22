"""What the tests of the lab agent's moves share (design note 159, steps 4 and 5): the
synthetic world's loops through the runner under `harness.lab`, with every call of the
executor recorded and a run stopped before a named call and run again on the same store."""

import threading
import time
from dataclasses import dataclass
from typing import Any

from habitat_core.events import Log

from habitat_control.shell.lab import LabRunner, lab_run_name
from habitat_control.shell.lab_scenarios_synthetic import SyntheticScenariosExecutor

from .test_closed_open_items_feature import Store
from .test_harness_loop_feature import NAME, Ctx, Seen, StoppedError

# B159.133: when set, each survey of an `observe` move waits here until as many are in flight
# as the barrier has parties; a survey played alone breaks it and fails the run.
MEET: dict[str, threading.Barrier] = {}


@dataclass
class LabSeen(Seen):
    """Step 3's recorder, with the calls steps 4 and 5 add."""

    def survey_visits(self, *args: Any) -> Any:
        meet = MEET.get("observe")
        if meet is not None and str(args[4]).startswith("observe-"):
            meet.wait()
        return super().survey_visits(*args)

    def for_agent(self, agent: str, store: str) -> "LabSeen":
        return LabSeen(self.inner.for_agent(agent, store), self.run, self.calls, self.stop)

    def index_loop(self, loop: int, experiment_run: int = 1) -> Any:
        self._call("index_loop", "", (loop, experiment_run))
        return self.inner.index_loop(loop, experiment_run)

    def choose(self, ask: Any) -> Any:
        self._call("choose", f"m{ask.move}", ask)
        return self.inner.choose(ask)

    def review(self, ask: Any) -> Any:
        self._call("review", "", ask)
        return self.inner.review(ask)

    def remember(self, ask: Any) -> Any:
        self._call("remember", ask.entry, ask)
        return self.inner.remember(ask)


def play(ctx: Ctx, count: int | None = None, again: bool = False) -> None:
    """The experiment's loops, one after another, or its first `count`; with `again`, each
    run twice on its store, the first stopped where `ctx.stop` says. The spec's loops are
    its ceilings' product (B159.80)."""
    lab = ctx.harness["lab"]
    loaded = ctx.loaded(list(range(lab["max_loops"] * lab["max_experiment_runs"])))
    logs: list[tuple[str, Log]] = []
    for seed in loaded.spec.seeds[:count]:
        run_id = lab_run_name(NAME, seed, simulated=True)
        store = Store(ctx.root, ctx.tmp / "submitted", run_id, seed)
        for _ in range(2 if again else 1):
            inner = SyntheticScenariosExecutor(
                spec=loaded.spec, seed=seed, run_id=run_id, world=ctx.world,
                earlier_logs=tuple(reversed(logs)), task_partitions=ctx.partitions,
            )  # fmt: skip
            runner = LabRunner(
                store=store, loaded=loaded, seed=seed,  # type: ignore[arg-type]
                executor=LabSeen(inner, run_id, ctx.calls, ctx.stop),  # type: ignore[arg-type]
                synthetic=True, clock=time.time,
            )  # fmt: skip
            try:
                runner.run()
            except StoppedError:
                assert again, "a run stopped that was not asked to"
        logs.append((run_id, store.read()))
    ctx.logs = logs
