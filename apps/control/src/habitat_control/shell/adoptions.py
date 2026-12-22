"""A person adopts a baseline version from the page (note 119 and 055 amendments of 21 Oct
2026): the same route the Gate's approvals take (note 054), the person's token in a header.
The adoption itself is `habitat_control.shell.baselines.adopt`, run by the caller's `adopt`."""

import hmac
from collections.abc import Callable, Sequence
from typing import Literal

from habitat_core.events import Actor, BaselineVersionAdopted
from habitat_core.study_types import BaselineReason
from pydantic import BaseModel, ConfigDict

from habitat_control.shell.approvals import Refused

BASELINES_PREFIX = "/api/baselines/"
ADOPT_SUFFIX = "/adopt"


class AdoptRequest(BaseModel):
    """What the page sends: why, what it cites (an incorporating run and its candidates), and
    the person's note."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: BaselineReason
    cites: tuple[str, ...] = ()
    note: str = ""


class Adopted(BaseModel):
    model_config = ConfigDict(frozen=True)

    baseline: str
    version: int
    content_id: str
    reason: str
    person: str
    diff: tuple[str, ...] = ()  # what differs from the parent, per layer and scan field


# The caller's adoption: the version adopted, or why not (unknown: the lineage is not the
# workspace's; refused: the baseline's rules refuse it).
Adopt = Callable[
    [str, BaselineReason, Sequence[str], str, Actor],
    BaselineVersionAdopted | tuple[Literal["unknown", "refused"], str],
]


class BaselineDesk:
    """Adopts for a person holding the decisions token; the token's holder is recorded."""

    def __init__(self, adopt: Adopt, token: str, person: Actor) -> None:
        self._adopt = adopt
        self._token = token
        self._person = person

    def adopt(self, name: str, request: AdoptRequest, token: str | None) -> Adopted | Refused:
        if token is None or not hmac.compare_digest(token, self._token):
            return Refused(detail="adopting a baseline needs the person's token", status=401)
        found = self._adopt(name, request.reason, request.cites, request.note, self._person)
        if isinstance(found, tuple):
            kind, detail = found
            return Refused(detail=detail, status=404 if kind == "unknown" else 409)
        return Adopted(
            baseline=found.baseline, version=found.version, content_id=found.content_id,
            reason=found.reason, person=self._person.id, diff=found.diff,
        )  # fmt: skip


def workspace_adopt(settings_for: Callable[[], object]) -> Adopt:
    """The page's adoption on the workspace: what `habitat baseline adopt` does, the services
    read only for a scan, a lineage the constitution lacks unknown, a refusal its reason."""

    def adopt_on_page(
        name: str, reason: BaselineReason, cites: Sequence[str], note: str, person: Actor
    ) -> BaselineVersionAdopted | tuple[Literal["unknown", "refused"], str]:
        from habitat_control.shell import services
        from habitat_control.shell.baselines import BaselineError, adopt, conditions_settings
        from habitat_control.shell.runner import Settings

        settings = settings_for()
        assert isinstance(settings, Settings)
        if name not in conditions_settings(settings).baselines:
            return "unknown", f"the workspace has no baseline {name!r}"
        try:
            scans = reason == "new_scan" or (reason == "incorporate" and bool(cites))
            running = services.require(settings.data_dir) if scans else None
            return adopt(
                settings, running, name, reason, actor=person, cites=tuple(cites), note=note
            )
        except (services.ServiceError, BaselineError) as error:
            return "refused", str(error)

    return adopt_on_page
