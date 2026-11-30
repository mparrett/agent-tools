"""Transcript stubs: read an archived session through to its zstd archive.

The format is in transcript-archive/FORMAT.md, and the reading code is shared
with claude-ls in transcript-archive/transcript_stubs.py, loaded here by path
from the same checkout. It is stdlib-only, so claude-reel still takes no
dependencies: zstd is in the stdlib from Python 3.14, and below that a stub
reads as the stub alone, with a warning (unless `zstandard` happens to be
installed).
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path


def _load():
    if "transcript_stubs" in sys.modules:
        return sys.modules["transcript_stubs"]
    env = os.environ.get("TRANSCRIPT_STUBS_PATH")
    # <repo>/claude-reel/claude_reel/archive.py -> <repo>/transcript-archive/
    path = (
        Path(env)
        if env
        else (Path(__file__).resolve().parents[2] / "transcript-archive" / "transcript_stubs.py")
    )
    if not path.is_file():
        raise ImportError(
            f"claude-reel needs {path} from the same agent-tools checkout "
            "(or set TRANSCRIPT_STUBS_PATH)"
        )
    spec = importlib.util.spec_from_file_location("transcript_stubs", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["transcript_stubs"] = mod
    spec.loader.exec_module(mod)
    return mod


_ts = _load()

KEY = _ts.KEY
projects_dir = _ts.projects_dir
archive_dir = _ts.archive_dir
stub_info = _ts.stub_info
_warned = _ts.warned


def iter_text_lines(path: Path):
    """Every line of a transcript, reading a stub through to its archive: the
    archive's lines, then the stub's lines after the marker and its note."""
    with _ts.open_transcript(path, errors="replace", prog="claude-reel") as fh:
        yield from fh
