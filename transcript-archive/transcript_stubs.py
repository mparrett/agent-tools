"""Read archived-transcript stubs through to their zstd archives.

The one implementation of FORMAT.md's reading rules, shared by claude-ls (and
claude-graph and workstream through it), claude-reel and usage-viz, so a format
change is one edit. Stdlib only, because claude-reel takes no dependencies: zstd
comes from the 3.14+ stdlib, else the `zstandard` package if it is installed.

Consumers load this file by path with importlib, from the agent-tools checkout
they run in: it lives in another tool's directory, and none of them is installed
as a package. $TRANSCRIPT_STUBS_PATH overrides where they look.
"""

from __future__ import annotations

import functools
import hashlib
import io
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Iterator, List, Optional

KEY = "transcriptArchive"
# FORMAT.md: the marker is the first or second record carrying a uuid, within
# the first 4 MiB. Stopping at the second uuid keeps the scan of an ordinary
# transcript to its first few records.
SCAN_BYTES = 4 << 20
_KEY_B = KEY.encode()

# Paths already warned about, so a listing warns once per stub, not per read.
warned: set = set()


def config_dir() -> Path:
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(config).expanduser() if config else Path.home() / ".claude"


def projects_dir() -> Path:
    """The transcript store: $CLAUDE_PROJECTS_DIR, else $CLAUDE_CONFIG_DIR/projects,
    else ~/.claude/projects."""
    override = os.environ.get("CLAUDE_PROJECTS_DIR")
    return Path(override).expanduser() if override else config_dir() / "projects"


def archive_dir() -> Path:
    """Where archives live: $CLAUDE_TRANSCRIPT_ARCHIVE_DIR, else
    $CLAUDE_CONFIG_DIR/transcript-archive, else ~/.claude/transcript-archive."""
    override = os.environ.get("CLAUDE_TRANSCRIPT_ARCHIVE_DIR")
    return Path(override).expanduser() if override else config_dir() / "transcript-archive"


# ---- detection ----


def _top_level(raw) -> Optional[dict]:
    try:
        obj = json.loads(raw)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def marker_from_lines(lines) -> Optional[dict]:
    """The `transcriptArchive` object among a transcript's leading lines, or None.

    The substring tests are only prefilters: a transcript can mention the key in
    prose, so a hit must parse as a record carrying it at top level."""
    uuids = 0
    for raw in lines:
        has_key = (_KEY_B if isinstance(raw, bytes) else KEY) in raw
        has_uuid = (b'"uuid"' if isinstance(raw, bytes) else '"uuid"') in raw
        if not (has_key or has_uuid):
            continue
        obj = _top_level(raw)
        if obj is None:
            continue  # includes a line cut off by the scan limit
        if has_key and isinstance(obj.get(KEY), dict):
            return obj[KEY]
        if "uuid" in obj:
            uuids += 1
            if uuids >= 2:
                return None
    return None


def _head_lines(fh, limit: int) -> Iterator[bytes]:
    seen = 0
    while seen < limit:
        raw = fh.readline(limit - seen)
        if not raw:
            return
        seen += len(raw)
        yield raw


@functools.lru_cache(maxsize=4096)
def _cached_info(path_str: str, _mtime: float, _size: int) -> Optional[dict]:
    try:
        with open(path_str, "rb") as fh:
            return marker_from_lines(_head_lines(fh, SCAN_BYTES))
    except OSError:
        return None


def stub_info(path) -> Optional[dict]:
    """The stub's `transcriptArchive` object, or None for an ordinary transcript.

    Tests the marker, not the file size: a resumed stub keeps growing."""
    p = str(path)
    if p.endswith(".zst"):
        return None
    try:
        st = os.stat(p)
    except OSError:
        return None
    return _cached_info(p, st.st_mtime, st.st_size)


def is_stub(path) -> bool:
    return stub_info(path) is not None


# ---- zstd ----


def zstd_open_binary(path):
    """A binary read stream over a zstd file. RuntimeError when neither the 3.14+
    stdlib module nor the `zstandard` package is importable."""
    try:
        from compression import zstd  # type: ignore[import-not-found]

        return zstd.open(path, "rb")
    except ImportError:
        pass
    try:
        import zstandard  # type: ignore[import-not-found]
    except ImportError as e:
        raise RuntimeError(
            "reading .zst transcripts needs Python 3.14+ or the `zstandard` package"
        ) from e
    fh = open(path, "rb")
    # Buffered, because zstandard's reader can't be iterated by line, and every
    # caller here reads lines.
    return io.BufferedReader(zstandard.ZstdDecompressor().stream_reader(fh, closefd=True))


def zstd_open_text(path, errors: str = "strict"):
    return io.TextIOWrapper(zstd_open_binary(path), encoding="utf-8", errors=errors)


def zstd_available() -> bool:
    try:
        from compression import zstd  # type: ignore[import-not-found]  # noqa: F401

        return True
    except ImportError:
        pass
    try:
        import zstandard  # type: ignore[import-not-found]  # noqa: F401

        return True
    except ImportError:
        return False


def _sha256_of_zst(path: Path) -> Optional[str]:
    h = hashlib.sha256()
    try:
        with zstd_open_binary(path) as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    # A damaged archive raises the zstd library's own error class, not OSError.
    except Exception:
        return None
    return h.hexdigest()


# ---- archive lookup ----

_EPOCH_RE = re.compile(r"\.\d+$")


def resolve_archive(path) -> Optional[Path]:
    """The archive holding a stub's full content, or None if it can't be found.

    `transcriptArchive.path` comes first. If it's gone (the archive dir moved, or
    only a copy restored from elsewhere remains), look where the archive mirrors
    the stub. Several candidates mean re-archives; the one whose content matches
    the recorded sha256 wins, else the exact mirror path, else the newest."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (str(path), st.st_mtime, st.st_size, str(archive_dir()))
    hit = _archive_cache.get(key)
    if hit is None:
        hit = _find_archive(Path(path))
        # Only hits are kept: an archive that is missing now (an unmounted
        # disk, a restore still copying) should be found once it appears.
        if hit is not None:
            if len(_archive_cache) >= 1024:
                _archive_cache.clear()
            _archive_cache[key] = hit
    return hit


# Cached because choosing among re-archives hashes whole archives, and one run
# can read the same stub many times.
_archive_cache: dict = {}


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _find_archive(path: Path) -> Optional[Path]:
    info = stub_info(path)
    if not info:
        return None
    recorded = info.get("path")
    if isinstance(recorded, str) and recorded and Path(recorded).expanduser().is_file():
        return Path(recorded).expanduser()
    try:
        rel = path.resolve().relative_to(projects_dir().resolve())
    except (ValueError, OSError):
        rel = Path(path.parent.name) / path.name  # <project key>/<sid>.jsonl
    folder = archive_dir() / rel.parent
    stem = rel.name.removesuffix(".jsonl")
    exact = folder / f"{rel.name}.zst"
    candidates = [exact] if exact.is_file() else []
    try:
        candidates += sorted(
            (
                p
                for p in folder.glob(f"{stem}.*.jsonl.zst")
                if p != exact and is_archive_name(p.name)
            ),
            key=lambda p: -_mtime(p),
        )
    except OSError:
        pass
    if len(candidates) <= 1:
        return candidates[0] if candidates else None
    want = info.get("sha256")
    if want:
        for cand in candidates:
            if _sha256_of_zst(cand) == want:
                return cand
    return candidates[0]


def is_archive_name(name: str) -> bool:
    """`<stem>.jsonl.zst` or a re-archive's `<stem>.<epoch>.jsonl.zst`; a restore's
    saved `.stub-<epoch>.jsonl` is not an archive."""
    return name.endswith(".jsonl.zst") and ".stub-" not in name


def transcript_for_archive(archive: Path, root: Path, store: Path) -> Optional[Path]:
    """The transcript in `store` that an archive under `root` stands for, if it is
    still there. A restored transcript is back in full, so it maps the same."""
    name = archive.name
    if not is_archive_name(name):
        return None
    stem = _EPOCH_RE.sub("", name[: -len(".jsonl.zst")])
    try:
        rel = archive.parent.relative_to(root)
    except ValueError:
        return None
    target = store / rel / f"{stem}.jsonl"
    return target if target.is_file() else None


# ---- reading through ----


def _is_note(line: str) -> bool:
    obj = _top_level(line)
    return obj is not None and obj.get("type") == "user" and obj.get("isMeta") is True


def _warn(prog: str, path: str, reason: str, only: str = "; reading the stub only") -> None:
    if path in warned:
        return
    warned.add(path)
    print(
        f"{prog}: {Path(path).name} is an archived-transcript stub and {reason}{only}",
        file=sys.stderr,
    )


class TranscriptLines:
    """Context manager and line iterator returned by `open_transcript`."""

    def __init__(self, path: str, errors: str, through_archive: bool, prog: str):
        self._path = path
        self._errors = errors
        self._through = through_archive
        self._prog = prog
        self._handles: List[Any] = []
        # Opened here, not on first iteration, so a missing or unreadable file
        # raises OSError at the call site the way `open()` does.
        if path.endswith(".zst"):
            self._primary = self._open(zstd_open_text, path, errors=errors)
        else:
            self._primary = self._open(open, path, "r", encoding="utf-8", errors=errors)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def close(self) -> None:
        for h in self._handles:
            try:
                h.close()
            except Exception:
                pass
        self._handles.clear()

    def _open(self, opener, *a, **kw):
        fh = opener(*a, **kw)
        self._handles.append(fh)
        return fh

    def __iter__(self) -> Iterator[str]:
        path, stub = self._path, self._primary
        if path.endswith(".zst") or not self._through:
            yield from stub
            return
        info = stub_info(path)
        archive = resolve_archive(path) if info else None
        if info and archive is None:
            _warn(self._prog, path, "its archive was not found")
        arch = None
        if archive is not None:
            try:
                arch = self._open(zstd_open_text, archive, errors=self._errors)
            except (OSError, RuntimeError) as e:
                _warn(self._prog, path, f"its archive could not be read ({e})")
        if arch is None:
            yield from stub
            return
        read = 0
        try:
            for line in arch:
                read += 1
                yield line
        # zstd decodes lazily, so a damaged archive fails here with the zstd
        # library's own error class. Failing before any line, it is as good as
        # missing: read the stub alone. Partway, what was read stays read and
        # the stub's own later records still follow.
        except Exception as e:
            if not read:
                _warn(self._prog, path, f"its archive could not be read ({e})")
                stub.seek(0)
                yield from stub
                return
            _warn(self._prog, path, f"its archive is damaged ({e})", only="")
        # The archive already holds everything up to the marker. The marker and
        # the isMeta note after it exist only in the stub, so they're dropped:
        # what comes out is the original plus whatever was appended since.
        for line in stub:
            if KEY in line and isinstance((_top_level(line) or {}).get(KEY), dict):
                break
        for line in stub:
            if not _is_note(line):
                yield line
            break
        yield from stub


def open_transcript(
    path, errors: str = "strict", through_archive: bool = True, prog: str = "transcript_stubs"
) -> TranscriptLines:
    """Open a transcript for a whole-file line walk: `.jsonl`, `.jsonl.zst`, or a
    stub read through to its archive.

    Use it as `with open_transcript(p) as f: for line in f`. Head-only reads pass
    `through_archive=False`; reads that seek should use `open` on the stub."""
    return TranscriptLines(str(path), errors, through_archive, prog)
