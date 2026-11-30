#!/usr/bin/env python3
"""Archive oversized Claude Code transcripts, leaving a small stub in place.

  transcript-archive [--min-size 100M] [--idle-days 7] [--limit N] [SID...]
                                 dry run: list candidates and the space saved
  transcript-archive --older-than [auto|DAYS]
                                 age mode: every transcript not modified in
                                 DAYS, any size (--min-size still applies if
                                 given); auto, the default, stays ahead of
                                 Claude Code's cleanupPeriodDays
  transcript-archive --apply ... archive them
  transcript-archive restore SID put the original back, byte for byte
  transcript-archive list        what is archived (from the manifest)
  transcript-archive restamp [--apply]
                                 date older stubs' own records by the
                                 original's last message, not archive time

Why: tools that read whole transcripts (title lookups, search, usage tallies)
slow to a crawl once a store holds transcripts of a hundred MB or more, and
dozens of live sessions doing that at once can saturate a machine. Separately,
Claude Code deletes transcripts older than cleanupPeriodDays. Archiving fixes
both, and the originals are kept, not deleted:

- the original is zstd-compressed to ARCHIVE/<same relative path>.zst and
  its sha256 verified by decompressing before the original is touched;
- the original path gets a stub with the same mtime, so session counts,
  dates and titles in reports don't change: the head records up to the first
  prompt, the last record of each session-metadata type (titles, last prompt,
  PR links, agent name...), then two records Claude Code already writes:
  a `system`/`informational` notice for people and tools, carrying the
  archive details in `transcriptArchive`, and an `isMeta` user record so a
  resumed session's model knows the history was archived. Nothing fakes model
  output or a tool call: an orphan tool_result is an API 400 on resume, and a
  fake assistant turn would show up in usage tallies.

Subagent transcripts (<project>/<sid>/subagents/agent-*.jsonl) are handled
the same way and named by their file stem (agent-...). The age mode exists
for the cleanup: the archive dir is outside its reach. `--older-than auto` reads that setting from
$CLAUDE_CONFIG_DIR/settings.json (30, Claude Code's default, when it is
absent) and archives 15 days or 20% ahead of it, whichever is more.

Transcripts are read from $CLAUDE_PROJECTS_DIR, else $CLAUDE_CONFIG_DIR/projects
(Claude Code's own variable, else ~/.claude), and archived to
$CLAUDE_TRANSCRIPT_ARCHIVE_DIR, else $CLAUDE_CONFIG_DIR/transcript-archive.
The readers in this repo honour the same names. The archive path recorded in a
stub is always absolute. The format is specified in FORMAT.md beside this file.
"""

import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid as uuidlib


def _load_transcript_stubs():
    """transcript_stubs.py beside this file: the directory names and stub
    detection the readers use, so archiver and readers agree on both. Found by
    following this file's symlinks, so a bin/ link or an absolute path works."""
    import importlib.util

    here = os.path.dirname(os.path.realpath(__file__))
    path = os.environ.get("TRANSCRIPT_STUBS_PATH") or os.path.join(here, "transcript_stubs.py")
    if not os.path.isfile(path):
        raise SystemExit(f"transcript-archive needs {path} from the same checkout")
    spec = importlib.util.spec_from_file_location("transcript_stubs", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("transcript_stubs", mod)
    spec.loader.exec_module(mod)
    return mod


_ts = _load_transcript_stubs()
CONFIG = str(_ts.config_dir())
PROJECTS = str(_ts.projects_dir())
ARCHIVE = str(_ts.archive_dir())

# uuid-less records that only matter as their latest value. Bulk records
# (api-request*, file-history-*, queue-operation, atis-latch) are dropped.
META_LAST = {
    "custom-title",
    "ai-title",
    "last-prompt",
    "agent-name",
    "agent-color",
    "agent-setting",
    "mode",
    "permission-mode",
    "session-owner",
    "relocated",
    "continued-in",
    "derived-from",
    "worktree-state",
    "cost-state",
    "tools-used",
}
META_ALL = {"pr-link"}  # Claude Code rewrites these every turn; keep the latest per PR
MAX_KEPT_LINE = 64 * 1024
# Head records are collected until the first prompt, and a transcript with no
# text-only prompt would otherwise put every small uuid-less record in the stub.
# The cap keeps the marker well inside the window readers scan (FORMAT.md).
MAX_HEAD_BYTES = 1 << 20


def parse_size(s):
    mult = {"K": 1 << 10, "M": 1 << 20, "G": 1 << 30}
    s = s.strip().upper()
    return int(float(s[:-1]) * mult[s[-1]]) if s[-1] in mult else int(s)


MAX_AGE_DAYS = 3650


def parse_days(s):
    s = s.strip().lower()
    if s == "auto":
        return s
    days = float(s.removesuffix("d"))
    # A bare --older-than takes the next word as its value, so a session id
    # typed after it (all digits, say) lands here.
    if not 0 < days <= MAX_AGE_DAYS:
        raise argparse.ArgumentTypeError(
            f"{s!r} is not an age in days (a session id? put ids before "
            "--older-than, or pass --older-than auto)"
        )
    return days


CLAUDE_DEFAULT_CLEANUP_DAYS = 30
# Claude Code also takes cleanupPeriodDays from these, and they override the
# user's own settings.
MANAGED_SETTINGS = [
    "/Library/Application Support/ClaudeCode/managed-settings.json",
    "/etc/claude-code/managed-settings.json",
]


def cleanup_period_days(config):
    """The shortest cleanupPeriodDays any settings source gives, and its source.

    The shortest is the safe answer whichever source wins in Claude Code:
    archiving early loses nothing, archiving late loses transcripts. A file
    that can't be read counts as Claude Code's default."""
    sources = [
        os.path.join(config, "settings.json"),
        os.path.join(config, "settings.local.json"),
        *MANAGED_SETTINGS,
    ]
    found = []
    for path in sources:
        try:
            with open(path) as f:
                data = json.load(f)
            days = data.get("cleanupPeriodDays") if isinstance(data, dict) else None
            if days is not None:
                found.append((float(days), path))
        except FileNotFoundError:
            continue
        except (OSError, ValueError, TypeError) as e:
            print(
                f"warning: can't read cleanupPeriodDays from {path} ({e}); "
                "counting it as Claude Code's default",
                file=sys.stderr,
            )
            found.append((CLAUDE_DEFAULT_CLEANUP_DAYS, f"{path}, unreadable"))
    if not found:
        return CLAUDE_DEFAULT_CLEANUP_DAYS, "Claude Code's default"
    return min(found)


def auto_older_than(config):
    """Days that keep the age mode ahead of the cleanup: 15 days or 20% early,
    whichever is more, but never under half the period."""
    days, source = cleanup_period_days(config)
    if days <= 0:
        raise SystemExit(
            f"cleanupPeriodDays is {days:g} ({source}); there is no safe age to archive at"
        )
    older = max(days - max(15, days * 0.2), days / 2)
    return older, f"cleanupPeriodDays {days:g} ({source}), archiving at {older:g}d"


def transcript_paths(projects, prefix="*"):
    """Top-level session transcripts and their subagents' transcripts."""
    return glob.glob(os.path.join(projects, "*", prefix + ".jsonl")) + glob.glob(
        os.path.join(projects, "*", "*", "subagents", prefix + ".jsonl")
    )


def session_of(path):
    """The session a transcript belongs to: its own id, or its parent's for a subagent."""
    d = os.path.dirname(path)
    if os.path.basename(d) == "subagents":
        return os.path.basename(os.path.dirname(d))
    return os.path.basename(path)[:-6]


def label(projects, path):
    project, rest = os.path.relpath(path, projects).split(os.sep, 1)
    if os.sep in rest:  # <sid>/subagents/agent-x.jsonl
        return f"{project[:40]}  {rest.split(os.sep)[0][:8]}/subagent"
    return project[:60]


def human(n):
    for unit in ("B", "K", "M", "G"):
        if n < 1024 or unit == "G":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024


def now_iso():
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def is_stub(path):
    """True when one of the leading records carries a top-level transcriptArchive.

    The notice sits right after the head records and first prompt, so the
    leading records settle it however long a resumed stub has grown. A bare
    substring test would misfire on a transcript that merely discusses this
    tool. The rule is the readers' own (transcript_stubs.py)."""
    return _ts.is_stub(path)


def process_commands():
    """Every running command line, to spot a session id that is still live.

    Our own ancestry is left out: the shell that ran us has the session ids
    we were given on its command line."""
    out = subprocess.run(
        ["ps", "-Ao", "pid=,ppid=,command="],
        check=False,
        capture_output=True,
        text=True,
    ).stdout
    procs = {}
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            procs[parts[0]] = (parts[1], parts[2])
    mine, pid = set(), str(os.getpid())
    while pid in procs and pid not in mine:
        mine.add(pid)
        pid = procs[pid][0]
    return "\n".join(cmd for p, (_, cmd) in procs.items() if p not in mine)


def candidates(projects, min_size, idle_days, sids, older_than=None):
    now = time.time()
    cutoff = now - idle_days * 86400
    ps = process_commands()
    found = []
    for path in transcript_paths(projects):
        sid = os.path.basename(path)[:-6]
        if sids and not any(x.startswith(s) for s in sids for x in (sid, session_of(path))):
            continue
        st = os.stat(path)
        if st.st_size < min_size:
            continue
        if older_than is not None and st.st_mtime > now - older_than * 86400:
            continue
        reason = None
        if st.st_mtime > cutoff:
            reason = f"modified {(now - st.st_mtime) / 86400:.1f}d ago"
        elif session_of(path) in ps:
            reason = "a live process names this session"
        found.append((path, sid, st, reason))
    return sorted(found, key=lambda c: -c[2].st_size)


def is_prompt(rec):
    if rec.get("type") != "user" or rec.get("isMeta") or "uuid" not in rec:
        return False
    content = (rec.get("message") or {}).get("content")
    if isinstance(content, str):
        return True
    return isinstance(content, list) and all(b.get("type") == "text" for b in content)


class MessageTimes:
    """First and last message times, the ones readers date a session by.
    isMeta records are injected context, not conversation."""

    def __init__(self):
        self.first = self.last = None

    def see(self, rec):
        if (
            rec.get("type") in ("user", "assistant")
            and not rec.get("isMeta")
            and "timestamp" in rec
        ):
            self.first = self.first or rec["timestamp"]
            self.last = rec["timestamp"]

    def fields(self):
        if not self.last:
            return {}
        return {"firstMessageAt": self.first, "lastMessageAt": self.last}


def stub_time(info):
    """The timestamp the stub's own records carry. Readers date a session by
    its last record, so archivedAt here would make every archived session look
    active on the day it was archived; archivedAt stays inside the info."""
    if info.get("lastMessageAt"):
        return info["lastMessageAt"]
    if "origMtime" in info:
        return (
            dt.datetime.fromtimestamp(info["origMtime"], dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[
                :-3
            ]
            + "Z"
        )
    return info["archivedAt"]


def scan(path):
    """One streaming pass: sha256, line count, head records, metadata, and
    the first and last message times."""
    h = hashlib.sha256()
    lines = 0
    head, prompt = [], None
    head_bytes = 0
    last, every = {}, {}
    times = MessageTimes()

    def keep_meta(rec):
        t = rec.get("type")
        if t in META_LAST and "uuid" not in rec:
            last[t] = rec
        elif t in META_ALL:
            every[rec.get("prUrl") or rec.get("prNumber")] = rec
        else:
            return False
        return True

    with open(path, "rb") as f:
        for raw in f:
            h.update(raw)
            lines += 1
            # Every line is parsed, for the message times: an assistant
            # record puts "message" before "type", so a byte match would hit
            # nested keys. That costs seconds on a transcript of a few hundred
            # MB, small next to the zstd pass.
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            times.see(rec)
            if len(raw) > MAX_KEPT_LINE:
                continue
            if keep_meta(rec) or prompt is not None:
                continue
            if is_prompt(rec):
                prompt = rec
            elif "uuid" not in rec and head_bytes + len(raw) <= MAX_HEAD_BYTES:
                head.append(rec)
                head_bytes += len(raw)
    return (
        h.hexdigest(),
        lines,
        head,
        prompt,
        last,
        list(every.values()),
        times.fields(),
    )


def build_stub(sid, info, head, prompt, last, prlinks):
    # A subagent's records are sidechains carrying its agentId; the stub's
    # own records follow suit.
    base = {"isSidechain": False}
    base.update(
        (k, prompt[k])
        for k in (
            "sessionId",
            "agentId",
            "isSidechain",
            "cwd",
            "version",
            "gitBranch",
            "userType",
            "entrypoint",
        )
        if prompt and k in prompt
    )
    base.setdefault("sessionId", sid)
    out = list(head)
    parent = None
    if prompt:
        prompt = dict(prompt, parentUuid=None)
        out.append(prompt)
        parent = prompt["uuid"]
    when = info["archivedAt"][:10]
    note = (
        f"Transcript archived {when}: {human(info['origBytes'])}, "
        f"{info['origLines']} records, moved to {info['path']} "
        f"(restore: transcript-archive restore {sid[:8]})"
    )
    sys_uuid, meta_uuid = str(uuidlib.uuid4()), str(uuidlib.uuid4())
    out.append(
        dict(
            base,
            parentUuid=parent,
            type="system",
            subtype="informational",
            content=note,
            isMeta=False,
            level="notice",
            timestamp=stub_time(info),
            uuid=sys_uuid,
            transcriptArchive=info,
        )
    )
    out.append(
        dict(
            base,
            parentUuid=sys_uuid,
            type="user",
            isMeta=True,
            timestamp=stub_time(info),
            uuid=meta_uuid,
            message={
                "role": "user",
                "content": "<system-reminder>This session's earlier history was archived "
                f"to keep transcripts small: {note}. Only its first prompt "
                "is kept here.</system-reminder>",
            },
        )
    )
    for t, rec in last.items():
        if t == "last-prompt" and "leafUuid" in rec:
            # The old leaf no longer exists; resume must land on the stub's end.
            rec = dict(rec, leafUuid=meta_uuid)
        out.append(rec)
    out.extend(prlinks)
    return "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in out)


def sha_of_zst(path):
    h = hashlib.sha256()
    p = subprocess.Popen(["zstd", "-dcq", path], stdout=subprocess.PIPE)
    for chunk in iter(lambda: p.stdout.read(1 << 20), b""):
        h.update(chunk)
    if p.wait() != 0:
        raise RuntimeError(f"zstd -d failed on {path}")
    return h.hexdigest()


def manifest_add(archive, rec):
    os.makedirs(archive, exist_ok=True)
    with open(os.path.join(archive, "manifest.jsonl"), "a") as f:
        f.write(json.dumps(rec) + "\n")


def archive_one(path, sid, st, archive, level, projects):
    # Mirror the transcript's place under projects/, so subagents land under
    # <project>/<sid>/subagents/ as they do in Claude Code's own tree.
    rel = os.path.relpath(path, projects)[: -len(".jsonl")]
    # Readers follow the stub's path from any cwd, so it must be absolute.
    archive = os.path.abspath(os.path.expanduser(archive))
    dest = os.path.join(archive, rel + ".jsonl.zst")
    if os.path.exists(dest):
        # Archived before and since restored: restore keeps the old archive,
        # so the new one gets its own name rather than replacing it.
        dest = os.path.join(archive, f"{rel}.{int(time.time())}.jsonl.zst")
    sha, lines, head, prompt, last, prlinks, times = scan(path)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    subprocess.run(["zstd", "-q", f"-{level}", "-T2", "-f", path, "-o", tmp], check=True)
    if sha_of_zst(tmp) != sha:
        os.unlink(tmp)
        raise RuntimeError(f"{sid}: archive does not match the original; nothing changed")
    os.replace(tmp, dest)
    info = {
        "path": dest,
        "origBytes": st.st_size,
        "origLines": lines,
        "sha256": sha,
        "origMtime": st.st_mtime,
        "archivedAt": now_iso(),
        "archivedBytes": os.path.getsize(dest),
        **times,
    }
    stub = build_stub(sid, info, head, prompt, last, prlinks)
    now = os.stat(path)
    if (now.st_size, now.st_mtime) != (st.st_size, st.st_mtime):
        raise RuntimeError(
            f"{sid}: transcript changed while archiving; original left in place, "
            f"archive at {dest} is stale, delete it before retrying"
        )
    stub_tmp = path + ".stub"
    with open(stub_tmp, "w") as f:
        f.write(stub)
    os.utime(stub_tmp, (st.st_atime, st.st_mtime))
    os.replace(stub_tmp, path)
    manifest_add(archive, dict(action="archive", sid=sid, transcript=path, **info))
    return info


def read_stub(path):
    with open(path) as f:
        recs = [json.loads(line) for line in f if line.strip()]
    for i, r in enumerate(recs):
        if "transcriptArchive" in r:
            return recs, i
    raise RuntimeError(f"{path} is not a transcript-archive stub")


def archive_times(zst):
    """first/lastMessageAt of an archived original, read from its .zst."""
    times = MessageTimes()
    p = subprocess.Popen(["zstd", "-dcq", zst], stdout=subprocess.PIPE)
    for raw in p.stdout:
        try:
            times.see(json.loads(raw))
        except ValueError:
            continue
    if p.wait() != 0:
        raise RuntimeError(f"zstd -d failed on {zst}")
    return times.fields()


def restamp(projects, apply):
    """Give stubs written by earlier versions the timestamps new ones get: the
    original's last message time rather than the archive time.

    Only the notice and the isMeta note change: their `timestamp`, and the
    notice's transcriptArchive gains first/lastMessageAt (read from the
    archive) when it lacks them. Every other line is kept byte for byte, and
    the stub keeps its mtime."""
    ps = process_commands()
    todo = live = 0
    for path in transcript_paths(projects):
        if not is_stub(path):
            continue
        # A live session may be appending; leave its stub alone.
        if session_of(path) in ps:
            live += 1
            continue
        # The stat comes before the read, so any append after it shows up as
        # a change below and the rewrite is abandoned rather than losing it.
        st = os.stat(path)
        with open(path, "rb") as f:
            raws = f.readlines()
        try:
            recs = [json.loads(r) for r in raws]
            i = next(n for n, r in enumerate(recs) if "transcriptArchive" in r)
        except (ValueError, StopIteration):
            print(f"skip {path}: unparseable line", file=sys.stderr)
            continue
        info = dict(recs[i]["transcriptArchive"])
        if "lastMessageAt" not in info and os.path.exists(info["path"]):
            info.update(archive_times(info["path"]))
        want = stub_time(info)
        if (
            recs[i]["timestamp"] == want
            and recs[i + 1]["timestamp"] == want
            and info == recs[i]["transcriptArchive"]
        ):
            continue
        todo += 1
        print(f"{stem(path)[:14]:14}  {recs[i]['timestamp'][:16]} -> {want[:16]}")
        if not apply:
            continue
        raws[i] = dumps_line(dict(recs[i], timestamp=want, transcriptArchive=info))
        raws[i + 1] = dumps_line(dict(recs[i + 1], timestamp=want))
        tmp = path + ".stub"
        with open(tmp, "wb") as f:
            f.writelines(raws)
        now = os.stat(path)
        if (now.st_size, now.st_mtime) != (st.st_size, st.st_mtime):
            os.unlink(tmp)
            print(f"skip {path}: changed while restamping", file=sys.stderr)
            continue
        os.utime(tmp, (st.st_atime, st.st_mtime))
        os.replace(tmp, path)
    print(
        f"\n{todo} stubs to restamp"
        f"{f', {live} skipped while their session is live' if live else ''}"
        f"{'' if apply else '  (dry run; --apply to rewrite)'}"
    )


def dumps_line(rec):
    return (json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def stem(path):
    return os.path.basename(path)[: -len(".jsonl")]


def matches(path, sid):
    """A session id prefix names the session and its subagents; agent-... names one subagent."""
    return stem(path).startswith(sid) or session_of(path).startswith(sid)


def manifest_latest(archive):
    """The latest manifest record for each transcript path."""
    m = os.path.join(archive, "manifest.jsonl")
    state = {}
    if os.path.exists(m):
        with open(m) as f:
            for line in f:
                r = json.loads(line)
                state[r["transcript"]] = r
    return state


# Restore keeps the original mtime so session dates don't move, but not when
# it is old enough that the cleanup would delete the restored file or the
# daily age-mode run would archive it again: past 30 days, or half the auto
# age where the cleanup period is short.
KEEP_MTIME_DAYS = 30


def restore_keep_days():
    """Restore must work whatever the settings say, so an unusable period
    (0, say) falls back to KEEP_MTIME_DAYS rather than failing mid-restore."""
    try:
        return min(KEEP_MTIME_DAYS, auto_older_than(CONFIG)[0] / 2)
    except SystemExit:
        return KEEP_MTIME_DAYS


def restored_mtime(orig_mtime, keep):
    if orig_mtime < time.time() - keep * 86400:
        return time.time()
    return orig_mtime


def unpack_verified(info, tmp):
    subprocess.run(["zstd", "-dqf", info["path"], "-o", tmp], check=True)
    h = hashlib.sha256()
    with open(tmp, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != info["sha256"]:
        os.unlink(tmp)
        raise SystemExit(f"{info['path']} fails its sha256; nothing restored")


def restore(projects, archive, sid):
    stubs = [p for p in transcript_paths(projects) if matches(p, sid) and is_stub(p)]
    # Stubs keep the original mtime, so Claude Code's cleanup deletes them in
    # time; the manifest still knows the archive and where the file belongs.
    gone = [
        r
        for p, r in manifest_latest(archive).items()
        if r["action"] == "archive" and matches(p, sid) and not os.path.exists(p)
    ]
    sessions = {session_of(p) for p in stubs} | {session_of(r["transcript"]) for r in gone}
    if len(sessions) != 1:
        raise SystemExit(
            f"expected one session matching {sid}, found {len(sessions)}: {sorted(sessions)}"
        )
    # A live session may be appending to its stub, and the restore would
    # overwrite whatever it wrote while the archive was unpacking.
    (only,) = sessions
    if only in process_commands():
        raise SystemExit(f"a live process names session {only}; stop it before restoring")
    keep = restore_keep_days()
    for p in stubs:
        restore_stub(archive, p, keep)
    for r in gone:
        restore_gone(archive, r, keep)


def restore_gone(archive, r, keep):
    path = r["transcript"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".restore"
    unpack_verified(r, tmp)
    mtime = restored_mtime(r["origMtime"], keep)
    os.utime(tmp, (mtime, mtime))
    os.replace(tmp, path)
    manifest_add(
        archive,
        {
            "action": "restore",
            "sid": r["sid"],
            "transcript": path,
            "restoredAt": now_iso(),
            "carriedOver": 0,
        },
    )
    print(f"restored {path} from the manifest (its stub was gone)")


def new_metadata(tail_meta, original, note_uuid):
    """Metadata records written to the stub after archiving, such as a rename.

    The stub's own metadata records are copies of the original's, except
    last-prompt, which build_stub pointed at the note."""
    have = set()
    with open(original, "rb") as f:
        for raw in f:
            if b'"uuid"' in raw:
                continue
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("type") in META_LAST | META_ALL:
                have.add(json.dumps(rec, sort_keys=True))
    return [
        r
        for r in tail_meta
        if json.dumps(r, sort_keys=True) not in have
        and not (r.get("type") == "last-prompt" and r.get("leafUuid") == note_uuid)
    ]


def restore_stub(archive, path, keep):
    # The stat comes before the read, so anything appended after it shows up
    # as a change below and the restore stops rather than losing it.
    st = os.stat(path)
    recs, i = read_stub(path)
    info = recs[i]["transcriptArchive"]
    # Records appended after the stub's own (a session resumed after archiving)
    # are carried over, starting from the notice so their parent chain holds.
    tail_meta = [r for r in recs[i + 2 :] if "uuid" not in r]
    later = [r for r in recs[i + 2 :] if "uuid" in r]
    tmp = path + ".restore"
    unpack_verified(info, tmp)
    # With no new turns, only metadata added since (a rename, say) is kept.
    added = [] if later else new_metadata(tail_meta, tmp, recs[i + 1].get("uuid"))
    if later or added:
        backup = info["path"].replace(".jsonl.zst", f".stub-{int(time.time())}.jsonl")
        shutil.copy2(path, backup)
        carry = recs[i : i + 2] + later + tail_meta if later else added
        with open(tmp, "a") as f:
            f.writelines(
                json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in carry
            )
        print(
            f"carried over {len(later) or len(added)} records added after archiving; "
            f"stub saved to {backup}"
        )
    else:
        os.utime(tmp, (st.st_atime, restored_mtime(info["origMtime"], keep)))
    now = os.stat(path)
    if (now.st_size, now.st_mtime) != (st.st_size, st.st_mtime):
        os.unlink(tmp)
        raise SystemExit(f"{path} changed while restoring; nothing restored, try again")
    os.replace(tmp, path)
    manifest_add(
        archive,
        {
            "action": "restore",
            "sid": stem(path),
            "transcript": path,
            "restoredAt": now_iso(),
            "carriedOver": len(later) + len(added),
        },
    )
    print(f"restored {path} ({human(os.path.getsize(path))}); archive kept at {info['path']}")


def cmd_list(archive):
    m = os.path.join(archive, "manifest.jsonl")
    if not os.path.exists(m):
        print("nothing archived")
        return
    state = {}
    with open(m) as f:
        for line in f:
            r = json.loads(line)
            state[r["sid"]] = r
    for sid, r in state.items():
        if r["action"] == "archive":
            print(
                f"{sid[:8]}  {human(r['origBytes']):>7} -> {human(r['archivedBytes']):>6}  "
                f"{r['archivedAt'][:10]}  {r['transcript']}"
            )
        else:
            print(f"{sid[:8]}  restored {r['restoredAt'][:10]}  {r['transcript']}")


def main(argv):
    if argv[:1] == ["restore"]:
        ap = argparse.ArgumentParser(prog="transcript-archive restore")
        ap.add_argument("sid")
        ap.add_argument("--projects-dir", default=PROJECTS)
        ap.add_argument("--archive-dir", default=ARCHIVE)
        a = ap.parse_args(argv[1:])
        return restore(a.projects_dir, a.archive_dir, a.sid)
    if argv[:1] == ["restamp"]:
        ap = argparse.ArgumentParser(prog="transcript-archive restamp")
        ap.add_argument("--apply", action="store_true")
        ap.add_argument("--projects-dir", default=PROJECTS)
        a = ap.parse_args(argv[1:])
        return restamp(a.projects_dir, a.apply)
    if argv[:1] == ["list"]:
        ap = argparse.ArgumentParser(prog="transcript-archive list")
        ap.add_argument("--archive-dir", default=ARCHIVE)
        return cmd_list(ap.parse_args(argv[1:]).archive_dir)

    ap = argparse.ArgumentParser(prog="transcript-archive", description=__doc__.split("\n")[0])
    ap.add_argument("sids", nargs="*", help="only these sessions (id prefixes)")
    ap.add_argument("--min-size", help="default 100M, or none with --older-than")
    ap.add_argument("--idle-days", type=float, default=7)
    ap.add_argument(
        "--older-than",
        type=parse_days,
        nargs="?",
        const="auto",
        metavar="auto|DAYS",
        help="only transcripts not modified in DAYS (e.g. 75d), of any size; "
        "auto (the default with no value) stays ahead of cleanupPeriodDays",
    )
    ap.add_argument("--limit", type=int)
    ap.add_argument("--level", type=int, default=10, help="zstd level")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--projects-dir", default=PROJECTS)
    ap.add_argument("--archive-dir", default=ARCHIVE)
    a = ap.parse_args(argv)

    if a.older_than == "auto":
        a.older_than, why = auto_older_than(CONFIG)
        print(f"age mode: {why}\n")
    if a.min_size is None:
        a.min_size = "0" if a.older_than is not None else "100M"
    cands = candidates(a.projects_dir, parse_size(a.min_size), a.idle_days, a.sids, a.older_than)
    # Stubs from earlier runs aren't listed: in age mode there would be
    # hundreds, found again every day.
    stubs = [c for c in cands if c[3] is None and is_stub(c[0])]
    cands = [c for c in cands if c not in stubs]
    eligible = [c for c in cands if c[3] is None][: a.limit]
    for path, sid, st, reason in cands:
        mark = (
            "skip: " + reason
            if reason
            else ("ok" if (path, sid, st, reason) in eligible else "skip: over --limit")
        )
        print(f"{human(st.st_size):>7}  {sid[:8]}  {label(a.projects_dir, path):60}  {mark}")
    total = sum(c[2].st_size for c in eligible)
    print(
        f"\n{len(eligible)} to archive, {human(total)} of transcripts"
        f"{f'; {len(stubs)} already archived' if stubs else ''}"
        f"{'' if a.apply else '  (dry run; --apply to archive)'}"
    )
    if not a.apply:
        return
    failed = 0
    for path, sid, st, _ in eligible:
        try:
            info = archive_one(path, sid, st, a.archive_dir, a.level, a.projects_dir)
        except (RuntimeError, subprocess.CalledProcessError, OSError) as e:
            failed += 1
            print(f"FAILED {sid[:8]}: {e}", file=sys.stderr)
            continue
        print(f"archived {sid[:8]}: {human(info['origBytes'])} -> {human(info['archivedBytes'])}")
    if failed:
        return f"{failed} of {len(eligible)} failed; the rest were archived"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
