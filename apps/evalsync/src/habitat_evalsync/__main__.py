"""`python -m habitat_evalsync push|judge|pull`: a judge batch on stdin, the result on stdout
(design note 080).

Control starts this in evalsync's own environment, as it starts the learners. The request
carries the Langfuse project's keys and, for `push`, the judge roles' virtual keys, so they
never touch the disk. Progress goes to stderr; the last line on stdout is the result.
"""

import sys

from habitat_core.judging import JudgeBatch

from habitat_evalsync.shell.langfuse import (
    LangfuseClient,
    LangfuseError,
    SealedRefusedError,
    judge,
    pull,
    push,
)

USAGE = "usage: python -m habitat_evalsync push|judge|pull < batch.json"


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else ""
    if command not in ("push", "judge", "pull"):
        print(USAGE, file=sys.stderr)
        return 2
    batch = JudgeBatch.model_validate_json(sys.stdin.read())
    if batch.langfuse is None:
        print("the request names no Langfuse", file=sys.stderr)
        return 2
    client = LangfuseClient(batch.langfuse)
    try:
        if command == "push":
            print(push(batch, client).model_dump_json())
        elif command == "judge":
            print(judge(batch, client).model_dump_json())
        else:
            print(pull(batch, client).model_dump_json())
    except SealedRefusedError as error:
        print(str(error), file=sys.stderr)
        return 3
    except LangfuseError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
