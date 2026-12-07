"""The release version is written once, in app/__init__.py, and everything else reads it from there."""

import re
import tomllib
from pathlib import Path

from app import __version__


def test_version_is_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)


def test_api_reports_the_release_version(client):
    assert client.app.version == __version__
    assert client.get("/openapi.json").json()["info"]["version"] == __version__


def test_pyproject_reads_the_version_from_the_app():
    pyproject = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in pyproject["project"]
    assert pyproject["project"]["dynamic"] == ["version"]
    assert pyproject["tool"]["setuptools"]["dynamic"]["version"] == {"attr": "app.__version__"}
