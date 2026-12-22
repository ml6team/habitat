"""Step definitions for features/harness_gateway.feature (design note 160, stage A: B160.6,
B160.11 and B160.13). Offline: the learn service and the `memory` server are the fakes of
the harness's stack tests, and the MCP client is a stand-in that keeps what it was asked."""

import dataclasses
import json
from pathlib import Path
from typing import Any, ClassVar

import mcp_types as types
import pytest
from habitat_core.gateway import HARNESS_AGENTS, HARNESS_TARGETS, harness_key_name
from habitat_core.harness_asks import LabAsk, ServerAddress, TrackAsk
from habitat_core.harness_loop import GOALS, DiagnosisInHand, LoopState, legal_moves
from habitat_core.harness_records import LoopResult
from habitat_core.lab import LabAgentSpec
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control.cli import app
from habitat_control.shell import lab_stack_harness as port
from habitat_control.shell.lab_harness import ChooseAsk, DiagnoseAsk, RememberAsk, TrackQuery
from habitat_control.shell.runner import EpisodeError

from .test_harness_stack_feature import (
    NAME,
    Ctx,
    _whole,  # pyright: ignore[reportPrivateUsage]
    ctx,  # noqa: F401  (the fixture)  # pyright: ignore[reportUnusedImport]
)

scenarios("harness_gateway.feature")

REPO = Path(__file__).resolve().parents[3]
GATEWAY = "http://agentgateway:3001/mcp"
DEPARTMENTS = "http://agentgateway:3000/mcp"
NAMED = (
    "interactions=http://dataset-interactions:8080,traces=http://dataset-traces:8080,"
    "metrics=http://dataset-metrics:8080,memory=http://dataset-memory:8080,"
    "workshop=http://learn-harness:8080,lab=http://learn-harness:8080"
)
KEYS = {harness_key_name(agent): f"hab-test-{agent}-key" for agent in HARNESS_AGENTS}
STACK = {
    "HABITAT_HARNESS_SERVERS": NAMED,
    "HABITAT_GATEWAY_HARNESS_URL": GATEWAY,
    "HABITAT_GATEWAY_MCP_URL": DEPARTMENTS,
}
# A loop's state as control computes it: surveyed, one diagnosis that can be planned for.
LAB_STATE = LoopState(
    surveyed=True,
    first_move=False,
    agents=("dev", "kai"),
    diagnoses=(DiagnosisInHand(record="sha256:" + "d" * 64, agent="dev", candidate=True),),
)
ASKS = {
    "diagnose": port.DIAGNOSE, "review": port.REVIEW, "plan": port.PLAN,
    "implement": port.IMPLEMENT, "track": port.TRACK, "lab": port.LAB,
}  # fmt: skip


@dataclasses.dataclass
class State:
    environ: dict[str, str] = dataclasses.field(default_factory=dict[str, str])
    keys: dict[str, str] = dataclasses.field(default_factory=dict[str, str])
    servers: tuple[ServerAddress, ...] = ()
    refusal: str = ""
    called: list[tuple[str, str, dict[str, object]]] = dataclasses.field(
        default_factory=list[tuple[str, str, dict[str, object]]]
    )
    asked: list[dict[str, Any]] = dataclasses.field(default_factory=list[dict[str, Any]])
    out: Path | None = None


@pytest.fixture
def state() -> State:
    return State()


def own_addresses(servers: tuple[ServerAddress, ...]) -> list[str]:
    return [s.url for s in servers if "dataset-" in s.url]


# --- B160.11 -------------------------------------------------------------------------------------


@given("a stack that names the harness's servers but no gateway address")
def no_gateway(state: State) -> None:
    state.environ, state.keys = {"HABITAT_HARNESS_SERVERS": NAMED}, dict(KEYS)


@given(
    parsers.parse(
        'a stack that names the harness\'s servers and a keys file without "{name}"',
    )
)
def no_key(state: State, name: str) -> None:
    state.environ = dict(STACK)
    state.keys = {k: v for k, v in KEYS.items() if k != name}


@given("a stack that names the harness's servers, the gateway's address and the keys file")
def whole_stack(state: State) -> None:
    state.environ, state.keys = dict(STACK), dict(KEYS)


@given("a stack that names the harness's servers and the departments' listener's address alone")
def departments_alone(state: State) -> None:
    state.environ = {"HABITAT_HARNESS_SERVERS": NAMED, "HABITAT_GATEWAY_MCP_URL": DEPARTMENTS}
    state.keys = dict(KEYS)


@then("no server of any ask and no call of control's names the departments' listener")
def never_the_departments(state: State) -> None:
    for agent in ASKS.values():
        found = port.agent_servers(state.environ, agent, state.keys)
        assert found
        assert {s.url for s in found} == {GATEWAY}
    assert port.control_memory(state.environ, state.keys).url == GATEWAY


@given("a stack that names no harness server")
def no_harness(state: State) -> None:
    state.environ = {"HABITAT_GATEWAY_HARNESS_URL": GATEWAY, "HABITAT_GATEWAY_MCP_URL": DEPARTMENTS}
    state.keys = dict(KEYS)


@then(parsers.parse('an agent\'s servers are refused: "{said}"'))
def refused_all(state: State, said: str) -> None:
    for agent in ASKS.values():
        with pytest.raises(EpisodeError, match=said):
            port.agent_servers(state.environ, agent, state.keys)
    with pytest.raises(EpisodeError, match=said):
        port.control_memory(state.environ, state.keys)


@then(parsers.parse('the tracker\'s servers are refused: "{said}"'))
def refused_tracker(state: State, said: str) -> None:
    with pytest.raises(EpisodeError) as refused:
        port.agent_servers(state.environ, port.TRACK, state.keys)
    state.refusal = str(refused.value)
    assert said in state.refusal
    # The others hold their keys and are built.
    assert port.agent_servers(state.environ, port.DIAGNOSE, state.keys)


@then("the refusal names no key's value")
def no_value(state: State) -> None:
    assert not any(value in state.refusal for value in KEYS.values())


@when(parsers.parse('the servers of the "{ask}" ask are built'))
def build_servers(state: State, ask: str) -> None:
    state.servers = port.agent_servers(state.environ, ASKS[ask], state.keys)


@then(
    parsers.parse(
        "each of interactions, traces, metrics and memory is at the gateway's address with the "
        'key "{name}"'
    )
)
def at_the_gateway(state: State, name: str) -> None:
    assert [s.name for s in state.servers][:4] == ["interactions", "traces", "metrics", "memory"]
    assert {s.url for s in state.servers} == {GATEWAY}
    assert {s.key for s in state.servers} == {KEYS[name]}
    assert [s.prefix for s in state.servers[:3]] == ["", "", ""]
    assert not any(KEYS[name] in repr(s) for s in state.servers)


@then("no server names a dataset server's own address")
def no_own_address(state: State) -> None:
    assert own_addresses(state.servers) == []
    dumped = json.dumps([s.model_dump(mode="json") for s in state.servers])
    assert "dataset-" not in dumped


@then(parsers.parse('memory\'s target is "{target}" and its tools are "{tools}"'))
def memory_target(state: State, target: str, tools: str) -> None:
    memory = state.servers[3]
    assert (memory.prefix or memory.name) == target
    assert memory.tools == (() if tools == "every" else (tools,))
    dumped = memory.model_dump(mode="json")
    assert ("prefix" in dumped) is (target != "memory")


@then(parsers.parse('its workshop is "{workshop}"'))
def its_workshop(state: State, workshop: str) -> None:
    """B160.40: a `workshop` server for the performance agent's two asks and no other."""
    found = [s for s in state.servers if s.name == "workshop"]
    if workshop == "none":
        assert found == []
        assert len([s for s in state.servers if s.name != "lab"]) == 4
        return
    (server,) = found
    assert state.servers[-1] is server
    assert len(state.servers) == 5
    assert (server.url, server.key, server.prefix) == (
        GATEWAY,
        KEYS["tools.harness.performance"],
        "",
    )
    assert server.tools == (() if workshop == "every" else (workshop,))
    assert "learn" not in json.dumps(server.model_dump(mode="json"))


@then(parsers.parse('its lab server is "{lab}"'))
def its_lab(state: State, lab: str) -> None:
    """B160.70: a `lab` server for the lab agent's ask and no other, with every tool."""
    found = [s for s in state.servers if s.name == "lab"]
    if lab == "none":
        assert found == []
        return
    (server,) = found
    assert state.servers[-1] is server
    assert len(state.servers) == 5
    assert (server.url, server.key, server.prefix, server.tools) == (
        GATEWAY,
        KEYS["tools.harness.lab"],
        "",
        (),
    )
    assert "learn" not in json.dumps(server.model_dump(mode="json"))


@then(parsers.parse('memory is at "{url}" with no key and no target'))
def own_memory(state: State, url: str) -> None:
    memory = state.servers[-1]
    assert memory.name == "memory"
    assert (memory.url, memory.key, memory.prefix) == (url, None, "")
    assert all(s.key is None and "dataset-" in s.url for s in state.servers)


@then(
    parsers.parse(
        "the diagnose command's servers are interactions, traces and metrics at the gateway's "
        'address with the key "{name}"'
    )
)
def diagnose_command_servers(state: State, name: str) -> None:
    found = port.reading_servers(state.environ, port.DIAGNOSE, state.keys)
    assert [(s.name, s.url, s.key, s.prefix) for s in found] == [
        (server, GATEWAY, KEYS[name], "") for server in ("interactions", "traces", "metrics")
    ]


@given("the stack executor of a harness experiment behind the gateway")
def behind(ctx: Ctx, state: State) -> None:  # noqa: F811
    settings = ctx.executor.settings
    settings = dataclasses.replace(
        settings, environ={**settings.environ, **STACK}, keys={**settings.keys, **KEYS}
    )

    def memory(url: str, tool: str, arguments: Any) -> dict[str, object]:
        state.called.append((url, tool, dict(arguments)))
        return {"version": 1}

    ports = ctx.executor.harness_ports
    assert ports is not None
    ctx.executor = dataclasses.replace(
        ctx.executor, settings=settings, harness_ports=dataclasses.replace(ports, memory=memory)
    )


@given(
    parsers.parse(
        "the stack executor of a harness experiment behind the gateway, its keys file without "
        '"{first}" and "{second}"'
    )
)
def behind_without(ctx: Ctx, state: State, first: str, second: str) -> None:  # noqa: F811
    behind(ctx, state)
    settings = ctx.executor.settings
    kept = {k: v for k, v in settings.keys.items() if k not in (first, second)}
    ctx.executor = dataclasses.replace(
        ctx.executor, settings=dataclasses.replace(settings, keys=kept)
    )


@then("the learn service was asked nothing")
def asked_nothing(ctx: Ctx) -> None:  # noqa: F811
    assert ctx.asked == []


@then("each answer's error says the keys file holds no key of that agent")
def answers_say(state: State) -> None:
    diagnosed, tracked = state.asked
    assert "the keys file holds no 'tools.harness.diagnostic'" in diagnosed["error"]
    assert "the keys file holds no 'tools.harness.tracker'" in tracked["error"]
    assert not any(value in str(state.asked) for value in KEYS.values())


@when("the diagnostic agent is asked through the port")
def ask_diagnose(ctx: Ctx, state: State) -> None:  # noqa: F811
    found = port.diagnose_loop(
        ctx.executor,
        DiagnoseAsk(loop=2, experiment=NAME, scope="the organisation", question="Where and why?"),
    )
    state.asked.append({"error": found.use.error})


@when("the tracker agent is asked through the port")
def ask_track(ctx: Ctx, state: State) -> None:  # noqa: F811
    found = port.track_loop(
        ctx.executor,
        TrackQuery(
            loop=1, experiment=NAME, agent="dev", store="airline", record=None, diagnosis=None,
            result=LoopResult(diagnosis="sha256:d", verdict="refused", text="refused"),
        ),
    )  # fmt: skip
    state.asked.append({"error": found.error})


@when("the lab agent is asked through the port")
def ask_lab(ctx: Ctx, state: State) -> None:  # noqa: F811
    spec = ctx.executor.spec
    assert spec.harness is not None
    harness = spec.harness.model_copy(
        update={"lab": LabAgentSpec(max_loops=1, max_experiment_runs=1)}
    )
    ctx.executor = dataclasses.replace(
        ctx.executor, spec=spec.model_copy(update={"harness": harness})
    )
    ctx.answers["/lab"] = {"move": "stop", "reason": "Nothing is left.", "usage": []}
    found = port.choose(
        ctx.executor,
        ChooseAsk(
            loop=2, experiment=NAME, experiment_run=1, move=3, chosen=1, goals=GOALS,
            strategy="Start from the fixed order.", strategy_version=1,
            position=("experiment run 1 of 3",), moves=(), records=(),
            legal=legal_moves(LAB_STATE), state=LAB_STATE,
        ),
    )  # fmt: skip
    state.asked.append({"error": found.error})


@then(
    parsers.parse(
        'the "/lab" body\'s servers are the gateway\'s with the key "{name}", and "lab" is one '
        "of them"
    )
)
def lab_servers(ctx: Ctx, name: str) -> None:  # noqa: F811
    found = servers_of(ctx, "/lab")
    assert [s["name"] for s in found] == ["interactions", "traces", "metrics", "memory", "lab"]
    assert all((s["url"], s["key"]) == (GATEWAY, KEYS[name]) for s in found)
    assert found[3]["prefix"] == "memory-lab"
    assert "prefix" not in found[4]
    assert "tools" not in found[4]


@then('the "/lab" body holds the loop\'s state as control computed it')
def lab_state(ctx: Ctx) -> None:  # noqa: F811
    assert LoopState.model_validate(ctx.last("/lab")["state"]) == LAB_STATE


@then(
    'the "/lab" body\'s asks hold for "diagnose" the servers and the caps the "/diagnose" '
    "body holds, with no key"
)
def lab_frame(ctx: Ctx) -> None:  # noqa: F811
    asks = ctx.last("/lab")["asks"]
    assert list(asks) == ["diagnose"]
    frame, posted = asks["diagnose"], ctx.last("/diagnose")
    assert set(frame) == {"servers", "caps"}
    assert frame["caps"] == posted["caps"]
    assert frame["servers"] == [
        {name: value for name, value in server.items() if name != "key"}
        for server in posted["servers"]
    ]
    assert not any(value in json.dumps(asks) for value in KEYS.values())
    # What the frame leaves out of the posted body is the move's own and the models.
    assert set(posted) - set(frame) == {"scope", "question", "model", "second_model"}


@then('the learn service reads the "/lab" body as a lab ask')
def lab_read(ctx: Ctx) -> None:  # noqa: F811
    asked = LabAsk.model_validate(_whole(ctx.last("/lab")))
    assert asked.state == LAB_STATE
    assert [s.name for s in asked.servers][-1] == "lab"


def servers_of(ctx: Ctx, path: str) -> list[dict[str, Any]]:  # noqa: F811
    return ctx.last(path)["servers"]


@then(
    parsers.parse(
        'the "/diagnose" body\'s servers are the gateway\'s with the key "{name}"',
    )
)
def diagnose_servers(ctx: Ctx, name: str) -> None:  # noqa: F811
    found = servers_of(ctx, "/diagnose")
    assert [s["name"] for s in found] == ["interactions", "traces", "metrics", "memory"]
    assert all((s["url"], s["key"]) == (GATEWAY, KEYS[name]) for s in found)
    assert not any("prefix" in s for s in found)


@then(
    parsers.parse(
        'the "/track" body\'s servers are the gateway\'s with the key "{name}", memory as '
        '"{target}"'
    )
)
def track_servers(ctx: Ctx, name: str, target: str) -> None:  # noqa: F811
    asked = TrackAsk.model_validate(_whole(ctx.last("/track")))
    assert all((s.url, s.key) == (GATEWAY, KEYS[name]) for s in asked.servers)
    assert asked.servers[-1].prefix == target
    assert "dataset-" not in json.dumps(ctx.last("/track")["servers"])


# --- B160.13 -------------------------------------------------------------------------------------


@when("the loop's index is asked for through the port")
def ask_index(ctx: Ctx) -> None:  # noqa: F811
    ctx.found = port.index_loop(ctx.executor, 2)


@when("control writes an entry of its own")
def write_entry(ctx: Ctx) -> None:  # noqa: F811
    found = ctx.executor.remember(
        RememberAsk(loop=1, entry="strategy", content="Its text.", about={"version": 3})
    )
    assert found.error == "", found.error


@then("the index was called at the gateway's address")
def index_at_gateway(ctx: Ctx) -> None:  # noqa: F811
    assert ctx.indexed == [(GATEWAY, 1, 2)]
    assert ctx.found.error == ""


@then("remember was called at the gateway's address")
def remember_at_gateway(state: State) -> None:
    assert [(url, tool) for url, tool, _ in state.called] == [(GATEWAY, "remember")]


@then(
    parsers.parse(
        'control\'s address of the memory server holds the key "{name}" and the target "{target}"'
    )
)
def control_address(ctx: Ctx, name: str, target: str) -> None:  # noqa: F811
    settings = ctx.executor.settings
    found = port.control_memory({**settings.environ}, settings.keys)
    assert (found.url, found.key, found.prefix) == (GATEWAY, KEYS[name], target)
    assert KEYS[name] not in repr(found)
    own = port.control_memory({}, settings.keys)
    assert (own.url, own.key, own.prefix) == ("http://dataset-memory:8080/mcp/tracker", None, "")


class FakeClient:
    """An MCP client that keeps the tool it was asked for and answers `{}`."""

    asked: ClassVar[list[tuple[object, str, dict[str, object]]]] = []

    def __init__(self, transport: object) -> None:
        self.transport = transport

    async def __aenter__(self) -> "FakeClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def call_tool(self, name: str, arguments: dict[str, object]) -> types.CallToolResult:
        FakeClient.asked.append((self.transport, name, arguments))
        return types.CallToolResult(content=[types.TextContent(text='{"rows": 3}')])


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    """The MCP client and its HTTP client replaced: the headers each call's client was built
    with, and (in `FakeClient.asked`) the tool it named."""
    import mcp
    from mcp.client import streamable_http
    from mcp.shared import _httpx_utils as http

    headers: list[dict[str, str]] = []
    real = http.create_mcp_http_client

    def built(**kwargs: Any) -> Any:
        headers.append(dict(kwargs.get("headers") or {}))
        return real(**kwargs)

    FakeClient.asked = []
    monkeypatch.setattr(mcp, "Client", FakeClient)
    monkeypatch.setattr(http, "create_mcp_http_client", built)
    monkeypatch.setattr(streamable_http, "streamable_http_client", lambda url, **_: url)
    return headers


@when(
    parsers.parse(
        'control calls the tool "{tool}" at the gateway with its key and the target "{target}"'
    )
)
def call_behind(state: State, client: list[dict[str, str]], tool: str, target: str) -> None:
    found = port.mcp_tool(GATEWAY, tool, {"loop": 2}, key=KEYS["tools.harness.control"],
                          prefix=target)  # fmt: skip
    assert found == {"rows": 3}
    state.asked = [{"headers": client[-1], "call": FakeClient.asked[-1]}]


@then(parsers.parse('the gateway was asked for the tool "{named}" with the key as the bearer'))
def asked_behind(state: State, named: str) -> None:
    (found,) = state.asked
    assert found["call"] == (GATEWAY, named, {"loop": 2})
    assert found["headers"] == {"authorization": f"Bearer {KEYS['tools.harness.control']}"}


@when(parsers.parse('control calls the tool "{tool}" at a server\'s own address'))
def call_own(state: State, client: list[dict[str, str]], tool: str) -> None:
    port.mcp_tool("http://dataset-memory:8080/mcp/tracker", tool, {"loop": 2})
    state.asked = [{"headers": client[-1], "call": FakeClient.asked[-1]}]


@then(parsers.parse('the server was asked for the tool "{named}" with no bearer'))
def asked_own(state: State, named: str) -> None:
    (found,) = state.asked
    assert found["call"] == ("http://dataset-memory:8080/mcp/tracker", named, {"loop": 2})
    assert found["headers"] == {}


# --- B160.6 --------------------------------------------------------------------------------------


def render(state: State, tmp_path: Path, environ: dict[str, str], *, fails: bool = False) -> None:
    state.out = tmp_path / "gateway" / "config.yaml"
    result = CliRunner().invoke(
        app,
        ["gateway", "render", "--workspace", str(REPO / "examples" / "commerce-demo"),
         "--out", str(state.out)],
        env={"OLLAMA_BASE_URL": "http://host.docker.internal:11434/v1",
             "HABITAT_GATEWAY_TOKEN_PATH": "/run/secrets/gateway-token",
             "HABITAT_HARNESS_TOKEN_PATH": "/run/secrets/harness-token", **environ},
    )  # fmt: skip
    state.refusal = result.output
    if fails:
        assert result.exit_code != 0, result.output
        assert not state.out.exists()
        return
    assert result.exit_code == 0, result.output
    keys = json.loads(state.out.with_name("keys.json").read_text())
    assert not any(value in result.output for value in keys.values())


@when('"habitat gateway render" runs with no harness server named')
def render_without(state: State, tmp_path: Path) -> None:
    render(state, tmp_path, {"HABITAT_HARNESS_SERVERS": ""})


@when('"habitat gateway render" runs with the harness servers named')
def render_with(state: State, tmp_path: Path) -> None:
    render(state, tmp_path, {"HABITAT_HARNESS_SERVERS": NAMED})


@when(
    '"habitat gateway render" runs with the harness servers named and no credential file for them'
)
def render_without_credential(state: State, tmp_path: Path) -> None:
    render(
        state, tmp_path,
        {"HABITAT_HARNESS_SERVERS": NAMED, "HABITAT_HARNESS_TOKEN_PATH": ""}, fails=True,
    )  # fmt: skip


@then(parsers.parse('it fails and says "{said}"'))
def it_fails(state: State, said: str) -> None:
    assert said in " ".join(state.refusal.split())


@then("the written configuration holds nothing of the harness")
def nothing(state: State) -> None:
    assert state.out is not None
    assert "harness" not in state.out.read_text()


@then("the keys file still holds the five harness keys")
def keys_file(state: State) -> None:
    assert state.out is not None
    keys = json.loads(state.out.with_name("keys.json").read_text())
    assert set(KEYS) <= set(keys)


@then(
    "the written configuration holds the eight harness targets and the five harness keys' "
    "entries on the harness's listener"
)
def seven_and_five(state: State) -> None:
    assert state.out is not None
    config = json.loads(state.out.read_text())
    assert config["gateways"]["harness"] == {"port": 3001}
    (route,) = config["routes"]
    (backend,) = route["backends"]
    targets = backend["mcp"]["targets"]
    assert [t["name"] for t in targets] == [t.name for t in HARNESS_TARGETS]
    assert len(targets) == 8
    hosts = {t["name"]: t["mcp"]["host"] for t in targets}
    assert hosts["memory-tracker"] == "http://dataset-memory:8080/mcp/tracker"
    assert hosts["workshop"] == "http://learn-harness:8080/mcp/workshop"
    assert all("harness-token" in json.dumps(t["policies"]) for t in targets)
    roles = [k["metadata"]["role"] for k in route["policies"]["apiKey"]["keys"]]
    assert {r for r in roles if r.startswith("harness.")} == {
        f"harness.{agent}" for agent in HARNESS_AGENTS
    }
    # The departments' listener holds nothing of the harness.
    assert "harness" not in json.dumps(config["mcp"])


@then("no key's value is in the written configuration")
def no_key_values(state: State) -> None:
    assert state.out is not None
    keys = json.loads(state.out.with_name("keys.json").read_text())
    text = state.out.read_text()
    assert not any(value in text for value in keys.values())
