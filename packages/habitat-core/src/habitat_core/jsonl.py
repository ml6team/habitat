"""JSONL import and export of event logs (design note 001). Pure: text in, text out."""

from pydantic import BaseModel, ConfigDict, ValidationError

from .events import Envelope, Log, envelope_json
from .problems import Problem, Problems
from .state import RunState, check, fold


class Loaded(BaseModel):
    model_config = ConfigDict(frozen=True)

    log: Log
    state: RunState


class Rejected(BaseModel):
    model_config = ConfigDict(frozen=True)

    problems: Problems


def export_jsonl(log: Log) -> str:
    return "".join(envelope_json(envelope) + "\n" for envelope in log)


def parse_jsonl(text: str) -> Log | Rejected:
    envelopes: list[Envelope] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            envelopes.append(Envelope.model_validate_json(line))
        except ValidationError as error:
            first = error.errors()[0]
            where = ".".join(str(part) for part in first["loc"])
            return Rejected(
                problems=(
                    Problem(code="unparseable", message=f"{where}: {first['msg']}", line=number),
                )
            )
    return tuple(envelopes)


def load(text: str) -> Loaded | Rejected:
    parsed = parse_jsonl(text)
    if isinstance(parsed, Rejected):
        return parsed
    problems = check(parsed)
    if problems:
        return Rejected(problems=problems)
    return Loaded(log=parsed, state=fold(parsed))
