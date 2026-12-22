"""`python -m habitat_evalsync_genai judge`: a judge batch on stdin, the answers on stdout
(design note 080). No transport is bound before the Google Cloud project exists (M2b), so
every episode comes back unscored with the reason."""

import sys

from habitat_core.judging import JudgeBatch

from habitat_evalsync_genai.shell.client import judge


def main(argv: list[str]) -> int:
    if (argv[1] if len(argv) > 1 else "") != "judge":
        print("usage: python -m habitat_evalsync_genai judge < batch.json", file=sys.stderr)
        return 2
    batch = JudgeBatch.model_validate_json(sys.stdin.read())
    print(judge(batch, transport=None).model_dump_json())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
