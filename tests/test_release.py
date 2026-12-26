"""Version numbers and the changelog agree, so a release can be tagged."""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import release_notes  # noqa: E402


def test_version_is_the_same_everywhere():
    manifest = json.loads((ROOT / "custom_components/hcl/manifest.json").read_text())
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert manifest["version"] == project["project"]["version"]
    text = release_notes.notes(manifest["version"])
    assert text
    assert "\n## " not in text
    assert "https://github.com" not in text.splitlines()[-1]  # not the links at the end


def test_unknown_version_fails():
    with pytest.raises(SystemExit, match="no section"):
        release_notes.notes("9.9.9")
