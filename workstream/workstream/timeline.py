"""`workstream timeline`: workstreams as a self-contained HTML timeline.

The page embeds each workstream's `show --json` payload and draws it in the
browser, so it needs no server and shows the store as it was when written.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path
from typing import Optional

from . import seam

MARKER = "/*__DATA__*/"
# The time axis shared with claude-graph's timeline page. These files are copies of
# claude-graph's canonical ones (`just sync-timeline-kit`); a test fails on drift.
KIT_MARKERS = {"/*__KIT_CSS__*/": "timeline_kit.css", "/*__KIT_JS__*/": "timeline_kit.js"}
# The kit's typefaces (SIL OFL, licenses beside them), copied from claude-graph's
# fonts/ like the kit itself; the kit CSS holds a marker where they are inlined.
FONTS_MARKER = "/*__TK_FONTS__*/"
FONT_FILES = {
    "Atkinson Hyperlegible Next": "atkinson-hyperlegible-next-latin-wght-normal.woff2",
    "Atkinson Hyperlegible Mono": "atkinson-hyperlegible-mono-latin-wght-normal.woff2",
}


def font_faces() -> str:
    """@font-face rules with each font inlined, so the page needs no network or install
    and looks the same on any machine. Glyphs outside the subset fall back per glyph."""
    fonts = resources.files("workstream").joinpath("fonts")
    rules = []
    for family, name in FONT_FILES.items():
        data = base64.b64encode(fonts.joinpath(name).read_bytes()).decode("ascii")
        rules.append(
            f'@font-face {{ font-family: "{family}"; font-weight: 200 800; font-display: swap;'
            f' src: url(data:font/woff2;base64,{data}) format("woff2"); }}'
        )
    return "\n".join(rules)


def default_path() -> Path:
    """Beside the gh cache, as `weft view` writes under `$XDG_CACHE_HOME/weft`."""
    override = os.environ.get("WORKSTREAM_CACHE_DIR")
    if override:
        return Path(override) / "timeline.html"
    xdg = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg) if xdg else Path.home() / ".cache") / "workstream" / "timeline.html"


def backup(path: Path, now: datetime) -> Optional[Path]:
    """Copy `path` aside before it is rewritten, as `<name>.<YYYYmmdd-HHMM>Z.bak`.

    Overwriting is the point of the command, so this never refuses; it only
    makes the overwrite recoverable. A narrower `--since` or workstream list
    rewrites the page with a subset of what it held, so the old page is worth
    keeping as an audit trail, and nothing here prunes the backups.

    Stamped in UTC with the time of the copy, so the hour repeated when clocks
    fall back can't reuse an earlier name. Usually one backup per minute: a rerun
    whose page matches a backup already taken that minute reuses it, and one
    whose page differs (edited, or written by an earlier run) gets seconds added,
    so no overwrite goes unbacked.
    """
    if not path.is_file():
        return None
    now = now.astimezone(timezone.utc)
    data = path.read_bytes()
    minute = now.strftime("%Y%m%d-%H%M")
    stamps = [minute, minute + now.strftime("%S")]
    stamps += [f"{stamps[1]}-{n}" for n in range(2, 100)]
    for stamp in stamps:
        bak = path.with_name(f"{path.name}.{stamp}Z.bak")
        if not bak.exists():
            shutil.copy2(path, bak)
            return bak
        if bak.read_bytes() == data:
            return bak
    raise RuntimeError(f"no free backup name for {path}")


# What the dev panel shows of `weft env`. The actor is left out: it is usually an
# email address, and the page may be passed around.
WEFT_ENV_KEYS = ("version", "store", "log", "events", "bytes", "ns")


def dev_info(weft_env: Optional[dict], home: Optional[str] = None, **counts) -> dict:
    """The page's dev panel data: the weft store the page was read from, plus
    whatever the caller measured (nodes, build seconds, the command, ...). Paths
    under `home` (default: the user's) are written from `~`, so a shared page
    doesn't carry the account name the actor was dropped to keep out."""
    home = (home or str(Path.home())).rstrip("/")

    def tidy(v):
        return v.replace(home + "/", "~/") if isinstance(v, str) and home else v

    out = {k: tidy(v) for k, v in counts.items() if v is not None}
    if weft_env:
        out["weft"] = {k: tidy(weft_env[k]) for k in WEFT_ENV_KEYS if k in weft_env}
    return out


def project_of(session: dict) -> Optional[str]:
    """The name claude-graph gives a session's project: its first canonical repo root's.
    claude-graph derives `repos` from the session's cwds, so a session here with no
    recorded repo falls back to the root containing its cwd, as claude-graph's would.
    The page colors by this name, so the two pages agree on a project's color."""
    root = (session.get("repos") or [None])[0]
    if not root and session.get("cwd"):
        root = seam.canonical_repo_root(session["cwd"])
    return root.rstrip("/").rsplit("/", 1)[-1] if root else None


def render(
    shows: list[dict], generated_at: datetime, start: str = "first", dev: Optional[dict] = None
) -> str:
    """`shows` are `show --json` payloads, in the order the picker lists them. `start`
    is what the page opens on when its URL names nothing: "first" (the newest) or
    "all" (every workstream embedded). `dev` is what the page's dev panel says about
    where its data came from (see `dev_info`)."""
    if start not in ("first", "all"):
        raise ValueError(f"start must be 'first' or 'all', not {start!r}")
    pkg = resources.files("workstream")
    template = pkg.joinpath("timeline.html").read_text()
    # The kit goes in before the data, so a payload that happened to contain a marker
    # cannot have the kit spliced into it.
    for marker, name in KIT_MARKERS.items():
        template = template.replace(marker, pkg.joinpath(name).read_text(), 1)
    template = template.replace(FONTS_MARKER, font_faces(), 1)
    for show in shows:
        for s in show.get("frontier", {}).get("sessions") or []:
            s.setdefault("project", project_of(s))
    bundle = {
        "generated_at": generated_at.isoformat(timespec="seconds"),
        "start": start,
        "workstreams": shows,
        "dev": dev or {},
    }
    # Inside <script>, `</script` ends the element and `<!--` then `<script`
    # stops the real end tag from closing it. With no `<` left, neither can
    # happen; `<` is the same string to JSON.parse.
    payload = json.dumps(bundle, separators=(",", ":"), default=str).replace("<", "\\u003c")
    return template.replace(MARKER, payload, 1)


def extract(html: str) -> dict:
    """The bundle back out of a written page."""
    start = html.index('<script id="data" type="application/json">') + len(
        '<script id="data" type="application/json">'
    )
    return json.loads(html[start : html.index("</script>", start)])
