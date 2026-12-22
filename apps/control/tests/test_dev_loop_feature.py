"""Step definitions for features/dev_loop.feature (design note 124 §4). Offline: the reference
workspace on the fakes, its dev panel, and a clock the scenario sets."""

import dataclasses
import re
import shlex
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from habitat_core.events import EpisodeStarted
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.dev import DevRefusedError, DevRun, dev_exit_code, run_dev
from habitat_control.shell.runner import Settings, event_store

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("dev_loop.feature")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.settings: Settings = settings_for(self.root, self.data)
        self.ran: DevRun | None = None
        self.refusal = ""
        self.code: int | None = None
        self.said = ""
        self.calls: list[str] = []


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def stepping(minutes: float) -> Callable[[], float]:
    """A clock that reads 0 at the first call and `minutes` from then on."""
    readings: Iterator[float] = iter([0.0])

    def read() -> float:
        return next(readings, minutes * 60.0)

    return read


@given(parsers.parse('the reference workspace with fake services on the "{profile}" profile'))
def workspace(ctx: Ctx, profile: str) -> None:
    ctx.settings = dataclasses.replace(ctx.settings, profile=profile)


def run(ctx: Ctx, options: tuple[str, ...]) -> None:
    try:
        ctx.ran = run_dev(ctx.settings, REGISTRY, options=options, client=ctx.fakes.client)
    except DevRefusedError as error:
        ctx.refusal = str(error)


@when(parsers.parse('a dev check runs with the options "{first}" and "{second}"'))
def two_options(ctx: Ctx, first: str, second: str) -> None:
    run(ctx, (first, second))


@when(parsers.parse('a dev check runs with the option "{option}"'))
def one_option(ctx: Ctx, option: str) -> None:
    run(ctx, (option,))


@when("a dev check runs with no option")
def no_option(ctx: Ctx) -> None:
    run(ctx, ())


@then(parsers.parse('it is refused naming "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    assert text in ctx.refusal, ctx.refusal


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert ctx.fakes.sessions == {}


def started(ctx: Ctx) -> list[EpisodeStarted]:
    assert ctx.ran is not None
    log = event_store(ctx.settings, ctx.ran.run_id).read()
    return [e.payload for e in log if isinstance(e.payload, EpisodeStarted)]


@then(parsers.parse('{count:d} episodes ran in a run whose name starts with "{prefix}"'))
def episodes_ran(ctx: Ctx, count: int, prefix: str) -> None:
    assert ctx.ran is not None, ctx.refusal
    assert ctx.ran.run_id.startswith(prefix), ctx.ran.run_id
    assert len(started(ctx)) == count


@then(parsers.parse('every episode of arm "{option}" ran the agent on that option'))
def on_option(ctx: Ctx, option: str) -> None:
    assert sum(1 for s in started(ctx) if s.model_option == option) == 9


@then("no episode was recorded in the workspace's run")
def not_in_workspace(ctx: Ctx) -> None:
    workspace_run = ctx.settings.workspace.habitat.name
    assert not (ctx.data / workspace_run / "events.jsonl").exists()


@then(parsers.parse('the report has a row for "{first}" and "{second}" and says "{text}"'))
def rows(ctx: Ctx, first: str, second: str, text: str) -> None:
    assert ctx.ran is not None
    assert [a.arm for a in ctx.ran.report.arms] == [first, second]
    assert text in ctx.ran.text


@then(parsers.parse('the report has a row for "{arm}"'))
def one_row(ctx: Ctx, arm: str) -> None:
    assert ctx.ran is not None
    assert [a.arm for a in ctx.ran.report.arms] == [arm]


@given(parsers.parse("a clock on which the dev check takes {minutes:d} minutes"))
def clock(ctx: Ctx, minutes: int) -> None:
    ctx.settings = dataclasses.replace(ctx.settings, clock=stepping(minutes))


@when("the dev check runs from the command line")
def from_cli(ctx: Ctx) -> None:
    run(ctx, ())
    assert ctx.ran is not None, ctx.refusal
    ctx.code = dev_exit_code(ctx.ran.report)
    ctx.said = ctx.ran.text


@then(parsers.parse('it exits {code:d} saying "{text}"'))
def exits(ctx: Ctx, code: int, text: str) -> None:
    assert ctx.code == code
    assert text in ctx.said, ctx.said


@when(parsers.parse('"habitat {arguments}" runs'))
def cli_runs(ctx: Ctx, arguments: str) -> None:
    from typer.testing import CliRunner

    from habitat_control import cli

    ran = CliRunner().invoke(cli.app, [*arguments.split(), "--workspace", str(ctx.root)])
    assert ran.exit_code == 0, ran.output
    ctx.said = ran.output


@then(parsers.parse('it prints "{first}" and "{second}"'))
def prints(ctx: Ctx, first: str, second: str) -> None:
    lines = ctx.said.splitlines()
    assert first in lines, ctx.said
    assert second in lines, ctx.said


def commands(ctx: Ctx) -> dict[str, str]:
    """`# <backend>` lines, each followed by its command."""
    found: dict[str, str] = {}
    lines = ctx.said.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("# ") and index + 1 < len(lines):
            found[line[2:].split()[0]] = lines[index + 1]
    return found


@then(parsers.parse("it prints a llama-server command for each of {names}"))
def llama_commands(ctx: Ctx, names: str) -> None:

    expected = set(re.findall(r'"([^"]+)"', names))
    found = commands(ctx)
    assert set(found) == expected, ctx.said
    assert all(c.startswith("llama-server ") for c in found.values())


@then(
    parsers.parse(
        'the command for "{backend}" loads "{weights}" as "{alias}" on port {port:d} with '
        "{slots:d} slots"
    )
)
def llama_command(ctx: Ctx, backend: str, weights: str, alias: str, port: int, slots: int) -> None:
    command = commands(ctx)[backend].split()
    assert command[command.index("-hf") + 1] == weights
    assert command[command.index("--alias") + 1] == alias
    assert command[command.index("--port") + 1] == str(port)
    assert command[command.index("-np") + 1] == str(slots)
    assert "--kv-unified" in command


def llama_hosts(ctx: Ctx, environ: dict[str, str]) -> set[str]:
    """The address each printed command listens on, as a shell with `environ` reads it."""
    found: set[str] = set()
    for command in commands(ctx).values():
        words = command.split()
        host = words[words.index("--host") + 1]
        ran = subprocess.run(
            ["/bin/sh", "-c", f'printf %s "{host}"'],
            env=environ, capture_output=True, text=True, check=True,
        )  # fmt: skip
        found.add(ran.stdout)
    return found


@then(parsers.parse('every llama-server command listens on "{address}" when LLAMA_HOST is unset'))
def llama_listens_locally(ctx: Ctx, address: str) -> None:
    assert llama_hosts(ctx, {}) == {address}


@then(
    parsers.parse(
        'every llama-server command listens on "{address}" when LLAMA_HOST is "{setting}"'
    )
)
def llama_listens_where_told(ctx: Ctx, address: str, setting: str) -> None:
    assert llama_hosts(ctx, {"LLAMA_HOST": setting}) == {address}


@then(parsers.parse('the command for "{backend}" starts with thinking off'))
def llama_thinking_off(ctx: Ctx, backend: str) -> None:
    command = commands(ctx)[backend]
    assert """--chat-template-kwargs '{"enable_thinking": false}'""" in command, command


# --- Design note 124, amendment §3: the vLLM servers' commands, the tunnel, the bring-up ----


@given(parsers.parse('the experiment "{name}": cfrontier-dev on the "{profile}" profile'))
def experiment_copy(ctx: Ctx, name: str, profile: str) -> None:
    folder = ctx.root / "constitution" / "experiments"
    text = (folder / "cfrontier-dev.yaml").read_text(encoding="utf-8")
    copied = re.sub(r"^profile: \S+", f"profile: {profile}", text, count=1, flags=re.MULTILINE)
    # The baseline is the profile's own agent route (since note 130 §8 the workstation's agents
    # reason at low, `local_fast`'s do not).
    models = yaml.safe_load((ctx.root / "models.yaml").read_text(encoding="utf-8"))
    effort = models["profiles"][profile]["agent.*"]["reasoning_effort"]
    copied = re.sub(r"(baseline: \{model: \S+, reasoning: )\w+", rf"\g<1>{effort}", copied)
    (folder / f"{name}.yaml").write_text(copied, encoding="utf-8")


@when(parsers.parse('"habitat {arguments}" is refused'))
def cli_refused(ctx: Ctx, arguments: str) -> None:
    from typer.testing import CliRunner

    from habitat_control import cli

    ran = CliRunner().invoke(cli.app, [*arguments.split(), "--workspace", str(ctx.root)])
    assert ran.exit_code == 1, ran.output
    ctx.said = ran.output


@then(parsers.parse('it says "{first}" and "{second}"'))
def says(ctx: Ctx, first: str, second: str) -> None:
    assert first in ctx.said, ctx.said
    assert second in ctx.said, ctx.said


@then(parsers.parse("it prints a docker run command for each of {names}"))
def docker_commands(ctx: Ctx, names: str) -> None:
    expected = set(re.findall(r'"([^"]+)"', names))
    found = commands(ctx)
    assert set(found) == expected, ctx.said
    assert all(c.startswith("docker run ") for c in found.values())


def words(ctx: Ctx, backend: str) -> list[str]:
    return shlex.split(commands(ctx)[backend].replace("${HABITAT_DIR:-$HOME/habitat}", "H"))


def flag(command: list[str], name: str) -> str:
    return command[command.index(name) + 1]


@then(
    parsers.parse(
        'the command for "{backend}" serves "{weights}" as "{model}" on "{bound}" with the '
        '"{tool}" and "{reasoning}" parsers'
    )
)
def vllm_command(
    ctx: Ctx, backend: str, weights: str, model: str, bound: str, tool: str, reasoning: str
) -> None:
    command = words(ctx, backend)
    assert command[command.index("vllm/vllm-openai:v0.32.0") + 1] == weights
    assert flag(command, "--served-model-name") == model
    assert flag(command, "-p") == bound
    assert flag(command, "--tool-call-parser") == tool
    assert flag(command, "--reasoning-parser") == reasoning


@then(
    parsers.parse(
        'every command pins "{image}", caches prefixes, reports cached tokens and takes its '
        "sequences, window and memory share from the plan"
    )
)
def vllm_flags(ctx: Ctx, image: str) -> None:
    from habitat_core.serving import (
        ConcurrentPlan,
        MemorySplit,
        concurrent_plan,
        memory_split,
        profile_arms,
    )

    models = ctx.settings.workspace.models
    arms, members = profile_arms(models, "workstation_fast")
    plan = concurrent_plan(models, ctx.settings.workspace.agents, "workstation_fast", arms, members)
    assert isinstance(plan, ConcurrentPlan)
    split = memory_split(models, plan)
    assert isinstance(split, MemorySplit)
    for share in split.shares:
        command = words(ctx, share.backend)
        assert image in command
        assert "--enable-prefix-caching" in command
        assert "--enable-prompt-tokens-details" in command
        assert "--enable-auto-tool-choice" in command
        assert flag(command, "--max-num-seqs") == str(share.need)
        assert flag(command, "--max-model-len") == "16384"
        assert flag(command, "--gpu-memory-utilization") == f"{share.utilisation:.2f}"


@then(parsers.parse('no command turns thinking off, since every server carries a "-low" option'))
def thinking_stays(ctx: Ctx) -> None:
    assert "--default-chat-template-kwargs" not in ctx.said


@then(
    parsers.parse(
        'the command for "{backend}" has {need:d} sequences: four arms\' customers, the '
        '"e4b-low" agent and a spare'
    )
)
def experiment_need(ctx: Ctx, backend: str, need: int) -> None:
    assert flag(words(ctx, backend), "--max-num-seqs") == str(need)


@then(parsers.parse('it prints the line "{line}"'))
def prints_line(ctx: Ctx, line: str) -> None:
    assert line in ctx.said.splitlines(), ctx.said


STAND_INS = {
    # Every call is logged; `run` logs whether its mount's source exists, `ps` finds one running
    # server, `inspect` says it runs, `logs` has vLLM's line on maximum concurrency.
    "docker": """#!/bin/sh
echo "docker $*" >> "$LOG"
case "$1" in
  run) source=$(echo "$*" | sed -n 's/.* -v \\([^:]*\\):.*/\\1/p')
       if [ -d "$source" ]; then echo "mount $source exists" >> "$LOG"; fi ;;
  ps) echo old-server ;;
  inspect) echo true ;;
  logs) echo "Maximum concurrency for 16,384 tokens per request: 40.00x" ;;
esac
""",
    # A server answers on its second probe.
    "curl": """#!/bin/sh
port=$(echo "$*" | sed -n 's/.*127.0.0.1:\\([0-9]*\\).*/\\1/p')
if [ -f "$STATE/$port" ]; then echo "curl $port answered" >> "$LOG"; exit 0; fi
touch "$STATE/$port"; echo "curl $port refused" >> "$LOG"; exit 7
""",
    "sudo": "#!/bin/sh\nexit 1\n",
    "sleep": "#!/bin/sh\nexit 0\n",
}


@when("the script runs against a stand-in docker whose servers answer on their second probe")
def run_script(ctx: Ctx, tmp_path: Path) -> None:
    run_stand_in(ctx, tmp_path, {})


@when(
    parsers.parse('the script runs against a stand-in docker with the workstation directory "{d}"')
)
def run_script_in(ctx: Ctx, tmp_path: Path, d: str) -> None:
    run_stand_in(ctx, tmp_path, {"HABITAT_DIR": str(tmp_path / d)})


def run_stand_in(ctx: Ctx, tmp_path: Path, given: dict[str, str]) -> None:
    """The script under stand-ins for docker, curl, sudo and sleep, in a home of its own."""
    import os
    import subprocess

    bin_dir, state, home = tmp_path / "bin", tmp_path / "state", tmp_path / "home"
    home.mkdir()
    bin_dir.mkdir()
    state.mkdir()
    for name, text in STAND_INS.items():
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    log = tmp_path / "calls.log"
    script = tmp_path / "up.sh"
    script.write_text(ctx.said)
    environ = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "LOG": str(log),
        "STATE": str(state),
        "HOME": str(home),
        **given,
    }
    if "HABITAT_DIR" not in given:
        environ.pop("HABITAT_DIR", None)
    ran = subprocess.run(
        ["bash", str(script)], env=environ, capture_output=True, text=True, check=False
    )
    assert ran.returncode == 0, ran.stdout + ran.stderr
    ctx.said = ran.stdout
    ctx.calls = log.read_text().splitlines()


@then(parsers.parse('it removed the running "{prefix}" containers before starting any'))
def removed_first(ctx: Ctx, prefix: str) -> None:
    calls = ctx.calls
    removed = next(i for i, c in enumerate(calls) if c.startswith("docker rm -f old-server"))
    started = next(i for i, c in enumerate(calls) if c.startswith("docker run "))
    assert f"name=^{prefix}" in calls[0], calls
    assert removed < started


@then(parsers.parse("it started {names} in that order, each after the previous one answered"))
def started_in_order(ctx: Ctx, names: str) -> None:
    calls = ctx.calls
    expected = re.findall(r'"([^"]+)"', names)
    runs = [i for i, c in enumerate(calls) if c.startswith("docker run ")]
    assert [calls[i].split()[4] for i in runs] == expected, calls
    answered = [i for i, c in enumerate(calls) if c.endswith(" answered")]
    assert len(answered) == len(runs)
    for run, answer, following in zip(runs, answered, [*runs[1:], len(calls)], strict=True):
        assert run < answer < following, calls
    assert "needs 161: Maximum concurrency" in ctx.said, ctx.said


@then(parsers.parse('every server mounts "{path}" as its model cache, made before it started'))
def mounts_cache(ctx: Ctx, path: str) -> None:
    source = ctx.tmp / path
    runs = [i for i, c in enumerate(ctx.calls) if c.startswith("docker run ")]
    assert runs, ctx.calls
    for i in runs:
        assert f" -v {source}:/root/.cache/huggingface " in ctx.calls[i], ctx.calls[i]
        assert ctx.calls[i + 1] == f"mount {source} exists", ctx.calls


# --- B130.15: a learner round's parallelism (design note 130 §9) ---------------------------


@then(parsers.parse('a round for "{agent}" on "{profile}" may play {n:d} episodes at once'))
def round_plays_at_once(ctx: Ctx, agent: str, profile: str, n: int) -> None:
    from habitat_control.shell.improve import round_parallel

    settings = replace(settings_for(ctx.root, ctx.data), profile=profile)
    assert round_parallel(settings, agent, None) == n


@then(parsers.parse('a round for "{agent}" on "{profile}" plays one episode at a time'))
def round_one_at_a_time(ctx: Ctx, agent: str, profile: str) -> None:
    round_plays_at_once(ctx, agent, profile, 1)
