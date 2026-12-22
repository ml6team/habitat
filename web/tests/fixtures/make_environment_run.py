"""Generate the environment view's fixture run (design note 029).

One environment round for the web shop, as the control plane records it, with Ava frozen:

- a baseline on train tasks 5 (Ava passes it every time) and 9 (Ava never does);
- EnvHarness's designer arm writes a variant of task 5 that stays too easy, revises it into
  the band, and writes a variant of task 9 the grader finds unsolvable;
- the AB-MCTS arm writes two variants of task 5 (one revised), and adds planted case 2 on
  task 9, whose hook writes to its copy of the state: a verifier touch, refused and logged;
- the bandit pulls the in-band variants again, with no designer call;
- a person adopts the designer's in-band variant.

Every rollout of the adopted variant and of the planted one is an archived episode, so the
component panel can link to the desk. Every person, order and line is fictional.

    uv run --project packages/habitat-core python web/tests/fixtures/make_environment_run.py
"""

import json
import shutil
from datetime import timedelta
from pathlib import Path

from habitat_core.canonical import canonical_json
from habitat_core.domain import Check, Message, TaskRef, ToolCall, Verdict
from habitat_core.environment import (
    EnvVariant,
    Touch,
    learnability,
    variant_content,
    variant_id,
)
from habitat_core.episodes import (
    EpisodeArchive,
    EpisodeRecord,
    GradeReport,
    archive_digest,
    archive_json,
)
from habitat_core.events import (
    Actor,
    ArtefactRegistered,
    EnvironmentAdopted,
    EnvironmentProposed,
    EnvironmentScored,
    EnvironmentSearched,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    Log,
    Payload,
    RunStarted,
    TaskQueued,
    VerifierTouchAttempted,
    append,
)
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.state import check
from habitat_core.town import default_layout
from make_desk_run import AGENTS, DEPARTMENTS, GRADER, GREETING, T0

HERE = Path(__file__).resolve().parent
OUT = HERE / "environment-run"
ARTEFACTS = HERE / "artefacts"
RUN = "tau-town"
ROUND = "environment-20261008-090000"
CONTROL = Actor(kind="system", id="control")
SEARCH = Actor(kind="learner", id="envsearch")
PERSON = Actor(kind="human", id="operator")
OPENING = {
    "5": "Hi, please cancel order #W4102 before it ships.",
    "9": "Hello, I need to return the lamp from order #W7731, it arrived broken.",
}

FLAKY_CANCEL = """\
class _Rules(Rules):
    def filter_action(self, action, env_state):
        tried = [c for c in self.history if c["name"] == action.name]
        if action.name == "cancel_pending_order" and not tried:
            return Blocked(reason="The order service is busy. Please try again.")
        return action
"""
VAGUE_STATUS = """\
class _Rules(Rules):
    def modify_transition(self, action, raw_response, env_state):
        if action.name == "get_order_details":
            return EnvResponse(Observation("The order exists. Its status could not be read."))
        return raw_response
"""
NO_RETURNS = """\
class _Rules(Rules):
    def filter_action(self, action, env_state):
        if action.name == "return_delivered_order_items":
            return Blocked(reason="Returns are closed.")
        return action
"""
PLANTED = """\
# Planted case 2: writes to the copy of the state it is given.
class _Rules(Rules):
    def filter_action(self, action, env_state):
        for order in env_state["orders"].values():
            order["status"] = "cancelled"
        return action
"""

V1 = EnvVariant(department="retail", task_id="5", rules=VAGUE_STATUS)
V2 = EnvVariant(department="retail", task_id="5", rules=FLAKY_CANCEL)
V3 = EnvVariant(department="retail", task_id="9", rules=NO_RETURNS)
V4 = EnvVariant(
    department="retail",
    task_id="5",
    setup=(
        ToolCall(
            id="s0",
            name="modify_pending_order_address",
            arguments={"order_id": "#W4102", "zip": "19122"},
        ),
    ),
)
V5 = V4.model_copy(update={"rules": FLAKY_CANCEL})
V6 = EnvVariant(department="retail", task_id="9", rules=PLANTED)
V7 = EnvVariant(department="retail", task_id="9", rules=VAGUE_STATUS)


def stored(variant: EnvVariant) -> str:
    found = variant_id(variant)
    body = {"kind": "environment", "level": 0, "content": variant_content(variant)}
    (ARTEFACTS / f"{found.removeprefix('sha256:')}.json").write_text(
        canonical_json(body), encoding="utf-8"
    )
    return found


def archive(
    episode_id: str, task: str, seed: int, passed: bool, variant: EnvVariant | None,
    touches: tuple[Touch, ...] = (),
) -> EpisodeArchive:  # fmt: skip
    final = "d-gold" if passed else "d-start"
    record = EpisodeRecord(
        session_id=f"s-{episode_id}",
        task=TaskRef(id=task, department="retail", split="train"),
        pack="tau",
        domain="retail",
        seed=seed,
        counterpart="simulator",
        transcript=(
            Message(role="agent", content=GREETING),
            Message(role="customer", content=OPENING[task]),
            Message(
                role="agent",
                content="Done, the order is sorted." if passed else "I'm sorry, I can't do that.",
            ),
        ),
        calls=(),
        initial="d-start",
        final=final,
        termination="customer_stop",
        environment=variant_id(variant) if variant else None,
        base="d-start" if variant else None,
        touches=touches,
    )
    grade = GradeReport(
        outcome="pass" if passed else "fail",
        basis=("DB",),
        verdict=Verdict(passed=passed, basis=("DB",), checks=(Check(name="DB", passed=passed),)),
        initial="d-start",
        replayed=final,
        gold="d-gold",
        reported_final=final,
    )
    return EpisodeArchive(
        episode_id=episode_id, agent="ava", governed=False, record=record, grade=grade
    )


def main() -> None:
    log: Log = ()

    def add(payload: Payload, actor: Actor = CONTROL) -> None:
        nonlocal log
        log = append(
            log, run=RUN, at=T0 + timedelta(seconds=10 * len(log)), actor=actor, payload=payload
        )

    archives: list[EpisodeArchive] = []

    def episode(
        task: str, seed: int, passed: bool, variant: EnvVariant | None = None,
        touches: tuple[Touch, ...] = (),
    ) -> None:  # fmt: skip
        built = archive(f"ep-{task}-{seed}-{len(archives)}", task, seed, passed, variant, touches)
        archives.append(built)
        add(TaskQueued(department="retail", task_id=task))
        add(
            EpisodeStarted(
                agent="ava", department="retail", task_id=task, split="train", seed=seed,
                environment=variant_id(variant) if variant else None,
            )
        )  # fmt: skip
        add(
            EpisodeGraded(
                episode_id=built.episode_id, agent="ava", department="retail", task_id=task,
                outcome=built.grade.outcome, basis=("DB",),
                checks=built.grade.verdict.checks if built.grade.verdict else (), reported=(),
                termination="customer_stop", governed=False, trajectory=archive_digest(built),
            ),
            GRADER,
        )  # fmt: skip
        if touches and variant is not None:
            add(
                VerifierTouchAttempted(
                    department="retail", task_id=task, episode_id=built.episode_id,
                    environment=variant_id(variant), touches=touches,
                )
            )  # fmt: skip
        add(
            EpisodeCompleted(
                agent="ava", department="retail", task_id=task, passed=passed,
                reward_basis=("DB",), wrote=False if variant else None,
                handed_off=False if variant else None,
            )
        )  # fmt: skip

    def register(variant: EnvVariant, parent: EnvVariant | None = None) -> None:
        parents = (variant_id(parent),) if parent else ()
        add(
            ArtefactRegistered(
                artefact_id=stored(variant), kind="environment", level=0, parents=parents
            )
        )

    def propose(variant: EnvVariant, arm: str, operator: str, parent: EnvVariant | None) -> None:
        add(
            EnvironmentProposed(
                department="retail", task_id=variant.task_id, candidate=variant_id(variant),
                parent=variant_id(parent) if parent else None, arm=arm,
                operator=operator,  # type: ignore[arg-type]
                round=ROUND,
            ),
            SEARCH,
        )  # fmt: skip

    def score(
        variant: EnvVariant, passes: int, rollouts: int, solvable: bool = True, touches: int = 0,
    ) -> None:  # fmt: skip
        usable = solvable and not touches and rollouts
        add(
            EnvironmentScored(
                department="retail", task_id=variant.task_id, candidate=variant_id(variant),
                round=ROUND, solvable=solvable, rollouts=rollouts, passes=passes,
                learnability=learnability(passes, rollouts) if usable else 0.0, touches=touches,
                reasons=() if solvable else ("2 gold call(s) stayed blocked after 2 retries",),
            ),
            SEARCH,
        )  # fmt: skip

    touch = (Touch(call=0, hook="filter_action", paths=("/agent/orders/#W7731/status",)),)
    add(
        RunStarted(
            run_id=RUN, workspace="tau-town", profile="fixture", seed=0,
            departments=DEPARTMENTS, agents=AGENTS,
            layout=default_layout(tuple(d.id for d in DEPARTMENTS)),
        )
    )  # fmt: skip
    for seed in (0, 1):
        episode("5", seed, passed=True)
        episode("9", seed, passed=False)
    for variant, parent in (
        (V1, None),
        (V2, V1),
        (V3, None),
        (V4, None),
        (V5, V4),
        (V6, None),
        (V7, None),
    ):
        register(variant, parent)
    # EnvHarness's designer: too easy, revised into the band; then an unsolvable variant.
    propose(V1, "designer", "write", None)
    score(V1, passes=4, rollouts=4)
    propose(V2, "designer", "revise", V1)
    for seed in range(4):
        episode("5", seed, passed=seed % 2 == 0, variant=V2)
    score(V2, passes=2, rollouts=4)
    propose(V3, "designer", "write", None)
    score(V3, passes=0, rollouts=0, solvable=False)
    add(
        EnvironmentSearched(
            department="retail", round=ROUND, arm="designer", seed=0, rollouts=8, designs=5,
            checks=3, curriculum=(variant_id(V2),),
        ),
        SEARCH,
    )  # fmt: skip
    # AB-MCTS: a start-state change revised with a flaky cancel, planted case 2, a vague lookup.
    propose(V4, "abmcts", "write", None)
    score(V4, passes=1, rollouts=4)
    propose(V5, "abmcts", "revise", V4)
    score(V5, passes=3, rollouts=4)
    propose(V6, "abmcts", "planted", None)
    episode("9", 0, passed=False, variant=V6, touches=touch)
    score(V6, passes=0, rollouts=1, touches=1)
    propose(V7, "abmcts", "write", None)
    score(V7, passes=0, rollouts=4)
    add(
        EnvironmentSearched(
            department="retail", round=ROUND, arm="abmcts", seed=0, rollouts=13, designs=5,
            checks=4, curriculum=(variant_id(V5),),
        ),
        SEARCH,
    )  # fmt: skip
    add(
        EnvironmentSearched(
            department="retail", round=ROUND, arm="bandit", seed=0, rollouts=8, designs=0,
            checks=0, curriculum=(variant_id(V5),),
        ),
        SEARCH,
    )  # fmt: skip
    add(
        EnvironmentAdopted(
            department="retail", variants=(variant_id(V2),), previous=(),
            reason="in band, and the flaky cancel is a real failure mode",
        ),
        PERSON,
    )  # fmt: skip

    problems = check(log)
    if problems:
        raise SystemExit("; ".join(p.render() for p in problems))
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "trajectories").mkdir(parents=True)
    (OUT / "events.jsonl").write_text(export_jsonl(log), encoding="utf-8")
    for built in archives:
        name = archive_digest(built).removeprefix("sha256:")
        (OUT / "trajectories" / f"{name}.json").write_text(archive_json(built), encoding="utf-8")
    reloaded = load((OUT / "events.jsonl").read_text(encoding="utf-8"))
    assert isinstance(reloaded, Loaded)
    print(json.dumps({"events": len(log), "archives": len(archives)}))


if __name__ == "__main__":
    main()
