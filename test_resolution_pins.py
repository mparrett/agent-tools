#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pytest"]
# [tool.uv]
# exclude-newer = "2026-12-01T00:00:00Z"
# ///
"""Every uv script and package here resolves its dependencies as of one date.

Run via `uv run test_resolution_pins.py` (or `just test`).

The scripts run through `uv run --script`, several of them from hooks nobody is
watching, and their dependencies are ranges. Without a cutoff, each fresh
resolve takes whatever is newest on PyPI, so a hijacked release would run with
the user's permissions on the next session start. `exclude-newer` makes uv
ignore anything uploaded after the cutoff. One date for the whole repo, so a
bump is a single deliberate change: `just bump-resolution <date>`.
"""

import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
PIN = re.compile(r'^(?:# )?exclude-newer = "([^"]+)"$', re.M)


def _tracked(*patterns: str) -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", *patterns],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [ROOT / p for p in out.split("\0") if p]


def _scripts() -> list[Path]:
    """Tracked text files that open an inline `# /// script` block."""
    found = []
    for path in _tracked():
        if path.is_symlink():  # bin/ links to the scripts; count each script once
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue
        if re.search(r"^# /// script$", text, re.M):
            found.append(path)
    return found


def _block(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if path.name == "pyproject.toml":
        return text
    return re.search(r"^# /// script\n(.*?)^# ///$", text, re.S | re.M).group(1)


def _pinned() -> dict[Path, list[str]]:
    targets = _scripts() + _tracked("pyproject.toml", "*/pyproject.toml")
    return {p: PIN.findall(_block(p)) for p in targets}


def test_every_script_and_package_carries_a_cutoff():
    missing = [str(p.relative_to(ROOT)) for p, dates in _pinned().items() if len(dates) != 1]
    assert missing == []


def test_one_cutoff_for_the_whole_repo():
    dates = {d for found in _pinned().values() for d in found}
    assert len(dates) == 1, dates
    # uv refuses script metadata whose cutoff doesn't parse, which would stop
    # every script, hooks included; agreeing on a bad date is no comfort.
    datetime.fromisoformat(dates.pop().replace("Z", "+00:00"))


def test_every_script_declares_the_python_it_needs():
    # The README tells users to keep uv on installed Pythons. A script with no
    # floor then runs on whatever uv finds first, and fails partway through on
    # one too old instead of uv refusing up front.
    missing = [str(p.relative_to(ROOT)) for p in _scripts() if "requires-python" not in _block(p)]
    assert missing == []


def test_the_census_is_not_empty():
    # A glob that silently matches nothing would pass both tests above.
    assert len(_scripts()) > 10


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
