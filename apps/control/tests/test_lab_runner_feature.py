"""Step definitions for features/lab_runner.feature (design note 142). Offline: the harness
bridge's command is faked, so no harness runs."""

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.events import LabPlanned
from habitat_core.lab_world import SyntheticWorld
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core.harnesses import RUNNER_ENV, Call, harness_call, isolated_env
from habitat_control.shell.lab import (
    LabRunner,
    LoadedLab,
    SyntheticExecutor,
    load_layers,
    spec_file,
)
from habitat_control.shell.lab_runner_bridge import HarnessMissingError, create_bridge, run_call
from habitat_control.shell.runner import ensure_run, resolve

from .fake_services import copy_reference, settings_for

scenarios("lab_runner.feature")

CLAUDE_ANSWER = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": "the plan",
    "total_cost_usd": 0.0123,
    "usage": {
        "input_tokens": 12,
        "cache_creation_input_tokens": 300,
        "cache_read_input_tokens": 900,
        "output_tokens": 45,
    },
}


class Ran:
    """A fake harness command: what it was called with, and what it answers."""

    def __init__(self, code: int, stdout: str, stderr: str = "") -> None:
        self.code, self.stdout, self.stderr = code, stdout, stderr
        self.calls: list[tuple[Call, Path, list[str]]] = []

    def __call__(self, call: Call, cwd: Path, timeout: float) -> tuple[int, str, str]:
        del timeout
        self.calls.append((call, cwd, sorted(p.name for p in cwd.iterdir())))
        return self.code, self.stdout, self.stderr


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.ran: Ran | None = None
        self.client: TestClient | None = None
        self.answer: Any = None
        self.error: BaseException | None = None
        self.settings: Any = None
        self.log: Any = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


# --- The bridge ----------------------------------------------------------------------------------


@when(parsers.parse('the harness bridge starts for "{harness}" on a machine without it'))
def start_without(ctx: Ctx, harness: str) -> None:
    try:
        create_bridge(harness, which=lambda _: None)  # type: ignore[arg-type]
    except HarnessMissingError as error:
        ctx.error = error


@then(parsers.parse('it refuses naming "{harness}"'))
def refuses(ctx: Ctx, harness: str) -> None:
    assert isinstance(ctx.error, HarnessMissingError)
    assert harness in str(ctx.error)


def _bridge(ctx: Ctx, harness: str, ran: Ran, effort: str | None = None) -> None:
    ctx.ran = ran
    app = create_bridge(
        harness,  # type: ignore[arg-type]
        which=lambda name: f"/usr/local/bin/{name}",
        runner=ran,
        effort=effort,
    )
    ctx.client = TestClient(app)


@given(parsers.parse('the harness bridge for "{harness}" whose harness exits with an error'))
def failing(ctx: Ctx, harness: str) -> None:
    _bridge(ctx, harness, Ran(1, "", "Error: not logged in"))


@given(
    parsers.parse(
        'the harness bridge for "{harness}" whose harness answers "{text}" with its usage'
    )
)
def answering(ctx: Ctx, harness: str, text: str) -> None:
    _bridge(ctx, harness, Ran(0, json.dumps({**CLAUDE_ANSWER, "result": text})))


@given(
    parsers.parse(
        'the harness bridge started at effort "{effort}" for "{harness}", its harness '
        'answering "{text}"'
    )
)
def answering_at(ctx: Ctx, harness: str, effort: str, text: str) -> None:
    _bridge(ctx, harness, Ran(0, json.dumps({**CLAUDE_ANSWER, "result": text})), effort)


@then(parsers.parse('the harness ran at effort "{effort}"'))
def ran_at(ctx: Ctx, effort: str) -> None:
    assert ctx.ran is not None
    argv = list(ctx.ran.calls[0][0].argv)
    assert argv[argv.index("--effort") + 1] == effort


@then("a claude_code harness call without an effort names none")
def no_effort(ctx: Ctx) -> None:
    del ctx
    assert "--effort" not in harness_call("claude_code", "opus", "You plan.", "Plan.").argv


def _ask(ctx: Ctx, messages: list[dict[str, str]]) -> None:
    assert ctx.client is not None
    ctx.answer = ctx.client.post(
        "/v1/chat/completions", json={"model": "sonnet", "messages": messages, "max_tokens": 900}
    )


@when("a chat completion is asked of it")
def ask_one(ctx: Ctx) -> None:
    _ask(ctx, [{"role": "user", "content": "Plan the loop."}])


@when("a chat completion with a system message and two turns is asked of it")
def ask_turns(ctx: Ctx) -> None:
    _ask(
        ctx,
        [
            {"role": "system", "content": "You plan a learning loop."},
            {"role": "user", "content": "Here is the dossier."},
            {"role": "assistant", "content": "Which layer?"},
            {"role": "user", "content": "The context layer."},
        ],
    )


@then("it answers 502 with the harness's error and no text")
def bad_gateway(ctx: Ctx) -> None:
    assert ctx.answer.status_code == 502, ctx.answer.text
    body = ctx.answer.json()
    assert "not logged in" in body["error"]["message"]
    assert "choices" not in body


@given(parsers.parse('the harness bridge for "{harness}" whose provider refuses the call'))
def provider_refuses(ctx: Ctx, harness: str) -> None:
    # Claude Code's result for a refusal: an error whose stop reason is "refusal".
    refused = {
        **CLAUDE_ANSWER, "is_error": True, "stop_reason": "refusal",
        "result": "the request was declined",
    }  # fmt: skip
    _bridge(ctx, harness, Ran(1, json.dumps(refused)))


@then(parsers.parse('it answers 400 saying "{words}", and no text'))
def refused_answer(ctx: Ctx, words: str) -> None:
    assert ctx.answer.status_code == 400, ctx.answer.text
    body = ctx.answer.json()
    assert body["error"]["type"] == "provider_refused"
    assert body["error"]["message"].startswith(words)
    assert "choices" not in body


HOST = {
    "HOME": "/home/someone", "USER": "someone", "PATH": "/usr/bin:/bin",
    "ANTHROPIC_API_KEY": "sk-not-a-key",
    "ANTHROPIC_AUTH_TOKEN": "not-a-token", "ANTHROPIC_BASE_URL": "http://example.invalid",
    "CLAUDE_CONFIG_DIR": "/home/someone/.other", "CLAUDE_CODE_USE_BEDROCK": "1",
    "CLAUDE_CODE_OAUTH_TOKEN": "not-a-token", "OPENAI_API_KEY": "sk-not-a-key",
}  # fmt: skip


@given(
    "a host environment with a provider key, a base URL, a config directory, the user's name and "
    "the user's path"
)
def host_environment(ctx: Ctx) -> None:
    ctx.settings = dict(HOST)


@when("the bridge's runner runs a command that prints its environment")
def runs_env(ctx: Ctx) -> None:
    cwd = ctx.tmp / "empty"
    cwd.mkdir()
    code, stdout, _ = run_call(
        Call(argv=("/bin/sh", "-c", "pwd -P; echo ---; /usr/bin/env"), stdin=""), cwd, 30.0,
        environ=ctx.settings,
    )  # fmt: skip
    assert code == 0
    where, _, printed = stdout.partition("---\n")
    ctx.answer = dict(line.split("=", 1) for line in printed.splitlines() if "=" in line)
    ctx.log = (cwd, where.strip())


@then(
    "the command saw the home, the user's name, the path and the settings that keep the user's "
    "instructions and memory out, and nothing else"
)
def own_environment(ctx: Ctx) -> None:
    seen: dict[str, str] = ctx.answer
    # The operating system may add its own; none of the host's is passed on.
    assert {k: seen[k] for k in RUNNER_ENV if k in seen} == {
        "HOME": HOST["HOME"], "USER": HOST["USER"], "PATH": HOST["PATH"],
        "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    }  # fmt: skip
    assert not set(seen) & (set(HOST) - {"HOME", "USER", "PATH"}), seen
    assert set(isolated_env(HOST)) == set(RUNNER_ENV)


@then("it ran in the empty directory it was given")
def ran_in_empty(ctx: Ctx) -> None:
    cwd, where = ctx.log
    assert where == str(cwd.resolve())
    assert not list(cwd.iterdir())


@then("the harness ran once, in an empty directory, with every tool off and no session kept")
def ran_once(ctx: Ctx) -> None:
    assert ctx.ran is not None
    assert len(ctx.ran.calls) == 1
    call, cwd, files = ctx.ran.calls[0]
    assert files == []
    assert not cwd.exists(), "the directory is removed after the call"
    argv = list(call.argv)
    assert argv[0] == "claude"
    assert "-p" in argv
    assert argv[argv.index("--tools") + 1] == ""
    assert "--restricted" in argv
    assert "--strict-mcp-config" in argv
    assert "--no-session-persistence" in argv
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert argv[argv.index("--output-format") + 1] == "json"


@then("it read the messages as one prompt, the system message as its system prompt")
def one_prompt(ctx: Ctx) -> None:
    assert ctx.ran is not None
    call = ctx.ran.calls[0][0]
    argv = list(call.argv)
    assert argv[argv.index("--system-prompt") + 1] == "You plan a learning loop."
    assert "Here is the dossier." in call.stdin
    assert "Which layer?" in call.stdin
    assert call.stdin.rstrip().endswith("The context layer.")
    assert "You plan a learning loop." not in call.stdin


@then(parsers.parse('the bridge answers "{text}" with the usage the harness reported'))
def answered(ctx: Ctx, text: str) -> None:
    assert ctx.answer.status_code == 200, ctx.answer.text
    body = ctx.answer.json()
    assert body["object"] == "chat.completion"
    assert body["choices"][0]["message"] == {"role": "assistant", "content": text}
    assert body["usage"]["prompt_tokens"] == 12 + 300 + 900
    assert body["usage"]["completion_tokens"] == 45
    assert body["usage"]["prompt_tokens_details"]["cached_tokens"] == 900


@then("the codex harness runs read-only with no repository check, its model from the route")
def codex(ctx: Ctx) -> None:
    call = harness_call("codex", "gpt-5", "You plan.", "Plan the loop.")
    argv = list(call.argv)
    assert argv[:2] == ["codex", "exec"]
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert "--skip-git-repo-check" in argv
    assert "--json" in argv
    assert argv[argv.index("--model") + 1] == "gpt-5"
    assert "Plan the loop." in call.stdin


@then("the cursor harness prints its answer as JSON, its model from the route")
def cursor(ctx: Ctx) -> None:
    call = harness_call("cursor", "sonnet-4", "You plan.", "Plan the loop.")
    argv = list(call.argv)
    assert argv[0] == "cursor-agent"
    assert "-p" in argv
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--model") + 1] == "sonnet-4"


# --- The learners' endpoints ---------------------------------------------------------------------

LEARNERS = ("reflect.gepa", "reflect.code", "design.envsearch")
TESTED = ("agent.gus.resolve", "customer.retail", "judge.tone", "person.desk_reviewer")


def _settings(ctx: Ctx, lab_runner: str | None) -> Any:
    root = copy_reference(ctx.tmp)
    found = settings_for(root, ctx.tmp / "runs")
    keys = {role: f"hab-key-{role}" for role in found.workspace.models.roles}
    return dataclasses.replace(
        found, profile="workstation_fast", transport="gateway",
        gateway_url="http://gateway:3000", keys=keys, lab_runner=lab_runner,
    )  # fmt: skip


@given(parsers.parse('settings whose run names the lab runner "{name}"'))
def with_runner(ctx: Ctx, name: str) -> None:
    ctx.settings = _settings(ctx, name)


@given("settings whose run names no lab runner")
def without_runner(ctx: Ctx) -> None:
    ctx.settings = _settings(ctx, None)


@then(parsers.parse('the reflection, coding and designer endpoints are those roles on "{name}"'))
def on_runner(ctx: Ctx, name: str) -> None:
    for role in LEARNERS:
        found = resolve(ctx.settings, role)
        assert found.role == f"{role}@{name}", found
        assert found.model == f"openai/{role}@{name}"
        assert found.api_key == f"hab-key-{role}"


@then("the agents', the customer's, the judges' and the person's endpoints are their own routes")
def own_routes(ctx: Ctx) -> None:
    for role in TESTED:
        assert resolve(ctx.settings, role).role == role


@then("the reflection, coding and designer endpoints are the roles' own routes")
def own_learners(ctx: Ctx) -> None:
    for role in LEARNERS:
        assert resolve(ctx.settings, role).role == role


# --- The record ----------------------------------------------------------------------------------


@given(parsers.parse('a phased spec that names the lab runner "{name}"'), target_fixture="loaded")
def phased_with_runner(ctx: Ctx, name: str) -> LoadedLab:
    root = copy_reference(ctx.tmp)
    path = spec_file(root, "constitution", "layers-retail")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.update({"seeds": [0], "loops": ["prompt"], "measure": False, "lab_runner": name})
    data["policy"]["schedule"] = "phases"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    settings = settings_for(root, ctx.tmp / "runs")
    found = load_layers(path, "layers-retail", models=settings.workspace.models, profile="fast")
    assert isinstance(found, LoadedLab), found
    ctx.settings = settings
    return found


@when("it runs on the synthetic world")
def run_it(ctx: Ctx, loaded: LoadedLab) -> None:
    store = ensure_run(ctx.settings, "sim-layers-retail-s0", 0)
    executor = SyntheticExecutor(spec=loaded.spec, seed=0, world=SyntheticWorld())
    LabRunner(store=store, loaded=loaded, seed=0, executor=executor, synthetic=True).run()
    ctx.log = store.read()


@then(parsers.parse('its plan records the lab runner "{name}" and its model'))
def records(ctx: Ctx, name: str) -> None:
    planned = next(e.payload for e in ctx.log if isinstance(e.payload, LabPlanned))
    assert isinstance(planned, LabPlanned)
    assert planned.lab_runner == name
    assert planned.lab_runner_model


# --- Design note 156, D6: a forced tool call's arguments asked for as JSON -----------------------

PROPOSE = {
    "type": "function",
    "function": {
        "name": "propose",
        "description": "Propose one environment variant.",
        "parameters": {
            "type": "object",
            "properties": {"rationale": {"type": "string"}, "rules_code": {"type": "string"}},
            "required": ["rationale", "rules_code"],
        },
    },
}
ASKED = "Design a variant."


def _ask_tools(ctx: Ctx, tool_choice: object) -> None:
    assert ctx.client is not None
    ctx.answer = ctx.client.post(
        "/v1/chat/completions",
        json={
            "model": "opus", "messages": [{"role": "user", "content": ASKED}],
            "tools": [PROPOSE], "tool_choice": tool_choice,
        },
    )  # fmt: skip


@when(
    parsers.parse('a chat completion offering the tool "{name}" without forcing it is asked of it')
)
def ask_offering(ctx: Ctx, name: str) -> None:
    del name
    _ask_tools(ctx, "auto")


@when(parsers.parse('a chat completion forcing the tool "{name}" is asked of it'))
def ask_forcing(ctx: Ctx, name: str) -> None:
    _ask_tools(ctx, {"type": "function", "function": {"name": name}})


@then("the harness read the prompt as it was asked")
def prompt_as_asked(ctx: Ctx) -> None:
    assert ctx.answer.status_code == 200, ctx.answer.text
    assert ctx.ran is not None
    assert ctx.ran.calls[0][0].stdin == ASKED


@then(
    parsers.parse(
        'the harness\'s prompt ends by asking for the arguments of "{name}" as one JSON object '
        "in a json block, with the tool's schema"
    )
)
def prompt_asks_json(ctx: Ctx, name: str) -> None:
    assert ctx.answer.status_code == 200, ctx.answer.text
    assert ctx.ran is not None
    prompt = ctx.ran.calls[0][0].stdin
    assert prompt.startswith(ASKED)
    tail = prompt[len(ASKED) :]
    assert f"`{name}`" in tail
    assert "one JSON object" in tail
    assert "```json" in tail
    assert json.dumps(PROPOSE["function"]["parameters"], indent=1) in tail
