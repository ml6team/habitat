"""HTTP surface of habitat-learn: health, and rounds run for control (design note 072).

`POST /rounds/{round}` starts a round's learner (or answers what the service knows of it),
`GET` reads its state, `DELETE` stops it. Rounds live under `HABITAT_LEARN_DATA`, the
service's own volume in compose.

`POST /diagnose` runs the diagnostic agent once (design note 159 §3, B159.35) and answers
with its result when it ends. The handler is synchronous, so the server runs it in a worker
thread and other requests are served meanwhile.

`POST /plan`, `/implement` and `/track` run the performance agent (twice a loop) and the
tracker agent (design note 159, "How step 3 is built": B159.64, B159.65, B159.70). Each takes
its ask (`habitat_core.harness_asks`) and answers its answer; an agent that fails answers 200
with an error text.

`/mcp/workshop` is the performance agent's workshop as an MCP server (design note 160 §4,
"How stage B is built"): the tools of the benches the `plan` and `implement` runs open,
answered to the gateway alone (`HABITAT_GATEWAY_TOKEN_FILE`). Told its address on the
network it shares with the gateway (`HABITAT_HARNESS_HOST`), the service answers nothing but
`/mcp/...` and `/healthz` there (B160.33, B160.34).

`/mcp/lab` is the lab agent's moves as an MCP server behind the same door (design note 160
§5, "How stage C is built"): a tool a move, which proposes it against the session its run
opened and makes nothing.

`POST /lab` asks the lab agent for the next move of a loop and `POST /review` the diagnostic
agent for its review of one record (design note 159, "How steps 4 and 5 are built": B159.90,
B159.92), in the same way.
"""

import os
import tempfile
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from fastapi import FastAPI, HTTPException
from habitat_core.harness_asks import (
    ImplementAnswer,
    ImplementAsk,
    LabAnswer,
    LabAsk,
    PlanAnswer,
    PlanAsk,
    ReviewAnswer,
    ReviewAsk,
    TrackAnswer,
    TrackAsk,
)
from habitat_core.harness_contract import CONTRACT_PATH, HEALTH_FIELD, contract_digest
from habitat_core.learning import RoundStart, RoundStatus
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp
from pydantic import BaseModel, ConfigDict
from starlette.routing import Route

from habitat_learn import __version__
from habitat_learn.core.diagnose import DiagnoseRequest, DiagnoseResult
from habitat_learn.shell.benches import BENCHES, Benches
from habitat_learn.shell.diagnose import run_diagnosis
from habitat_learn.shell.lab_agent import run_lab
from habitat_learn.shell.lab_server import LAB_PATH, lab_manager
from habitat_learn.shell.lab_sessions import SESSIONS, Sessions
from habitat_learn.shell.performance import run_implement, run_plan
from habitat_learn.shell.review import run_review
from habitat_learn.shell.rounds import RefusedError, Rounds
from habitat_learn.shell.tracker import run_track
from habitat_learn.shell.workshop_server import (
    HARNESS_HOST_ENV,
    NOT_LOCKED,
    TOKEN_FILE_ENV,
    WORKSHOP_PATH,
    Door,
    log,
    workshop_manager,
)

DATA_ENV = "HABITAT_LEARN_DATA"


class Health(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    version: str


def default_root() -> Path:
    found = os.environ.get(DATA_ENV)
    base = Path(found) if found else Path(tempfile.gettempdir()) / "habitat-learn"
    return base / "rounds"


def gateway_token(environ: Mapping[str, str]) -> str | None:
    """The harness's credential as `HABITAT_GATEWAY_TOKEN_FILE` names it; none when the
    variable is unset. A file that is named and missing or empty is an error: a service of
    the stack does not start unlocked by accident."""
    named = environ.get(TOKEN_FILE_ENV, "").strip()
    if not named:
        return None
    token = Path(named).read_text(encoding="utf-8").strip()
    if not token:
        raise ValueError(f"{TOKEN_FILE_ENV} names an empty file")
    return token


def create_app(
    rounds: Rounds | None = None,
    diagnose: Callable[[DiagnoseRequest], DiagnoseResult] = run_diagnosis,
    plan: Callable[[PlanAsk], PlanAnswer] | None = None,
    implement: Callable[[ImplementAsk], ImplementAnswer] | None = None,
    track: Callable[[TrackAsk], TrackAnswer] = run_track,
    lab: Callable[[LabAsk], LabAnswer] | None = None,
    review: Callable[[ReviewAsk], ReviewAnswer] = run_review,
    *,
    benches: Benches = BENCHES,
    sessions: Sessions = SESSIONS,
    token: str | None = None,
    harness_host: str | None = None,
) -> FastAPI:
    """`benches` are the workshop's, which the performance agent's runs open and the server
    at `/mcp/workshop` reads; `sessions` are the lab agent's, which its runs open and the
    server at `/mcp/lab` reads; `token` is the harness's credential, without which the server
    answers every caller, and `harness_host` the address the gateway reaches (`Door`)."""
    served = rounds or Rounds(root=default_root())
    plans = plan or partial(run_plan, benches=benches)
    implements = implement or partial(run_implement, benches=benches)
    labs = lab or partial(run_lab, sessions=sessions)
    workshop = workshop_manager(benches)
    moves = lab_manager(sessions)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        async with workshop.run(), moves.run():
            yield
        served.shutdown()

    app = FastAPI(title="Habitat learn", version=__version__, lifespan=lifespan)
    app.router.routes.append(Route(WORKSHOP_PATH, endpoint=StreamableHTTPASGIApp(workshop)))
    app.router.routes.append(Route(LAB_PATH, endpoint=StreamableHTTPASGIApp(moves)))
    app.add_middleware(Door, token=token, harness_host=harness_host)
    if not token:
        log.warning(NOT_LOCKED)

    @app.get("/healthz")
    def healthz() -> Health:  # pyright: ignore[reportUnusedFunction]
        return Health(name="habitat-learn", version=__version__)

    @app.get(CONTRACT_PATH)
    def harness_contract() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        """B159.116: the digest of the harness contract this image was built with, which
        control compares with its own before a loop of the harness starts."""
        return {HEALTH_FIELD: contract_digest()}

    @app.post("/rounds/{round_id}")
    def post_round(round_id: str, start: RoundStart) -> RoundStatus:  # pyright: ignore[reportUnusedFunction]
        """Start the round's learner, or answer what is known of the round (B072.11)."""
        try:
            return served.post(round_id, start)
        except RefusedError as refused:
            raise HTTPException(status_code=422, detail=list(refused.problems)) from refused

    @app.get("/rounds/{round_id}")
    def get_round(round_id: str) -> RoundStatus:  # pyright: ignore[reportUnusedFunction]
        found = served.status(round_id)
        if found is None:
            raise HTTPException(status_code=404, detail=f"no round {round_id} here")
        return found

    @app.delete("/rounds/{round_id}")
    def delete_round(round_id: str) -> RoundStatus:  # pyright: ignore[reportUnusedFunction]
        found = served.stop(round_id)
        if found is None:
            raise HTTPException(status_code=404, detail=f"no round {round_id} here")
        return found

    @app.post("/diagnose")
    def post_diagnose(request: DiagnoseRequest) -> DiagnoseResult:  # pyright: ignore[reportUnusedFunction]
        """Run the diagnostic agent on the request (B159.35). An agent that fails answers 200
        with an error text and no diagnosis."""
        return diagnose(request)

    @app.post("/plan")
    def post_plan(ask: PlanAsk) -> PlanAnswer:  # pyright: ignore[reportUnusedFunction]
        """The performance agent's plan for one diagnosis (B159.64)."""
        return plans(ask)

    @app.post("/implement")
    def post_implement(ask: ImplementAsk) -> ImplementAnswer:  # pyright: ignore[reportUnusedFunction]
        """The performance agent's change set for a plan (B159.65)."""
        return implements(ask)

    @app.post("/track")
    def post_track(ask: TrackAsk) -> TrackAnswer:  # pyright: ignore[reportUnusedFunction]
        """The tracker agent's entries for a loop (B159.70)."""
        return track(ask)

    @app.post("/lab")
    def post_lab(ask: LabAsk) -> LabAnswer:  # pyright: ignore[reportUnusedFunction]
        """The lab agent's next move of a loop (B159.90). A run that proposed no move that
        was accepted answers 200 with an error text and no move."""
        return labs(ask)

    @app.post("/review")
    def post_review(ask: ReviewAsk) -> ReviewAnswer:  # pyright: ignore[reportUnusedFunction]
        """The diagnostic agent's review of one diagnosis or plan (B159.92)."""
        return review(ask)

    return app


def stack_app() -> FastAPI:
    """The service as its environment configures it."""
    return create_app(
        token=gateway_token(os.environ),
        harness_host=os.environ.get(HARNESS_HOST_ENV, "").strip() or None,
    )


app = stack_app()
