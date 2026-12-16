"""The project and every uv script here resolve dependencies as of one date.

Run via `just test`.

The tools run from the project's locked environment, and the skills' scripts
through `uv run --script`; dependencies are ranges in both. Without a cutoff,
each fresh resolve takes whatever is newest on PyPI, so a hijacked release would
run with the user's permissions, several tools from hooks nobody is watching.
`exclude-newer` makes uv ignore anything uploaded after the cutoff. One date for
the whole repo, so a bump is a single deliberate change: `just bump-resolution
<date>`. test_packaging.py checks that the lock was resolved at it.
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
        if path.is_symlink():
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
    targets = _scripts() + _tracked("pyproject.toml")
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
    # The README tells users to keep uv on installed Pythons. A skill script with no
    # floor then runs on whatever uv finds first, and fails partway through on
    # one too old instead of uv refusing up front.
    missing = [str(p.relative_to(ROOT)) for p in _scripts() if "requires-python" not in _block(p)]
    assert missing == []


def test_the_census_is_not_empty():
    # A glob that silently matches nothing would pass both tests above.
    assert ROOT / "pyproject.toml" in _pinned()
    assert len(_scripts()) > 5


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
