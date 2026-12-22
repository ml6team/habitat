# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""A layers run and a gate a person job answers, in the stack, end to end (design notes 072,
075, 083, 103 and 121).

Against a running stack on the library desk (`make up PROFILE=test WORKSPACE=examples/
library-desk` for the scripted run):

1. the simulated person as a job serving the layers run (`--person scripted|model|off`);
2. the layers experiment `layers-e2e` (a prompt and a harness layer) as a `lab` job;
3. a restart of control (or, with `--restart learn`, of the learn service) in the middle of
   the prompt step's round;
4. waits until the lab job has finished, then checks that it was interrupted and resumed,
   recorded each proposal, evaluation and step once, and that the run's total spend equals
   the sum of its steps (note 103);
5. a person runs the context gate by hand in supervised mode on a candidate the run
   proposed; the person job answers its request (or, with `--person off`, it waits); no
   request is answered twice, and the scorecard shows people's numbers.

    uv run --script scripts/stack_e2e.py [--project habitat] [--profile test] [--person scripted]

The profile defaults to the one the stack's gateway was rendered for (`make up PROFILE=...`);
another profile is refused, since its jobs would run on the stack's models under the wrong
label. Standard library only; it drives the stack through `docker compose exec control
habitat`. Prints what happened and exits 1 when a check fails, 2 when the profile does not
match the stack.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field

EXPERIMENT = "layers-e2e"
RUN = f"exp-{EXPERIMENT}-layers-s0"
AGENT = "robin"
POLL_S = 3.0


@dataclass
class Stack:
    project: str
    profile: str
    log: list[str] = field(default_factory=lambda: list[str]())
    started: float = field(default_factory=time.monotonic)

    def compose(self, *args: str, check: bool = True) -> str:
        done = subprocess.run(
            ["docker", "compose", "-p", self.project, *args],
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        if check and done.returncode != 0:
            raise SystemExit(f"docker compose {' '.join(args)} failed:\n{done.stderr[-2000:]}")
        return done.stdout

    def habitat(self, *args: str) -> str:
        return self.compose("exec", "-T", "control", "habitat", *args)

    def say(self, text: str) -> None:
        line = f"[{time.monotonic() - self.started:7.1f}s] {text}"
        self.log.append(line)
        print(line, flush=True)

    def jobs(self) -> list[dict[str, object]]:
        ids = [
            line.split()[0]
            for line in self.habitat("jobs", "list", "--all").splitlines()
            if line.startswith("job-")
        ]
        return [json.loads(self.habitat("jobs", "show", job)) for job in ids]

    def events(self, run: str = RUN) -> list[dict[str, object]]:
        """The run's log as complete lines: a line still being appended has no newline yet
        and waits for the next read, as the run's store reads it (B069.16). On the Postgres
        store (note 150, amendment of 20 Nov 2026) the log is read through an export of the
        run, since no file holds it."""
        out = f"/tmp/stack-e2e-{run}"
        text = self.compose(
            "exec",
            "-T",
            "control",
            "sh",
            "-c",
            f"if [ -f /data/{run}/events.jsonl ]; then cat /data/{run}/events.jsonl; "
            f"else rm -rf {out} && habitat export --out {out} --run {run} --no-spans >/dev/null "
            f"&& cat {out}/runs/{run}/events.jsonl; fi",
        )
        complete = text[: text.rfind("\n") + 1]
        return [json.loads(line) for line in complete.splitlines() if line.strip()]


def stack_profile(project: str) -> str | None:
    """The profile the stack's gateway was rendered for: the `--profile` of its
    gateway-config container's command; none when the stack has no such container."""
    found = subprocess.run(
        ["docker", "compose", "-p", project, "ps", "-a", "-q", "gateway-config"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    ids = found.stdout.split()
    if found.returncode != 0 or not ids:
        return None
    inspected = subprocess.run(
        ["docker", "inspect", "-f", "{{json .Args}}", ids[0]],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if inspected.returncode != 0:
        return None
    args = json.loads(inspected.stdout)
    return next((a.split("=", 1)[1] for a in args if a.startswith("--profile=")), None)


def kind(job: dict[str, object]) -> str:
    spec = job["job"]["spec"]  # type: ignore[index]
    layer = spec.get("layer")  # type: ignore[union-attr]
    return f"{spec['kind']}:{layer}" if layer else str(spec["kind"])  # type: ignore[index]


def wait(stack: Stack, what: str, done: object, deadline_s: float, poll: float = POLL_S) -> None:
    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        if done():  # type: ignore[operator]
            stack.say(f"{what}: done")
            return
        time.sleep(poll)
    raise SystemExit(f"{what}: not done after {deadline_s:.0f}s")


def answers(events: list[dict[str, object]]) -> dict[int, list[dict[str, object]]]:
    """Every event that names a request, by the request's seq (note 060)."""
    found: dict[int, list[dict[str, object]]] = {}
    for event in events:
        payload = event["payload"]
        named = payload.get("request")  # type: ignore[union-attr]
        if isinstance(named, int):
            found.setdefault(named, []).append(event)
    return found


def requests(events: list[dict[str, object]]) -> dict[int, dict[str, object]]:
    return {
        int(e["seq"]): e["payload"]  # type: ignore[arg-type, misc]
        for e in events
        if e["payload"]["type"] == "PersonRequested"  # type: ignore[index]
    }


def gate_request(stack: Stack) -> tuple[int, dict[str, object] | None] | None:
    """The context gate's decision request and the event that answered it, if any."""
    events = stack.events()
    raised = [
        seq
        for seq, payload in requests(events).items()
        if payload["subject"]["kind"] == "decision" and payload.get("layer") == "context"  # type: ignore[index]
    ]
    if not raised:
        return None
    found = answers(events).get(raised[-1], [])
    return raised[-1], (found[0] if found else None)


def person_job(stack: Stack) -> str | None:
    return next(
        (str(j["job"]["id"]) for j in stack.jobs() if kind(j) == "person"),  # type: ignore[index]
        None,
    )


def statuses(stack: Stack) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for job in stack.jobs():
        found.setdefault(kind(job), []).append(str(job["status"]))
    return found


def lab_events(stack: Stack, types: tuple[str, ...]) -> list[dict[str, object]]:
    return [e for e in stack.events() if e["payload"]["type"] in types]  # type: ignore[index]


def round_running_with_episodes(stack: Stack) -> bool:
    """One shell in the container: the first step's round record holds two episodes, whichever
    layer the run probes first (the cheapest unmeasured, note 098)."""
    found = stack.compose(
        "exec", "-T", "control", "sh", "-c",
        f"for f in /data/{RUN}/rounds/*/record.jsonl; do test -f $f && wc -l < $f; done; true",
    )  # fmt: skip
    return any(int(n) >= 2 for n in found.split() if n.isdigit())


def restart(stack: Stack, what: str, workspace: str) -> None:
    if what in ("control", "learn"):
        stack.say(f"restarting {what} in the middle of a step's round")
        stack.compose("restart", what)
        return
    stack.say("make down, then make up, in the middle of a step's round")
    for target in (["down"], ["up", f"PROFILE={stack.profile}", f"WORKSPACE={workspace}"]):
        done = subprocess.run(
            ["make", *target], env={**os.environ, "COMPOSE_PROJECT_NAME": stack.project},
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        if done.returncode != 0:
            raise SystemExit(f"make {target[0]} failed:\n{done.stderr[-2000:]}")
    stack.say("the stack is up again")


def check_once(stack: Stack) -> list[str]:
    """Each proposal, evaluation and step of the run recorded once (B121.6)."""
    failures: list[str] = []
    keys = [
        (
            e["payload"]["type"],  # type: ignore[index]
            e["payload"].get("candidate") if e["payload"]["type"] != "LabStepped" else None,  # type: ignore[index,union-attr]
            e["payload"].get("split", ""),  # type: ignore[union-attr]
            e["payload"].get("round") or e["payload"].get("step"),  # type: ignore[union-attr]
        )
        for e in lab_events(stack, ("CandidateProposed", "CandidateEvaluated", "LabStepped"))
    ]
    stack.say(f"the run recorded {len(keys)} proposals, evaluations and steps")
    if not keys or len(keys) != len(set(keys)):
        failures.append("the run's proposals, evaluations or steps are missing or recorded twice")
    return failures


def check_spend(stack: Stack) -> list[str]:
    """The run's total is the meter's for its account, and the steps sum to it (note 103)."""
    stopped = [
        e["payload"]
        for e in lab_events(stack, ("LabStopped",))
        if e["payload"].get("layer") is None  # type: ignore[union-attr]
    ]
    steps = lab_events(stack, ("LabStepped",))
    if not stopped:
        return ["the run never stopped"]
    total = float(stopped[-1]["spend"]["usd"])  # type: ignore[index]
    tokens = int(stopped[-1]["spend"]["tokens"])  # type: ignore[index]
    summed = sum(int(e["payload"]["spend"]["tokens"]) for e in steps)  # type: ignore[index]
    stack.say(f"the run spent {tokens:,} tokens (${total:.4f}); its steps sum to {summed:,}")
    return [] if summed == tokens else [f"the steps sum to {summed:,} tokens, the run {tokens:,}"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default="habitat")
    parser.add_argument(
        "--profile", default=None, help="the stack's profile (default: read from the stack)"
    )
    parser.add_argument("--deadline", type=float, default=900.0, help="seconds per stage")
    parser.add_argument("--no-restart", action="store_true")
    parser.add_argument(
        "--restart",
        choices=("control", "learn", "stack"),
        default="control",
        help="restart control, the learn service, or the whole stack with make down and make up",
    )
    parser.add_argument("--workspace", default="fixtures/library-desk")
    parser.add_argument(
        "--person",
        choices=("scripted", "model", "off"),
        default="scripted",
        help="the simulated person as a job (note 083): scripted, its personas, or none",
    )
    parser.add_argument(
        "--only",
        choices=("layers", "gate"),
        default=None,
        help="run one of the two checks (B121.6); the gate needs the layers run's candidates",
    )
    options = parser.parse_args()
    running = stack_profile(options.project)
    if options.profile is None:
        options.profile = running or "test"
    elif running is not None and options.profile != running:
        print(
            f"the stack {options.project} routes models for the {running} profile, not "
            f"{options.profile}: run with --profile {running} (make stack-e2e PROFILE={running}), "
            f"or make down and make up PROFILE={options.profile} "
            f"WORKSPACE={options.workspace} first",
            file=sys.stderr,
        )
        return 2
    person = options.person != "off"
    stack = Stack(options.project, options.profile)
    profile = ("--profile", options.profile)
    failures: list[str] = []

    if options.only in (None, "layers"):
        found = statuses(stack)
        if not found.get("lab"):
            stack.say(f"the layers experiment {EXPERIMENT} as a job")
            stack.habitat(
                "jobs", "submit", "experiment", EXPERIMENT, "--workspace", "/workspace", *profile
            )
        if not options.no_restart and "succeeded" not in found.get("lab", []):
            wait(
                stack,
                "a step's round has run two episodes",
                lambda: round_running_with_episodes(stack),
                options.deadline,
                poll=0.5,
            )
            restart(stack, options.restart, options.workspace)
        wait(stack, "the lab job", lambda: "succeeded" in statuses(stack).get("lab", []),
             options.deadline * 3)  # fmt: skip
        lab = next(j for j in stack.jobs() if kind(j) == "lab")
        stack.say(
            f"lab job: {lab['status']}, interrupted {lab['interruptions']} times, "
            f"{lab['attempts']} failed attempts"
        )
        if not options.no_restart and int(lab["interruptions"]) < 1:  # type: ignore[arg-type]
            failures.append("the lab job was not interrupted by the restart")
        failures.extend(check_once(stack))
        failures.extend(check_spend(stack))

    if options.only in (None, "gate"):
        if person and person_job(stack) is None:
            stack.say(f"the simulated person as a job ({options.person}), serving {RUN}")
            mode = (
                ("--scripted", "/workspace/scripted/person.yaml")
                if options.person == "scripted"
                else ()
            )
            stack.habitat(
                "jobs", "submit", "person", "--workspace", "/workspace", "--run", RUN,
                "--interval", "5", *mode, *profile,
            )  # fmt: skip
        proposed = [
            str(e["payload"]["candidate"])  # type: ignore[index]
            for e in lab_events(stack, ("CandidateProposed",))
            if e["payload"]["layer"] == "context"  # type: ignore[index]
        ]
        if not proposed:
            failures.append("the layers run proposed no context to gate")
        else:
            stack.say(f"a person gates the context {proposed[-1][7:19]} in supervised mode")
            stack.habitat(
                "gate", "--workspace", "/workspace", "--agent", AGENT, "--layer", "context",
                "--candidate", proposed[-1], "--run", RUN, "--defer", *profile,
            )  # fmt: skip
            if person:

                def gate_answered() -> bool:
                    found = gate_request(stack)
                    return found is not None and found[1] is not None

                wait(stack, "the simulated person answers the gate's request", gate_answered,
                     options.deadline)  # fmt: skip
            failures.extend(check_people(stack, expect_gate=person))
            failures.extend(check_requests(stack))
    for name, listed in sorted(statuses(stack).items()):
        stack.say(f"{name}: {', '.join(listed)}")
    for failure in failures:
        stack.say(f"FAILED: {failure}")
    return 1 if failures else 0


def check_requests(stack: Stack) -> list[str]:
    """No subject has two requests, and every handed-off episode or case has one (B085.8)."""
    failures: list[str] = []
    for run in (RUN,):
        events = stack.events(run)
        subjects: dict[str, int] = {}
        for payload in requests(events).values():
            subject = payload["subject"]["id"]  # type: ignore[index]
            subjects[subject] = subjects.get(subject, 0) + 1  # type: ignore[index]
        handed = {
            str(payload.get("case") or payload.get("episode_id"))
            for payload in (e["payload"] for e in events)
            if payload["type"] == "CaseHandedOff"  # type: ignore[index]
            or (payload["type"] == "EpisodeCompleted" and payload.get("handed_off"))  # type: ignore[index, union-attr]
        }
        copies = {s: n for s, n in subjects.items() if n > 1}
        missing = sorted(handed - subjects.keys())
        stack.say(
            f"{run}: {len(handed)} handed off, {len(subjects)} subjects with requests, "
            f"{len(copies)} with more than one, {len(missing)} handed off without one"
        )
        if copies:
            failures.append(f"{run}: subjects with more than one request: {copies}")
        if missing:
            failures.append(f"{run}: handed off without a request: {missing}")
    return failures


def check_people(stack: Stack, expect_gate: bool) -> list[str]:
    """The gate answered by the simulated person, no request answered twice, and the
    scorecard's people's numbers, real and simulated apart (notes 062 and 083)."""
    failures: list[str] = []
    found = gate_request(stack)
    if found is None or found[1] is None:
        if expect_gate:
            failures.append("the simulated person did not answer the context gate's request")
    else:
        seq, answer = found
        actor = answer["actor"]  # type: ignore[index]
        stack.say(
            f"the gate's request at seq {seq} was answered by {actor['id']} "  # type: ignore[index]
            f"({actor['kind']}, digest {str(actor.get('digest'))[:19]}): "  # type: ignore[union-attr]
            f"{answer['payload']['type']}"  # type: ignore[index]
        )
        if actor["kind"] != "simulated_person" or not actor.get("digest"):  # type: ignore[index,union-attr]
            failures.append("the gate's request was not answered by a simulated person")
    for run in (RUN,):
        events = stack.events(run)
        twice = {seq: len(found) for seq, found in answers(events).items() if len(found) > 1}
        raised = requests(events)
        answered = answers(events)
        simulated = sum(
            1
            for seq in raised
            if any(e["actor"]["kind"] == "simulated_person" for e in answered.get(seq, ()))  # type: ignore[index]
        )
        stack.say(f"{run}: {len(raised)} requests, {simulated} answered by the simulated person")
        if twice:
            failures.append(f"{run}: requests answered twice: {twice}")
        card = json.loads(
            stack.habitat("scorecard", "--workspace", "/workspace", "--run", run, "--json")
        )["environment"]
        for row in card["requests"]:
            stack.say(
                f"  {run} {row['route']}/{row['loop']}: {row['raised']} raised, "
                f"{row['answered_real']} by real people, {row['answered_simulated']} by "
                f"simulated, {row['withdrawn']} withdrawn, {row['open']} open"
            )
            if row["answered_real"]:
                failures.append(f"{run}: real people's answers where none were given")
        for measure in ("verification", "decided"):
            split = card[measure]
            stack.say(f"  {run} {measure}: all {split['all']}, real people only {split['real']}")
    return failures


if __name__ == "__main__":
    sys.exit(main())
