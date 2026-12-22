"""`python -m habitat_envsearch search`: one environment round, request on stdin, result on
stdout (design note 027).

Control starts this in the envsearch app's own environment, as it starts the context
learner. The request carries the designer model's key, so it never touches the disk; the
job API's token comes in the environment. Progress goes to stderr. The job API also admits
every call of the designer's model (design note 103); a search it stops still exits 0 with
its result.
"""

import os
import sys

from habitat_core.learning import SearchRequest

from habitat_envsearch.core.admission import max_output
from habitat_envsearch.shell.designer import EnvHarnessDesigner, model_client
from habitat_envsearch.shell.jobs import JobsEvaluator
from habitat_envsearch.shell.run import search


def main(argv: list[str]) -> int:
    if (argv[1] if len(argv) > 1 else "") != "search":
        print("usage: python -m habitat_envsearch search < request.json", file=sys.stderr)
        return 2
    request = SearchRequest.model_validate_json(sys.stdin.read())
    token = os.environ.get("HABITAT_JOBS_TOKEN")
    if not token:
        print("HABITAT_JOBS_TOKEN is not set", file=sys.stderr)
        return 2
    evaluator = JobsEvaluator(
        request.jobs_url,
        token,
        department=request.department,
        context=request.context,
        verdict=request.verdict,
    )
    designer = (
        EnvHarnessDesigner(
            model_client(request.designer),
            policy=request.policy,
            tools=request.tools,
            state_schema=request.state_schema,
            band=request.band,
            role=request.designer.role,
            admission=evaluator,
            max_output=max_output(request.designer.params),
        )
        if request.designer is not None
        else None
    )
    try:
        result = search(
            request, designer, evaluator, progress=lambda line: print(line, file=sys.stderr)
        )
    finally:
        evaluator.close()
    print(result.model_dump_json())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
