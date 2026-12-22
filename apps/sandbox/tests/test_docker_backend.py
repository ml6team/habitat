"""The Docker backend with a fake engine: fail-closed checks, timeouts, outcomes."""

import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from habitat_sandbox.core import SandboxSpec, container_name, policy_hash, worker_request
from habitat_sandbox.shell.docker import Completed, DockerSandbox, subprocess_runner

from .strategies import TEST_IMAGE


@dataclass
class FakeEngine:
    runtimes: tuple[str, ...] | None = ("runc", "runsc", "runsc-uds")
    run_result: Completed = field(default_factory=lambda: Completed(0, b"out", b"", False))
    calls: list[tuple[tuple[str, ...], bytes, float | None, dict[str, str]]] = field(
        default_factory=list[tuple[tuple[str, ...], bytes, float | None, dict[str, str]]]
    )

    def __call__(
        self, argv: Sequence[str], *, stdin: bytes, timeout_s: float | None, env: Mapping[str, str]
    ) -> Completed:
        self.calls.append((tuple(argv), stdin, timeout_s, dict(env)))
        if tuple(argv[:2]) == ("docker", "info"):
            if self.runtimes is None:
                return Completed(1, b"", b"Cannot connect to the Docker daemon", False)
            body = json.dumps({name: {} for name in self.runtimes}).encode()
            return Completed(0, body, b"", False)
        if tuple(argv[:2]) == ("docker", "run"):
            return self.run_result
        return Completed(0, b"", b"", False)

    def argvs(self, verb: str) -> list[tuple[str, ...]]:
        return [argv for argv, *_ in self.calls if argv[1] == verb]


def sandbox(engine: FakeEngine, **fields: object) -> DockerSandbox:
    clock = iter([10.0, 10.25])
    return DockerSandbox(
        spec=SandboxSpec.model_validate({"image": TEST_IMAGE, **fields}),
        runner=engine,
        new_call_id=lambda: "fixed1",
        clock=lambda: next(clock),
        environ={"PATH": "/usr/bin", "HOME": "/h", "OPENAI_API_KEY": "sk-" + "a" * 40},
    )


def test_a_call_runs_the_worker_with_the_request_on_stdin() -> None:
    engine = FakeEngine()
    result = sandbox(engine).call("echo", b"data")
    (argv,) = engine.argvs("run")
    _, stdin, timeout_s, env = next(call for call in engine.calls if call[0] == argv)
    assert argv[-4:] == ("python", "-I", "-m", "habitat_sandbox.worker")
    assert stdin == worker_request("echo", b"data")
    assert timeout_s == 30.0
    assert env == {"PATH": "/usr/bin", "HOME": "/h"}
    assert result.outcome == "ok"
    assert result.stdout == b"out"
    assert result.call_id == "fixed1"
    assert result.wall_ms == 250.0
    assert result.policy_hash == policy_hash(SandboxSpec(image=TEST_IMAGE))


def test_exec_runs_the_command_with_empty_stdin() -> None:
    engine = FakeEngine()
    sandbox(engine).exec(["python", "-c", "pass"])
    (argv,) = engine.argvs("run")
    assert argv[-3:] == ("python", "-c", "pass")
    assert next(call[1] for call in engine.calls if call[0] == argv) == b""


def test_an_unreachable_engine_refuses_and_starts_nothing() -> None:
    engine = FakeEngine(runtimes=None)
    result = sandbox(engine).call("echo", b"")
    assert result.outcome == "refused"
    assert [problem.code for problem in result.problems] == ["engine_unreachable"]
    assert engine.argvs("run") == []


def test_an_invalid_spec_refuses_before_asking_the_engine() -> None:
    engine = FakeEngine()
    result = sandbox(engine, image="python:3.12-slim").call("echo", b"")
    assert result.outcome == "refused"
    assert engine.calls == []


def test_runc_is_refused_unless_the_profile_allows_it() -> None:
    engine = FakeEngine(runtimes=("runc",))
    assert sandbox(engine, runtime="runc").call("echo", b"").outcome == "refused"
    allowed = DockerSandbox(
        spec=SandboxSpec(image=TEST_IMAGE, runtime="runc"), allow_runc=True, runner=engine
    )
    assert allowed.call("echo", b"").outcome == "ok"


def test_a_timeout_removes_the_container() -> None:
    engine = FakeEngine(run_result=Completed(None, b"partial", b"", True))
    result = sandbox(engine).exec(["sleep", "60"])
    assert result.outcome == "timeout"
    assert engine.argvs("rm") == [("docker", "rm", "--force", container_name("fixed1"))]


def test_exit_137_is_reported_as_a_violation() -> None:
    engine = FakeEngine(run_result=Completed(137, b"", b"killed", False))
    result = sandbox(engine).exec(["python", "-c", "x"])
    assert result.outcome == "violation"
    assert result.exit_code == 137
    assert result.stderr_tail == "killed"


def test_the_subprocess_runner_reports_exit_codes_and_timeouts() -> None:
    env = {"PATH": "/usr/bin:/bin"}
    done = subprocess_runner(
        [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read()); sys.exit(3)"],
        stdin=b"hi",
        timeout_s=10,
        env=env,
    )
    assert done == Completed(3, b"hi", b"", False)
    slow = subprocess_runner(
        [sys.executable, "-c", "import time; time.sleep(10)"], stdin=b"", timeout_s=0.5, env=env
    )
    assert slow.timed_out
    assert slow.exit_code is None
