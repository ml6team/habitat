"""B000.7 for the grader: health and OpenAPI document."""

from fastapi.testclient import TestClient

from habitat_grader import __version__
from habitat_grader.api import create_app


def test_healthz_names_the_app_and_version() -> None:
    response = TestClient(create_app()).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"name": "habitat-grader", "version": __version__}


def test_openapi_document_is_published() -> None:
    response = TestClient(create_app()).get("/openapi.json")
    assert response.status_code == 200
    document = response.json()
    assert document["info"]["title"] == "habitat-grader"
    assert "/healthz" in document["paths"]


def test_importing_the_api_does_not_import_tau2() -> None:
    import subprocess
    import sys

    code = "import sys, habitat_grader.api; print('tau2' in sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "False"
