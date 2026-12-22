"""A first draft of a department's policy digest (`python -m habitat_learn digest`, design note
107 §6): one call to the reflection model, read back as a digest of the current policy text with
the coverage check's report. The call goes through `Models`, so its usage is reported (design
note 100); a draft asks no job API, so nothing admits it, and the gateway's key for its role
bounds it. Nothing is registered: control writes the draft to a file for a person to edit.
"""

from habitat_core.learning import DigestDraft, DigestRequest

from habitat_learn.core.digest_draft import digest_prompt, read_digest
from habitat_learn.shell.models import Models


def draft_digest(request: DigestRequest, models: Models) -> DigestDraft:
    reflect = models.reflection(request.reflection)
    answer = reflect(digest_prompt(request.department, request.policy))
    return read_digest(request.department, request.policy, answer, models.usage())
