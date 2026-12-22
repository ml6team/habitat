"""`python -m habitat_learn context|harness|meta|digest|plan|attempt`: one round, one digest
draft, a learning loop's plan or one attempt of its phase, request on stdin, result on stdout.

Control starts this in the learn app's own environment (design notes 023, 042 and 049). The
request carries a model key, so it never touches the disk; the job API's token comes in the
environment. Progress goes to stderr; the last line on stdout is the result. Note 121 removed
the `lessons` and `code` commands with the lessons writer and the code proposer. Design note
103: a context or harness round's reflection calls are admitted by the same job API. Design
note 107 §6: `digest` drafts a department's policy digest with one reflection call; it asks no
job API, so it needs no token, and its draft is printed, never registered. Design note 138:
`plan` asks for a loop's plan and `attempt` makes one attempt's analysis and change; both ask
the job API only to admit their calls, so a refused call ends them with that reason in their
result, as a bad answer does.
"""

import os
import sys

from habitat_core.learning import (
    AttemptRequest,
    AttemptResult,
    ContextRequest,
    DigestRequest,
    HarnessRequest,
    MetaRequest,
    PlanRequest,
    PlanResult,
)

from habitat_learn.shell.attempt_round import run_attempt, run_plan
from habitat_learn.shell.digest import draft_digest
from habitat_learn.shell.gepa_round import run_round
from habitat_learn.shell.harness_round import run_harness_round
from habitat_learn.shell.jobs import (
    JobClient,
    JobDefectError,
    JobsUnavailableError,
    RoundStopped,
)
from habitat_learn.shell.meta_round import run_meta_round
from habitat_learn.shell.models import Models

EX_TEMPFAIL = 75
# Design note 102: a defect stops the round; control records it as failed, never as a score.
EX_SOFTWARE = 70
USAGE = "usage: python -m habitat_learn context|harness|meta|digest|plan|attempt < request.json"


def _token() -> str | None:
    token = os.environ.get("HABITAT_JOBS_TOKEN")
    if not token:
        print("HABITAT_JOBS_TOKEN is not set", file=sys.stderr)
    return token or None


def exit_code(error: BaseException) -> int | None:
    """The exit code an error ends a round with; none for one the round does not expect.
    75 when the job API stopped answering (design note 072: retry, it resumes from its
    checkpoint); 70 for a defect control reported (design note 102)."""
    if isinstance(error, JobsUnavailableError):
        return EX_TEMPFAIL
    if isinstance(error, JobDefectError):
        return EX_SOFTWARE
    return None


def main(argv: list[str]) -> int:
    """The round's exit code: 0 with the result on stdout, else `exit_code`'s."""
    try:
        return _round(argv)
    except (JobsUnavailableError, JobDefectError) as error:
        print(f"stopped: {error}", file=sys.stderr)
        code = exit_code(error)
        assert code is not None
        return code


def _round(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else ""
    if command not in ("context", "harness", "meta", "digest", "plan", "attempt"):
        print(USAGE, file=sys.stderr)
        return 2
    text = sys.stdin.read()
    if command == "digest":
        return _digest(text)
    token = _token()
    if token is None:
        return 2
    if command == "context":
        request = ContextRequest.model_validate_json(text)
        jobs = JobClient(request.jobs_url, token)
        try:
            print(run_round(request, jobs, models=Models(admission=jobs)).model_dump_json())
        finally:
            jobs.close()
        return 0
    if command in ("plan", "attempt"):
        return _phase(command, text, token)
    if command == "meta":
        meta = MetaRequest.model_validate_json(text)
        jobs = JobClient(meta.jobs_url, token)
        try:
            print(run_meta_round(meta, jobs).model_dump_json())
        finally:
            jobs.close()
        return 0
    harness = HarnessRequest.model_validate_json(text)
    jobs = JobClient(harness.jobs_url, token)
    try:
        print(run_harness_round(harness, jobs, models=Models(admission=jobs)).model_dump_json())
    finally:
        jobs.close()
    return 0


def _phase(command: str, text: str, token: str) -> int:
    """Design note 138: a loop's plan or one attempt, its calls admitted on the job API; a call
    control refuses ends it with the refusal as its reason (control reads the meter itself)."""
    if command == "plan":
        plan = PlanRequest.model_validate_json(text)
        jobs = JobClient(plan.jobs_url, token)
        try:
            models = Models(admission=jobs)
            try:
                found: PlanResult | AttemptResult = run_plan(plan, models)
            except RoundStopped as stop:
                found = PlanResult(
                    discarded=f"the call was refused: {stop.refused.text}", usage=models.usage()
                )
        finally:
            jobs.close()
        print(found.model_dump_json())
        return 0
    attempt = AttemptRequest.model_validate_json(text)
    jobs = JobClient(attempt.jobs_url, token)
    try:
        models = Models(admission=jobs)
        try:
            found = run_attempt(attempt, models)
        except RoundStopped as stop:
            found = AttemptResult(
                refused=f"a call was refused: {stop.refused.text}", usage=models.usage()
            )
    finally:
        jobs.close()
    print(found.model_dump_json())
    return 0


def _digest(text: str) -> int:
    """A digest draft (design note 107 §6): 0 with the draft on stdout; 1 when the gateway
    refused the call for its key's budget, with nothing on stdout."""
    request = DigestRequest.model_validate_json(text)
    try:
        draft = draft_digest(request, Models())
    except RoundStopped as stop:
        print(f"stopped: {stop.refused.text}", file=sys.stderr)
        return 1
    print(draft.model_dump_json())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
