"""Print the changelog's section for a version, for the release workflow.

Fails if the version is missing there or differs from the manifest's, so a tag
cannot publish something else than it says::

    python tools/release_notes.py v0.3.0
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def notes(version: str) -> str:
    """Return the changelog's text for ``version`` (without the leading v)."""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    pattern = rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|^\[Unreleased\]:|\Z)"
    match = re.search(pattern, text, re.DOTALL | re.MULTILINE)
    if match is None or not match[1].strip():
        raise SystemExit(f"CHANGELOG.md has no section for {version}")
    return match[1].strip()


def main() -> None:
    """Check the tag and print its notes."""
    version = sys.argv[1].removeprefix("v")
    manifest = json.loads((ROOT / "custom_components/hcl/manifest.json").read_text())
    if manifest["version"] != version:
        raise SystemExit(f"The tag says {version}, manifest.json {manifest['version']}")
    print(notes(version))


if __name__ == "__main__":
    main()
