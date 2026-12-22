"""Unit tests for the pure core: validation, command line, CLI environment, outcomes."""

from itertools import pairwise

import pytest

from habitat_sandbox.core import (
    GATEWAY_NETWORK,
    InvalidSpecError,
    Mount,
    SandboxSpec,
    classify,
    cli_env,
    docker_argv,
    policy_hash,
    runtime_problems,
    validate,
    worker_request,
)

from .strategies import TEST_IMAGE


def spec(**fields: object) -> SandboxSpec:
    return SandboxSpec.model_validate({"image": TEST_IMAGE, **fields})


def codes(sandbox_spec: SandboxSpec, *, allow_runc: bool = False) -> set[str]:
    return {problem.code for problem in validate(sandbox_spec, allow_runc=allow_runc)}


def option(argv: tuple[str, ...], flag: str) -> str:
    return argv[argv.index(flag) + 1]


class TestDefaults:
    def test_defaults_are_spike_03s(self) -> None:
        default = spec()
        assert default.runtime == "runsc"
        assert default.network == "none"
        assert default.pids == 256
        assert default.memory_mb == 256
        assert default.tmpfs_mb == 16
        assert default.user == "10001:10001"
        assert validate(default) == ()


class TestValidationDenies:
    @pytest.mark.parametrize(
        "source",
        [
            "/var/run/docker.sock",
            "/run/docker.sock",
            "/run/containerd/containerd.sock",
            "/srv/engine/podman.sock",
            "/var/run",
            "/run",
            "/var",
            "/",
            "/home/someone/.docker/run",
            "/home/someone/.colima/default",
            "/home/someone/.lima/colima",
            "/home/someone/.orbstack/run",
        ],
    )
    def test_engine_sockets_and_their_parents_cannot_be_mounted(self, source: str) -> None:
        assert "engine_socket" in codes(spec(ro_mounts=(Mount(source=source, target="/opt/x"),)))

    @pytest.mark.parametrize("target", ["/", "/proc", "/proc/1", "/sys/fs", "/dev", "/tmp", "x"])
    def test_mount_targets_stay_out_of_system_paths(self, target: str) -> None:
        assert "mount_target" in codes(spec(ro_mounts=(Mount(source="/srv/a", target=target),)))

    @pytest.mark.parametrize("source", ["relative/path", "/srv/a,b", "/srv/a=b", "/srv/a\nb"])
    def test_mount_sources_are_plain_absolute_paths(self, source: str) -> None:
        assert "mount_source" in codes(spec(ro_mounts=(Mount(source=source, target="/opt/x"),)))

    @pytest.mark.parametrize(
        "name", ["GEMINI_API_KEY", "OPENAI_API_KEY", "GITHUB_TOKEN", "DB_PASSWORD", "MY_SECRET"]
    )
    def test_credential_names_are_refused_without_the_value(self, name: str) -> None:
        value = "AIzaSyD" + "x" * 30
        problems = validate(spec(env=((name, value),)))
        assert {problem.code for problem in problems} == {"env_credential"}
        assert all(value not in problem.render() for problem in problems)

    def test_credential_values_are_refused_without_the_value(self) -> None:
        value = "sk-" + "a" * 40
        problems = validate(spec(env=(("PYTHONUNBUFFERED", value),)))
        assert "env_credential" in {problem.code for problem in problems}
        assert all(value not in problem.render() for problem in problems)

    def test_names_outside_the_allow_list_are_refused(self) -> None:
        assert codes(spec(env=(("LD_PRELOAD", "/x.so"),))) == {"env_not_allowed"}

    def test_the_call_id_is_set_by_the_runner_only(self) -> None:
        assert codes(spec(env=(("HABITAT_CALL_ID", "abc"),))) == {"env_reserved"}

    def test_duplicate_names_are_refused(self) -> None:
        env = (("PYTHONUNBUFFERED", "1"), ("PYTHONUNBUFFERED", "0"))
        assert "env_duplicate" in codes(spec(env=env))

    @pytest.mark.parametrize(
        "image",
        [
            "python:3.12-slim",
            "python",
            "python@sha256:abc",
            "python@sha256:" + "A" * 64,
            "py thon@sha256:" + "a" * 64,
        ],
    )
    def test_images_must_be_pinned_by_digest(self, image: str) -> None:
        assert codes(spec(image=image)) == {"image_not_pinned"}

    @pytest.mark.parametrize("user", ["0:0", "0:1000", "1000:0", "root", "1000", "-1:-1"])
    def test_the_user_is_a_numeric_non_root_uid_and_gid(self, user: str) -> None:
        assert codes(spec(user=user)) == {"user"}

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("cpus", 0.0),
            ("cpus", 64.0),
            ("memory_mb", 8),
            ("pids", 16),
            ("pids", 100_000),
            ("tmpfs_mb", 0),
            ("wall_s", 0.1),
            ("wall_s", 7_200.0),
        ],
    )
    def test_limits_stay_in_range(self, field: str, value: float) -> None:
        assert codes(spec(**{field: value})) == {"limit"}

    def test_runc_needs_an_explicit_allowance(self) -> None:
        assert codes(spec(runtime="runc")) == {"runc_not_allowed"}
        assert codes(spec(runtime="runc"), allow_runc=True) == set()

    @pytest.mark.parametrize("command", [(), ("python", "a\x00b"), ("",)])
    def test_the_worker_command_is_non_empty_and_printable(self, command: tuple[str, ...]) -> None:
        assert codes(spec(worker_command=command)) == {"worker_command"}


class TestRuntimeAvailability:
    def test_missing_gvisor_is_refused(self) -> None:
        problems = runtime_problems(spec(runtime="runsc"), frozenset({"runc"}))
        assert [problem.code for problem in problems] == ["runtime_missing"]

    def test_runsc_uds_must_be_registered_too(self) -> None:
        problems = runtime_problems(spec(runtime="runsc-uds"), frozenset({"runc", "runsc"}))
        assert [problem.code for problem in problems] == ["runtime_missing"]

    def test_an_unreachable_engine_fails_closed(self) -> None:
        problems = runtime_problems(spec(), None)
        assert [problem.code for problem in problems] == ["engine_unreachable"]

    def test_a_registered_runtime_passes(self) -> None:
        assert runtime_problems(spec(), frozenset({"runc", "runsc"})) == ()


class TestCommandLine:
    def test_carries_the_spike_03_defaults(self) -> None:
        argv = docker_argv(spec(), "c1", ("python", "-c", "pass"))
        assert option(argv, "--runtime") == "runsc"
        assert option(argv, "--network") == "none"
        assert option(argv, "--pids-limit") == "256"
        assert option(argv, "--memory") == "256m"
        assert option(argv, "--memory-swap") == "256m"
        assert option(argv, "--cpus") == "1"
        assert option(argv, "--user") == "10001:10001"
        assert option(argv, "--log-driver") == "none"
        assert option(argv, "--name") == "habitat-sbx-c1"
        tmpfs = option(argv, "--tmpfs")
        assert tmpfs.startswith("/tmp:")
        assert {"noexec", "nosuid", "nodev", "size=16m"} <= set(tmpfs.split(":", 1)[1].split(","))

    def test_sets_the_call_id_and_the_policy_label(self) -> None:
        default = spec()
        argv = docker_argv(default, "c1", ())
        assert ("--env", "HABITAT_CALL_ID=c1") in set(pairwise(argv))
        assert option(argv, "--label") == f"habitat.sandbox.policy={policy_hash(default)}"

    def test_mounts_are_read_only_bind_mounts(self) -> None:
        argv = docker_argv(spec(ro_mounts=(Mount(source="/srv/a", target="/opt/a"),)), "c1", ())
        assert option(argv, "--mount") == "type=bind,source=/srv/a,target=/opt/a,readonly"

    def test_gateway_network_uses_the_internal_network(self) -> None:
        argv = docker_argv(spec(network="gateway"), "c1", ())
        assert option(argv, "--network") == GATEWAY_NETWORK

    def test_runsc_uds_is_passed_through(self) -> None:
        assert option(docker_argv(spec(runtime="runsc-uds"), "c1", ()), "--runtime") == "runsc-uds"

    def test_invalid_specs_are_never_turned_into_a_command_line(self) -> None:
        with pytest.raises(InvalidSpecError):
            docker_argv(spec(image="python:3.12-slim"), "c1", ())

    @pytest.mark.parametrize("call_id", ["", "UPPER", "a b", "x" * 41, "../x"])
    def test_call_ids_are_short_and_plain(self, call_id: str) -> None:
        with pytest.raises(ValueError, match="call id"):
            docker_argv(spec(), call_id, ())


class TestCliEnvironment:
    def test_keeps_only_what_the_docker_cli_needs(self) -> None:
        environ = {
            "PATH": "/usr/bin",
            "HOME": "/home/u",
            "DOCKER_HOST": "unix:///x.sock",
            "DOCKER_CONTEXT": "colima",
            "OPENAI_API_KEY": "sk-" + "a" * 40,
            "HABITAT_CANARY_API_KEY": "canary",
            "AWS_SECRET_ACCESS_KEY": "x",
        }
        assert cli_env(environ) == {
            "PATH": "/usr/bin",
            "HOME": "/home/u",
            "DOCKER_HOST": "unix:///x.sock",
            "DOCKER_CONTEXT": "colima",
        }


class TestOutcome:
    @pytest.mark.parametrize("exit_code", [2, 137])
    def test_b006_11_exit_2_and_137_are_violations(self, exit_code: int) -> None:
        assert classify(exit_code, timed_out=False) == "violation"

    def test_a_timeout_wins_over_the_kill_exit_code(self) -> None:
        assert classify(137, timed_out=True) == "timeout"
        assert classify(None, timed_out=True) == "timeout"

    @pytest.mark.parametrize(("exit_code", "outcome"), [(0, "ok"), (1, "error"), (64, "error")])
    def test_other_exits(self, exit_code: int, outcome: str) -> None:
        assert classify(exit_code, timed_out=False) == outcome

    def test_no_exit_code_without_a_timeout_is_an_error(self) -> None:
        assert classify(None, timed_out=False) == "error"


class TestWorkerRequest:
    def test_name_line_then_payload(self) -> None:
        assert worker_request("echo", b"a\nb") == b"echo\na\nb"

    @pytest.mark.parametrize("entrypoint", ["", "a b", "a\nb", "x" * 201, "é"])
    def test_entrypoint_names_are_plain(self, entrypoint: str) -> None:
        with pytest.raises(ValueError, match="entry point"):
            worker_request(entrypoint, b"")
