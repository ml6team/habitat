"""A problem found while checking a log, a workspace or a configuration."""

from pydantic import BaseModel, ConfigDict


class Problem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    message: str
    seq: int | None = None
    line: int | None = None
    file: str | None = None
    path: str | None = None

    def render(self) -> str:
        where = [
            part
            for part in (
                self.file,
                self.path,
                f"seq {self.seq}" if self.seq is not None else None,
                f"line {self.line}" if self.line is not None else None,
            )
            if part
        ]
        prefix = f"{': '.join(where)}: " if where else ""
        return f"{prefix}{self.message} [{self.code}]"


Problems = tuple[Problem, ...]
