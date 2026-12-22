"""Bindings for features/record_stack.feature (design note 150 §2, §4 and §7): the parsed
compose file, the collector's configuration and the record's schema files. No Docker engine."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast

import yaml
from pytest_bdd import parsers, scenarios, then, when

scenarios("record_stack.feature")

DB_SECRETS = {
    "postgres-password",
    "control-db-password",
    "grader-db-password",
    "gateway-db-password",
}
IMMUTABLE = ("events", "job_events", "archives", "artefacts", "spans")


def _load(path: Path) -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load(path.read_text(encoding="utf-8")))


@when("the compose file is read", target_fixture="compose")
def compose(repo: Path) -> dict[str, Any]:
    return _load(repo / "compose.yaml")


@when("the collector's configuration is read", target_fixture="collector")
def collector(repo: Path) -> dict[str, Any]:
    return _load(repo / "collector" / "config.yaml")


@when("the schema files of the record are read", target_fixture="schema")
def schema(repo: Path) -> str:
    files = sorted((repo / "db" / "record").glob("[0-9][0-9][0-9]_*.sql"))
    assert files
    text = "\n".join(path.read_text(encoding="utf-8") for path in files)
    return re.sub(r"--[^\n]*", "", text)


def _services(found: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return cast("dict[str, dict[str, Any]]", found["services"])


def _secrets(service: dict[str, Any]) -> set[str]:
    return {s if isinstance(s, str) else s["source"] for s in service.get("secrets", [])}


def _networks(service: dict[str, Any]) -> set[str]:
    found = service.get("networks", [])
    return set(found)


def _holders(found: dict[str, Any], secret: str) -> set[str]:
    return {name for name, service in _services(found).items() if secret in _secrets(service)}


@then(
    parsers.parse(
        'the secret "{secret}" is mounted by "{first}" and "{second}" and by no other service'
    )
)
def held_by(compose: dict[str, Any], secret: str, first: str, second: str) -> None:
    assert _holders(compose, secret) == {first, second}


@then(
    '"control" mounts its own role\'s password and the ingest token, and no other database secret'
)
def control_secrets(compose: dict[str, Any]) -> None:
    held = _secrets(_services(compose)["control"])
    assert {"control-db-password", "ingest-token"} <= held
    assert held & DB_SECRETS == {"control-db-password"}
    assert _holders(compose, "control-db-password") == {"control", "db-init"}
    assert _holders(compose, "grader-db-password") == {"db-init"}
    assert _holders(compose, "gateway-db-password") == {"db-init"}


@then("no service's environment carries a database password")
def no_password_in_environment(compose: dict[str, Any]) -> None:
    for name, service in _services(compose).items():
        environment = service.get("environment") or {}
        pairs = (
            environment.items()
            if isinstance(environment, dict)
            else (item.split("=", 1) for item in environment if "=" in item)
        )
        for key, value in pairs:
            assert key not in ("POSTGRES_PASSWORD", "PGPASSWORD"), (name, key)
            if "postgres" in str(value) and "://" in str(value):
                # Design note 159 §2a: the address is read with compose's defaults filled in.
                address = re.sub(r"\$\{\w+:-([^}]*)\}", r"\1", str(value))
                assert re.fullmatch(r"postgres(ql)?://[a-z_]+@[^:@/]+(:\d+)?/\w+", address), (
                    name,
                    key,
                )


@then(parsers.parse('the network "{network}" is internal and holds "{a}" and "{b}" only'))
def network_holds(compose: dict[str, Any], network: str, a: str, b: str) -> None:
    assert compose["networks"][network] == {"internal": True}
    on = {name for name, service in _services(compose).items() if network in _networks(service)}
    assert on == {a, b}


@then('"control" is on neither')
def control_on_neither(compose: dict[str, Any]) -> None:
    assert not _networks(_services(compose)["control"]) & {"sealed-db", "gateway-db"}


def _grants(found: str, role: str) -> list[tuple[set[str], str]]:
    grants: list[tuple[set[str], str]] = []
    for match in re.finditer(r"GRANT\s+(.*?)\s+ON\s+(.*?)\s+TO\s+(\w+)\s*;", found, re.S | re.I):
        privileges, objects, grantee = match.groups()
        if grantee == role:
            grants.append(({p.strip().upper() for p in privileges.split(",")}, objects))
    return grants


@then(
    parsers.parse(
        '"{role}" is granted only SELECT and INSERT on "events", "job_events", "archives", '
        '"artefacts" and "spans"'
    )
)
def immutable_grants(schema: str, role: str) -> None:
    for table in IMMUTABLE:
        found = [
            privileges
            for privileges, objects in _grants(schema, role)
            if re.search(rf"record\.{table}\b", objects)
        ]
        assert found == [{"SELECT", "INSERT"}], (table, found)


@then("no schema file grants it ALL, TRUNCATE, REFERENCES, TRIGGER or the ownership of a table")
def no_wide_grants(schema: str) -> None:
    for privileges, objects in _grants(schema, "habitat_control"):
        assert not privileges & {"ALL", "ALL PRIVILEGES", "TRUNCATE", "REFERENCES", "TRIGGER"}, (
            privileges,
            objects,
        )
        assert privileges <= {"SELECT", "INSERT", "UPDATE", "DELETE", "USAGE", "EXECUTE"}
    assert not re.search(r"OWNER\s+TO", schema, re.I)
    assert not re.search(r"GRANT\s+\w+\s+TO\s+habitat_control", schema, re.I)
    assert not re.search(r"ALTER\s+DEFAULT\s+PRIVILEGES", schema, re.I)


@then(parsers.parse('the spans table has the constraint "{name}"'))
def spans_constraint(schema: str, name: str) -> None:
    assert f"CONSTRAINT {name} CHECK (NOT attributes @> " in schema
    assert '\'[{"key": "habitat.sealed"}]\'' in schema


@then(
    parsers.parse(
        '"db-init" runs "{script}" on the image "postgres" is pinned to, mounts "./db" '
        "read-only and does not restart"
    )
)
def db_init(compose: dict[str, Any], repo: Path, script: str) -> None:
    services = _services(compose)
    found = services["db-init"]
    assert found["image"] == services["postgres"]["image"]
    assert "@sha256:" in found["image"]
    assert found["entrypoint"] == [script]
    assert found["volumes"] == ["./db:/db:ro"]
    assert found["restart"] == "no"
    assert found["cap_drop"] == ["ALL"]
    assert (repo / "db" / "init.sh").stat().st_mode & 0o111


@then('"control" starts only after "db-init" completed successfully')
def control_after(compose: dict[str, Any]) -> None:
    depends = _services(compose)["control"]["depends_on"]
    assert depends["db-init"] == {"condition": "service_completed_successfully"}
    assert _services(compose)["db-init"]["depends_on"]["postgres"] == {
        "condition": "service_healthy"
    }


@then(
    "control's database address names its environment's control role and record database, "
    "with no password in it"
)
def control_address(compose: dict[str, Any]) -> None:
    environment = _services(compose)["control"]["environment"]
    assert (
        environment["HABITAT_DATABASE_URL"]
        == "postgresql://${HABITAT_ENVIRONMENT_DB:-habitat_commerce_demo}_control@postgres:5432/"
        "${HABITAT_ENVIRONMENT_DB:-habitat_commerce_demo}"
    )
    assert environment["HABITAT_DATABASE_PASSWORD_FILE"] == "/run/secrets/control-db-password"
    assert environment["HABITAT_INGEST_TOKEN_FILE"] == "/run/secrets/ingest-token"


@then(parsers.parse('the store setting defaults to "{store}" (B150.48, 20 Nov 2026)'))
def store_default(compose: dict[str, Any], store: str) -> None:
    environment = _services(compose)["control"]["environment"]
    assert environment["HABITAT_STORE"] == f"${{HABITAT_STORE:-{store}}}"


def _pipeline(found: dict[str, Any], name: str) -> dict[str, list[str]]:
    return cast("dict[str, list[str]]", found["service"]["pipelines"][name])


@then(
    parsers.parse(
        'the pipeline "{pipeline}" runs the filter "{name}" before its exporter and after the '
        "batch processor"
    )
)
def filter_placed(collector: dict[str, Any], pipeline: str, name: str) -> None:
    found = _pipeline(collector, pipeline)
    processors = found["processors"]
    assert processors[-1] == name
    assert processors.index("batch") < processors.index(name)
    assert found["exporters"] == ["otlphttp/record"]
    assert found["receivers"] == ["otlp"]


@then(
    parsers.parse(
        'that filter drops a span that carries "{mark}" whatever its value, and the gateway\'s '
        "outbound span"
    )
)
def filter_conditions(collector: dict[str, Any], mark: str) -> None:
    conditions = collector["processors"]["filter/record"]["traces"]["span"]
    assert conditions[:2] == [
        f'attributes["{mark}"] != nil',
        'attributes["agentgateway.outbound.kind"] != nil',
    ]


@then(parsers.parse('the filter "{name}" drops a span without "{attribute}"'))
def filter_environment(collector: dict[str, Any], name: str, attribute: str) -> None:
    conditions = collector["processors"][name]["traces"]["span"]
    assert conditions == [
        'attributes["habitat.sealed"] != nil',
        'attributes["agentgateway.outbound.kind"] != nil',
        f'attributes["{attribute}"] == nil',
    ]


@then("the pipelines to the trace store and the usage stream do not run that filter")
def filter_elsewhere(collector: dict[str, Any]) -> None:
    for pipeline in ("traces", "traces/usage"):
        assert "filter/record" not in _pipeline(collector, pipeline)["processors"]


@then("no service but the gateway's is given an OpenTelemetry exporter's address")
def no_exporter(compose: dict[str, Any]) -> None:
    """The gateway's tracing address is in its rendered configuration (`HABITAT_COLLECTOR`
    of the service that renders it); an app with `OTEL_EXPORTER_*` or `OTEL_TRACES_EXPORTER`
    would export spans of its own, which carry no environment."""
    for name, service in _services(compose).items():
        environment = service.get("environment") or {}
        keys = (
            [str(item).split("=", 1)[0] for item in environment]
            if isinstance(environment, list)
            else [str(key) for key in environment]
        )
        exporting = [
            key for key in keys if key.startswith("OTEL_EXPORTER") or key == "OTEL_TRACES_EXPORTER"
        ]
        assert not exporting, f"{name}: {exporting}"


@then(parsers.parse('that filter\'s error mode is "{mode}"'))
def filter_mode(collector: dict[str, Any], mode: str) -> None:
    assert collector["processors"]["filter/record"]["error_mode"] == mode


@then('the pipeline "traces" to the trace store is still unfiltered')
def store_unfiltered(collector: dict[str, Any]) -> None:
    found = _pipeline(collector, "traces")
    assert found["processors"] == ["memory_limiter", "batch"]
    assert found["exporters"] == ["file/traces"]


@then(
    parsers.parse(
        'the exporter "{name}" sends JSON to "{endpoint}" with a bearer token read from "{path}"'
    )
)
def exporter(collector: dict[str, Any], name: str, endpoint: str, path: str) -> None:
    found = collector["exporters"][name]
    assert found["traces_endpoint"] == f"${{env:HABITAT_INGEST_TRACES_ENDPOINT:-{endpoint}}}"
    assert found["encoding"] == "json"
    assert found["compression"] == "none"
    assert found["headers"] == {"Authorization": f"Bearer ${{file:{path}}}"}


@then("it retries without limit and has no file storage")
def retries(collector: dict[str, Any]) -> None:
    found = collector["exporters"]["otlphttp/record"]
    assert found["retry_on_failure"]["enabled"] is True
    assert found["retry_on_failure"]["max_elapsed_time"] == "0s"
    assert "storage" not in found["sending_queue"]
    assert "extensions" not in collector


@then(
    parsers.parse(
        'the compose file mounts the secret "{secret}" in "{a}" and "{b}" and nowhere else'
    )
)
def token_mounts(repo: Path, secret: str, a: str, b: str) -> None:
    assert _holders(_load(repo / "compose.yaml"), secret) == {a, b}


@then('"make secrets" creates every secret file the compose file names')
def secrets_made(repo: Path) -> None:
    makefile = (repo / "Makefile").read_text(encoding="utf-8")
    target = makefile[makefile.index("\nsecrets:") : makefile.index("\ndev-up:")]
    for name, found in _load(repo / "compose.yaml")["secrets"].items():
        assert found["file"] == f"runs/secrets/{name}"
        assert name in target, name


@then(
    "the replay configuration's sealed filter, record filter and record exporter equal the stack's"
)
def replay_same(collector: dict[str, Any], repo: Path) -> None:
    replay = _load(repo / "collector" / "replay.yaml")
    for name in ("filter/sealed", "filter/record"):
        assert replay["processors"][name] == collector["processors"][name], name
    assert replay["exporters"] == {"otlphttp/record": collector["exporters"]["otlphttp/record"]}


@then("its only pipeline is the record's, with the same processors in the same order")
def replay_pipeline(collector: dict[str, Any], repo: Path) -> None:
    replay = _load(repo / "collector" / "replay.yaml")
    assert replay["service"]["pipelines"] == {
        "traces/record": _pipeline(collector, "traces/record")
    }


@then("it writes to no file")
def replay_no_file(repo: Path) -> None:
    replay = _load(repo / "collector" / "replay.yaml")
    assert not [name for name in replay["exporters"] if name.startswith("file")]
