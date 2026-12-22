# /// script
# requires-python = ">=3.13"
# ///
"""Design note 167: how experiment 9 reads under the evidence protocol, offline.

Rebuilds the shape of experiment 9 from the aggregate counts of the review of 16 Dec 2026
(every row is made here; none is a recorded one) and prints the five things the note's
first milestone asks for:

1. the class's count on the source snapshot, before and after the lab's replays are added;
2. the residual reading of the transfer plan before and after the second observe;
3. the coverage of the change's risks by the screen's guard points;
4. what the five repeated `run_loop` requests and the unchanged arm would have played;
5. the experiment's tokens reconciled, and what its result may be called.

    uv run --project packages/habitat-core python scripts/evidence_experiment_9.py

Nothing is read from a store and nothing is written.
"""

from collections.abc import Callable

from habitat_core.assignments import (
    IDENTITY,
    Assignment,
    HeldPlay,
    PlayIdentity,
    measurement,
    read_record,
)
from habitat_core.evidence import (
    Case,
    EvidenceRow,
    ObservationKey,
    WorkKey,
    continue_problem,
    reduce_evidence,
    residual,
)
from habitat_core.evidence_rank import Proposal, Range, Tried, rank
from habitat_core.evidence_report import Reconciliation, claim, coverage

OLD, NEW = "sha256:start", "sha256:adopted"
# The review's aggregates (review-results.txt): the learning surveys, the class's held-out
# steps, the second observe, and the tokens.
DEV_SURVEY, DEV_TRANSFERS, DEV_FAILED = 11, 6, 8
KAI_SURVEY, KAI_TRANSFERS, KAI_FAILED = 13, 11, 7
HELD_OUT_REPLAYS, HELD_OUT_TASKS = 120, 10
NOW_KINDS = ("wrong_write",) * 5 + ("missing_write", "communication")


def _row(agent: str, case: str, **given: object) -> EvidenceRow:
    values: dict[str, object] = {
        "origin": "source", "part": "learning", "agent": agent, "digest": OLD,
        "key": ObservationKey(
            run=str(given.pop("run", "survey")), case_id=case,
            replicate=int(str(given.pop("replicate", 0))),
        ),
        "work": WorkKey(environment="commerce", department="airline", family=case),
    }  # fmt: skip
    return EvidenceRow.model_validate({**values, **given})


def surveys() -> list[EvidenceRow]:
    rows: list[EvidenceRow] = []
    for agent, played, transfers, failed in (
        ("dev", DEV_SURVEY, DEV_TRANSFERS, DEV_FAILED),
        ("kai", KAI_SURVEY, KAI_TRANSFERS, KAI_FAILED),
    ):
        for n in range(played):
            # A transfer is a symptom whether or not the case failed: a required one passes.
            moved, lost = n < transfers, n < failed
            rows.append(
                _row(
                    agent, f"{agent}-task-{n}", outcome="fail" if lost else "pass",
                    symptoms=("transfer",) if moved else (),
                    failure="transfer" if moved and lost else "",
                )
            )  # fmt: skip
    return rows


def replays() -> list[EvidenceRow]:
    """The lab's own held-out replays of Dev's class: many plays of few tasks."""
    return [
        _row(
            "dev", f"dev-held-{n % HELD_OUT_TASKS}", origin="experiment", part="held_out",
            run=f"exp-{1 + n % 9}", replicate=1 + n // HELD_OUT_TASKS, outcome="fail",
            symptoms=("transfer",), failure="transfer", experiment=str(1 + n % 9),
            purpose="held_out", arm="unchanged", look=1,
        )
        for n in range(HELD_OUT_REPLAYS)
    ]  # fmt: skip


def second_observe() -> list[EvidenceRow]:
    return [
        _row(
            "dev", f"dev-task-{n}", origin="observation", run="observe-2", digest=NEW, batch=1,
            outcome="fail" if n < len(NOW_KINDS) else "pass",
            failure=NOW_KINDS[n] if n < len(NOW_KINDS) else "",
            symptoms=(NOW_KINDS[n],) if n < len(NOW_KINDS) else (),
        )
        for n in range(DEV_SURVEY)
    ]  # fmt: skip


def _transfers(agent: str) -> Callable[[Case], bool]:
    return lambda case: case.agent == agent and "transfer" in case.symptoms


def main() -> None:
    start = {"dev": OLD, "kai": OLD}
    adopted = {"dev": NEW, "kai": OLD}

    print("1. The source snapshot does not grow when the lab replays a class")
    before = reduce_evidence(surveys(), incumbent=start)
    after = reduce_evidence([*surveys(), *replays()], incumbent=start)
    for name, found in (("survey alone", before), ("with 120 held-out replays", after)):
        dev = found.source.demand("dev transfers", _transfers("dev"))
        kai = found.source.demand("kai transfers", _transfers("kai"))
        print(f"   {name}: Dev {dev.tally.failed} failed, {dev.per_1000} per 1,000; "
              f"Kai {kai.tally.failed} failed, {kai.per_1000} per 1,000")  # fmt: skip
    print(f"   same snapshot: {before.source.id == after.source.id}")
    cases, replicates, failed = after.history.reproducibility(lambda _: True)
    print(f"   the replays are history: {replicates} replicates of {cases} cases, {failed} "
          "failed (how reproducible, not how frequent)")  # fmt: skip
    used = [g for g in after.evaluation.groups if g.uses]
    print(f"   register: {len(used)} held-out groups used, "
          f"{len(after.evaluation.fresh)} fresh")  # fmt: skip

    print("\n2. The residual reading of the transfer plan")
    stale = reduce_evidence(surveys(), incumbent=adopted)
    fresh = reduce_evidence([*surveys(), *second_observe()], incumbent=adopted)
    for name, found in (("after the adoption, before an observe", stale),
                        ("after the second observe", fresh)):  # fmt: skip
        read = residual(found, "dev", "transfer")
        print(f"   {name}: {read.reading}")
        print(f"     continue_plan: {continue_problem(read) or 'legal'}")
    print(f"   Kai, unchanged: {residual(fresh, 'kai', 'transfer').reading}")
    print(f"   the baseline survey is unchanged: {stale.source.id == fresh.source.id}")

    print("\n3. Coverage of the change's risks by the screen's four guard points")
    risks = ("book_reservation", "cancel_reservation", "required_handoff", "valid_denial")
    print(f"   {coverage(risks, {'update_reservation_passengers': 2, 'other': 2}).text}")

    print("\n4. Evidence bought once")
    targets = [f"t{n}" for n in range(1, 10)]
    first = measurement(targets, 12, 1)
    again = measurement(targets, 12, 1, first.assignments)
    print(f"   first run_loop: {first.text}")
    print(f"   the five repeats: {again.text}; adds nothing: {again.adds_nothing}")
    identity = PlayIdentity.model_validate({name: f"sha256:{name}" for name in IDENTITY})
    held = [
        HeldPlay(
            assignment=Assignment(target=t, replicate=1, arm="unchanged"), identity=identity,
            run="exp-8", passed=False, tokens=6722,
        )
        for t in targets[:8]
    ]  # fmt: skip
    wanted = [a for a in first.assignments if a.arm == "unchanged"]
    hits, misses = read_record(wanted, identity, held)
    print(f"   the arm without the change: {len(hits)} read from the record, {len(misses)} "
          f"played ({misses[0].why})")  # fmt: skip

    print("\n5. What the experiment may report")
    tokens = Reconciliation(
        move_tokens=11_476_644, reused=82_916, call_tokens=15_491_739, checks=1_482_727
    )
    print(f"   {tokens.text}")
    print(f"   loop 1's 55.56 points: {claim(55.56, 9, 8, covering_check=False).text}")

    print("\n6. The ranking, with what was tried")
    proposals = [
        Proposal(
            name="dev: hide the transfer tool again", agent="dev",
            affected_per_1000=before.source.demand("d", _transfers("dev")).per_1000,
            improvement=Range(low=0.3, high=0.7), harm_per_1000=Range(low=50, high=250),
            minutes=Range(low=45, high=75), intervention="hide transfer_to_human_agents",
            hypothesis="transfers are mistakes", scope="dev: denials",
        ),
        Proposal(
            name="dev: wrong writes after the adoption", agent="dev", affected_per_1000=208.3,
            improvement=Range(low=0.1, high=0.5), minutes=Range(low=45, high=75),
            telling="compare the first proposed write with a permitted write in matched "
            "successes", telling_minutes=5,
        ),
        Proposal(
            name="kai: transfers", agent="kai",
            affected_per_1000=before.source.demand("k", _transfers("kai")).per_1000,
            improvement=Range(low=0.2, high=0.6), minutes=Range(low=45, high=75),
            telling="11 learning plays of Kai", telling_minutes=30,
        ),
    ]  # fmt: skip
    tried = [
        Tried(
            intervention="hide transfer_to_human_agents", hypothesis="transfers are mistakes",
            scope="dev: denials", outcome="reverted",
        )
    ]  # fmt: skip
    ranking = rank(proposals, tried)
    for item in ranking.ranked:
        print(f"   {item.text}")
    for left in ranking.left_out:
        print(f"   not ranked: {left.name}: {left.why}")
    if ranking.undecided:
        print(f"   order not decided: {ranking.undecided}; next: {ranking.next_observation}")
    print(f"   the simple ranking (severity x frequency): {', '.join(ranking.simple)}")


if __name__ == "__main__":
    main()
