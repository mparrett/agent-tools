"""Transcript stubs: read an archived session through to its zstd archive.

The format is in transcript-archive/FORMAT.md, and the reading code is shared
with claude-ls in transcript-archive/transcript_stubs.py. It is stdlib-only:
zstd is in the stdlib from Python 3.14, and below that a stub
reads as the stub alone, with a warning (unless `zstandard` happens to be
installed).
"""

from __future__ import annotations

from pathlib import Path

import transcript_stubs as _ts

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
