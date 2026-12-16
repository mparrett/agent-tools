"""The tools ship as one installable distribution; these keep its edges honest.

Run via `just test`. The installed wheel itself is exercised by `just smoke`,
which builds it, installs it outside the clone and runs every command.
"""

import re
import subprocess
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parent
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
SCRIPTS = PROJECT["project"]["scripts"]


def _tracked() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [p for p in out.split("\0") if p]


def test_bin_has_a_link_for_every_command_and_nothing_else():
    # bin/ is what `just link ~/bin` installs; a command missing here is one the
    # clone's users never get on PATH, and an extra one runs nothing.
    links = {p.name for p in (ROOT / "bin").iterdir() if not p.name.startswith(".")}
    assert links == set(SCRIPTS)
    for name in links:
        assert (ROOT / "bin" / name).readlink() == Path(".run"), name


def test_no_tool_runs_through_a_uv_shebang():
    # The tools run from the project's environment now. A `uv run` shebang left on
    # one would resolve a second, unlocked environment behind the user's back.
    # Skills keep theirs: they are run by path from a skill directory, not installed.
    offenders = []
    for rel in _tracked():
        if rel.startswith("claude-code-skills/"):
            continue
        path = ROOT / rel
        if path.is_symlink() or not path.is_file():
            continue
        try:
            first = path.read_text(encoding="utf-8").split("\n", 1)[0]
        except UnicodeDecodeError:
            continue
        if first.startswith("#!") and "uv run" in first:
            offenders.append(rel)
    assert offenders == []


def test_the_lock_was_resolved_at_the_repo_cutoff():
    # `uv lock --check` passes when only the cutoff moved, so a bump that forgot
    # to relock would leave the lock on the old window with nothing failing.
    cutoff = PROJECT["tool"]["uv"]["exclude-newer"]
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    assert re.search(rf'^exclude-newer = "{re.escape(cutoff)}"$', lock, re.M)


def test_the_wheel_ships_code_not_tests():
    # only-include names exact paths; one that no longer exists (a renamed
    # module) fails the build, and a whole tool directory would ship its tests.
    wheel = PROJECT["tool"]["hatch"]["build"]["targets"]["wheel"]
    for rel in wheel["only-include"]:
        assert (ROOT / rel).exists(), rel
        assert "test" not in Path(rel).name, rel
    assert set(wheel["sources"]) == {rel.split("/", 1)[0] for rel in wheel["only-include"]}
