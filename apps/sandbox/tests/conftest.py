"""Shared fixtures. Docker fixtures run only for tests marked `docker`."""

import subprocess

import pytest

from .strategies import TEST_IMAGE


@pytest.fixture(scope="session")
def test_image() -> str:
    """The pinned Python image, pulled once by digest so no scenario pays for the pull."""
    subprocess.run(["docker", "pull", "--quiet", TEST_IMAGE], check=True, capture_output=True)
    return TEST_IMAGE
