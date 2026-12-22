"""B000.7 for the stub: health and the OpenAPI document."""

from fastapi.testclient import TestClient

from habitat_stub import __version__
from habitat_stub.api import create_app_from_environ


def test_health_and_openapi() -> None:
    client = TestClient(create_app_from_environ({"HABITAT_STUB_LATENCY": "0:0"}))
    assert client.get("/healthz").json() == {"name": "habitat-stub", "version": __version__}
    assert "/v1/chat/completions" in client.get("/openapi.json").json()["paths"]
    models = {m["id"] for m in client.get("/v1/models").json()["data"]}
    assert {"stub-agent", "stub-customer", "stub-text", "stub-person"} <= models
    # Design note 099: the stand-in for a model option's larger model.
    assert "stub-agent-flash" in models
