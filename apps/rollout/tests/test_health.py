"""B000.7: every HTTP app reports health and documents itself."""

from fastapi.testclient import TestClient

from habitat_rollout import __version__
from habitat_rollout.api import create_app


def test_health_names_the_app_and_version() -> None:
    response = TestClient(create_app()).get("/healthz")
    assert response.status_code == 200
    body = response.json()
    assert (body["name"], body["version"]) == ("habitat-rollout", __version__)
    # B130.10: the digest of the code it runs, stable while the code is.
    assert len(body["code"]) == 64
    assert TestClient(create_app()).get("/healthz").json()["code"] == body["code"]


def test_openapi_document_is_served() -> None:
    document = TestClient(create_app()).get("/openapi.json").json()
    assert "/healthz" in document["paths"]
