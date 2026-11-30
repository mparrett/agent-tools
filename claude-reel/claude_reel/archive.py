"""Transcript stubs: read an archived session through to its zstd archive.

A local tool may replace a large or old transcript with a small stub at the same
path. The stub keeps the original head, then a record whose top-level
`transcriptArchive` object points at a zstd copy of the original, then an isMeta
note. A session resumed afterwards appends below that.

claude-ls reads stubs through the same way (`open_transcript`). This is a
stdlib-only copy, because claude-reel takes no dependencies: zstd is in the stdlib
from Python 3.14, and below that a stub reads as the stub alone, with a warning.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
from pathlib import Path

KEY = "transcriptArchive"
_SCAN_BYTES = 64 * 1024
_warned: set = set()


def projects_dir() -> Path:
    """$CLAUDE_PROJECTS_DIR, else $CLAUDE_CONFIG_DIR/projects, else ~/.claude/projects."""
    if os.environ.get("CLAUDE_PROJECTS_DIR"):
        return Path(os.environ["CLAUDE_PROJECTS_DIR"]).expanduser()
    return _config_dir() / "projects"


def archive_dir() -> Path:
    """$CLAUDE_TRANSCRIPT_ARCHIVE_DIR, else $CLAUDE_CONFIG_DIR/transcript-archive,
    else ~/.claude/transcript-archive."""
    if os.environ.get("CLAUDE_TRANSCRIPT_ARCHIVE_DIR"):
        return Path(os.environ["CLAUDE_TRANSCRIPT_ARCHIVE_DIR"]).expanduser()
    return _config_dir() / "transcript-archive"


def _config_dir() -> Path:
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(config).expanduser() if config else Path.home() / ".claude"


def _is_marker(raw) -> bool:
    try:
        obj = json.loads(raw)
    except ValueError:
        return False
    return isinstance(obj, dict) and isinstance(obj.get(KEY), dict)


def stub_info(path: Path) -> dict | None:
    """The `transcriptArchive` object if `path` is a stub, else None. Tests the key
    in a leading record, not a substring or the file size (a resumed stub grows)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(_SCAN_BYTES)
    except OSError:
        return None
    if KEY.encode() not in head:
        return None
    for raw in head.split(b"\n"):
        if KEY.encode() in raw and _is_marker(raw):
            return json.loads(raw)[KEY]
    return None


def _archive_for(path: Path, info: dict) -> Path | None:
    recorded = info.get("path")
    if isinstance(recorded, str) and Path(recorded).expanduser().is_file():
        return Path(recorded).expanduser()
    # The archive mirrors the store: <archive dir>/<key>/<sid>.jsonl.zst.
    try:
        rel = path.resolve().relative_to(projects_dir().resolve())
    except (ValueError, OSError):
        rel = Path(path.parent.name) / path.name
    # A re-archive leaves <sid>.<epoch>.jsonl.zst beside the first; the one whose
    # content matches the recorded sha256 is the stub's, else the newest.
    folder = archive_dir() / rel.parent
    stem = rel.name.removesuffix(".jsonl")
    exact = folder / f"{rel.name}.zst"
    try:
        others = sorted(folder.glob(f"{stem}.*.jsonl.zst"), key=lambda p: -p.stat().st_mtime)
    except OSError:
        others = []
    candidates = ([exact] if exact.is_file() else []) + [p for p in others if p != exact]
    if len(candidates) > 1 and info.get("sha256"):
        for cand in candidates:
            if _sha256_of_zst(cand) == info["sha256"]:
                return cand
        return others[0] if others else candidates[0]
    return candidates[0] if candidates else None


def _sha256_of_zst(path: Path) -> str | None:
    try:
        from compression import zstd  # type: ignore[import-not-found]

        h = hashlib.sha256()
        with zstd.open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except (ImportError, OSError, ValueError):
        return None


def _warn(path: Path, reason: str) -> None:
    if str(path) not in _warned:
        _warned.add(str(path))
        print(
            f"claude-reel: {path.name} is an archived-transcript stub; {reason}; "
            "showing the stub only",
            file=sys.stderr,
        )


def iter_text_lines(path: Path):
    """Every line of a transcript, reading a stub through to its archive: the
    archive's lines, then the stub's lines after the marker and its note."""
    path = Path(path)
    info = stub_info(path)
    archive = _archive_for(path, info) if info else None
    if info and archive is None:
        _warn(path, "its archive was not found")
    opened = None
    if archive is not None:
        try:
            from compression import zstd  # type: ignore[import-not-found]

            opened = io.TextIOWrapper(zstd.open(archive, "rb"), encoding="utf-8", errors="replace")
        except ImportError:
            _warn(path, "reading its archive needs Python 3.14+")
        except OSError as e:
            _warn(path, f"its archive could not be read ({e})")
    with open(path, "r", encoding="utf-8", errors="replace") as stub:
        if opened is None:
            yield from stub
            return
        with opened:
            yield from opened
        for line in stub:
            if KEY in line and _is_marker(line):
                break
        for line in stub:
            try:
                note = json.loads(line)
            except ValueError:
                note = None
            # The note after the marker exists only in the stub; it isn't part of
            # the conversation.
            if not (
                isinstance(note, dict) and note.get("type") == "user" and note.get("isMeta") is True
            ):
                yield line
            break
        yield from stub
