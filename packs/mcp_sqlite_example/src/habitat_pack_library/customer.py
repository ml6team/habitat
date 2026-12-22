"""The replayed customer as a Habitat `Counterpart` (design note 019)."""

from typing import Literal

from habitat_core.domain import CounterpartReply, ModelEndpoint, Turn

from habitat_pack_library.core.replay import Script, reply
from habitat_pack_library.core.tasks import task
from habitat_pack_library.pack import PACK, LibraryEnvironment


class ReplayCustomer:
    """Answers each agent message with the task's next scripted move; no model, no cursor."""

    kind: Literal["simulator", "human", "replay"] = "replay"

    def __init__(self, script: Script) -> None:
        self._script = script

    def respond(self, transcript: tuple[Turn, ...]) -> CounterpartReply:
        return reply(self._script, transcript)


def counterpart(
    pack: LibraryEnvironment,
    task_id: str,
    model: ModelEndpoint | None,  # noqa: ARG001 - a replayed customer needs no model
) -> ReplayCustomer:
    if pack.name != PACK:
        raise ValueError(f"the library's customer needs the library pack, not {pack.name!r}")
    return ReplayCustomer(task(task_id).script)
