"""Which adapters a load may name in this environment (design note 163 §8): a shipped adapter,
reviewed in a pull request, in every environment; an agent's version only once a person
approved it here (B163.8, B163.9). Approvals are events of the environment's run `intake`,
which control records and this reads with control's role.
"""

from habitat_core.adapter_states import INTAKE_RUN, approved
from habitat_core.events import Envelope

from habitat_dataset.core.loads import LoadSpec
from habitat_dataset.shell.adapters import Adapter, shipped
from habitat_dataset.shell.authoring import saved_adapter
from habitat_dataset.shell.db import Database, Refusal


def intake_log(database: Database) -> tuple[Envelope, ...]:
    """The environment's run `intake`, in order."""
    with database.connect() as connection, connection.transaction():
        rows = connection.execute(
            "SELECT line FROM record.events WHERE run = %s ORDER BY seq", (INTAKE_RUN,)
        ).fetchall()
    return tuple(Envelope.model_validate_json(str(row[0])) for row in rows)


def _shipped(name: str, version: int) -> Adapter | None:
    try:
        found = shipped(name)
    except Refusal:
        return None
    return found if found.manifest.version == version else None


def spec_adapters(spec: LoadSpec, database: Database) -> dict[str, Adapter]:
    """The adapters a spec names, or `Refusal` naming the first not approved here."""
    found: dict[str, Adapter] = {}
    log: tuple[Envelope, ...] | None = None
    for reference in spec.sources:
        adapter = _shipped(reference.adapter, reference.version)
        if adapter is None:
            try:
                adapter = saved_adapter(database, reference.adapter_id)
            except Refusal:
                adapter = None
            log = intake_log(database) if log is None else log
            if adapter is not None and not approved(log, adapter.digest):
                adapter = None
        if adapter is None:
            raise Refusal(
                f"{reference.adapter_id} is not approved in this environment: nothing was written"
            )
        found[adapter.id] = adapter
    return found
