"""B000.7: every HTTP app reports health and documents itself."""

from fastapi.testclient import TestClient

from habitat_learn import __version__
from habitat_learn.api import create_app


def test_health_names_the_app_and_version() -> None:
    response = TestClient(create_app()).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"name": "habitat-learn", "version": __version__}


def test_openapi_document_is_served() -> None:
    document = TestClient(create_app()).get("/openapi.json").json()
    assert "/healthz" in document["paths"]
