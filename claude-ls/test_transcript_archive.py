"""Tests for reading transcript stubs and zstd archives. All data is synthetic.

A local tool may replace a transcript with a small stub that points at a zstd
archive of the original; these pin how claude-ls reads both.
"""

import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import claude_ls as cl
import pytest

KEY = "-home-demo-proj"
SID = "11111111-2222-3333-4444-555555555555"


def _compress(data: bytes) -> bytes:
    try:
        from compression import zstd  # type: ignore[import-not-found]

        return zstd.compress(data)
    except ImportError:
        import zstandard  # type: ignore[import-not-found]

        return zstandard.ZstdCompressor().compress(data)


def _rec(**kw) -> str:
    return json.dumps(kw) + "\n"


def _user(text, ts, **kw):
    return _rec(
        type="user", sessionId=SID, timestamp=ts, message={"role": "user", "content": text}, **kw
    )


def _assistant(text, ts):
    return _rec(
        type="assistant",
        sessionId=SID,
        timestamp=ts,
        message={"role": "assistant", "content": [{"type": "text", "text": text}]},
    )


ORIGINAL = (
    _user("first prompt", "2026-01-01T10:00:00Z")
    + _assistant("reply one", "2026-01-01T10:00:05Z")
    + _user("second prompt about kumquats", "2026-01-02T10:00:00Z")
    + _assistant("reply two", "2026-01-02T10:00:05Z")
    + _rec(type="custom-title", customTitle="demo title", sessionId=SID)
)


@pytest.fixture
def store(tmp_path, monkeypatch):
    projects = tmp_path / "config" / "projects"
    archive = tmp_path / "config" / "transcript-archive"
    (projects / KEY).mkdir(parents=True)
    (archive / KEY).mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(projects))
    monkeypatch.setenv("CLAUDE_TRANSCRIPT_ARCHIVE_DIR", str(archive))
    monkeypatch.setenv("CLAUDE_HOOK_LOG_DIR", str(tmp_path / "hook-logs"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))
    cl._warned_missing_archives.clear()
    return projects, archive


def _archive(archive_dir: Path, name: str = f"{SID}.jsonl.zst", content: str = ORIGINAL) -> Path:
    path = archive_dir / KEY / name
    path.write_bytes(_compress(content.encode()))
    return path


LAST_MESSAGE_AT = "2026-01-02T10:00:05Z"


def _stub(
    projects: Path, archive_path: Path, tail: str = "", content: str = ORIGINAL, **extra
) -> Path:
    info = {
        "path": str(archive_path),
        "origBytes": len(content),
        "origLines": content.count("\n"),
        "sha256": hashlib.sha256(content.encode()).hexdigest(),
        "origMtime": datetime(2026, 1, 3, tzinfo=timezone.utc).timestamp(),
        "archivedAt": "2026-03-01T00:00:00Z",
        "archivedBytes": 100,
        "firstMessageAt": "2026-01-01T10:00:00Z",
        "lastMessageAt": LAST_MESSAGE_AT,
        **extra,
    }
    # The archiver stamps the marker and its note with the original's last
    # message time, so a stub dates like the transcript it replaced.
    body = (
        _user("first prompt", "2026-01-01T10:00:00Z")
        + _rec(
            type="system",
            subtype="informational",
            isMeta=False,
            timestamp=LAST_MESSAGE_AT,
            content="Transcript archived",
            transcriptArchive=info,
        )
        + _user(
            "<system-reminder>history archived</system-reminder>",
            LAST_MESSAGE_AT,
            isMeta=True,
        )
        + _rec(type="custom-title", customTitle="demo title", sessionId=SID)
        + tail
    )
    path = projects / KEY / f"{SID}.jsonl"
    path.write_text(body)
    return path


def _texts(entries):
    out = []
    for e in entries:
        c = (e.get("message") or {}).get("content")
        if isinstance(c, str):
            out.append(c)
        elif isinstance(c, list):
            out += [b.get("text") for b in c if isinstance(b, dict) and b.get("text")]
    return out


def test_projects_dir_env_precedence(monkeypatch, tmp_path):
    monkeypatch.delenv("CLAUDE_PROJECTS_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert cl.claude_projects_dir() == Path.home() / ".claude" / "projects"
    assert cl.transcript_archive_dir() == Path.home() / ".claude" / "transcript-archive"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    assert cl.claude_projects_dir() == tmp_path / "cfg" / "projects"
    assert cl.transcript_archive_dir() == tmp_path / "cfg" / "transcript-archive"
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(tmp_path / "p"))
    monkeypatch.setenv("CLAUDE_TRANSCRIPT_ARCHIVE_DIR", str(tmp_path / "a"))
    assert cl.claude_projects_dir() == tmp_path / "p"
    assert cl.transcript_archive_dir() == tmp_path / "a"


def test_stub_detected_by_key_not_by_mention(store, tmp_path):
    projects, archive = store
    stub = _stub(projects, _archive(archive))
    assert cl.is_transcript_stub(stub)
    # A transcript that merely talks about the key is not a stub.
    talk = projects / KEY / "talk.jsonl"
    talk.write_text(_user('the "transcriptArchive" key marks a stub', "2026-01-01T00:00:00Z"))
    assert not cl.is_transcript_stub(talk)


def test_resumed_stub_still_detected(store):
    projects, archive = store
    tail = "".join(_assistant("x" * 2000, "2026-04-01T00:00:00Z") for _ in range(2200))
    stub = _stub(projects, _archive(archive), tail=tail)
    assert stub.stat().st_size > cl._ts.SCAN_BYTES
    assert cl.is_transcript_stub(stub)


def test_marker_after_a_long_first_prompt_is_found(store):
    # The stub keeps the first prompt whole, so the marker can sit well past a
    # fixed byte window; detection goes by record position instead.
    projects, archive = store
    stub = _stub(projects, _archive(archive))
    lines = stub.read_text().splitlines(keepends=True)
    lines[0] = _user("p" * 200_000, "2026-01-01T10:00:00Z", uuid="u1")
    stub.write_text("".join(lines))
    assert cl.is_transcript_stub(stub)


def test_scan_stops_after_the_second_uuid_record(store):
    projects, _ = store
    late = projects / KEY / "late.jsonl"
    late.write_text(
        _user("one", "2026-01-01T00:00:00Z", uuid="a")
        + _assistant("two", "2026-01-01T00:00:01Z").replace('{"type"', '{"uuid": "b", "type"', 1)
        + _rec(type="system", uuid="c", transcriptArchive={"path": "/nowhere.zst"})
    )
    assert not cl.is_transcript_stub(late)


def test_full_read_goes_through_to_archive(store):
    projects, archive = store
    stub = _stub(projects, _archive(archive), tail=_user("after resume", "2026-04-01T00:00:00Z"))
    texts = _texts(cl.load_raw_entries(str(stub)))
    # The archive in order, then the marker and everything after it.
    assert texts[:4] == ["first prompt", "reply one", "second prompt about kumquats", "reply two"]
    assert texts[-1] == "after resume"
    assert "first prompt" not in texts[4:]  # the stub's copy of the head isn't repeated
    entries = cl.load_raw_entries(str(stub))
    assert not any("transcriptArchive" in e or e.get("isMeta") for e in entries)
    unresumed = _stub(projects, archive / KEY / f"{SID}.jsonl.zst")
    meta = cl.extract_session_metadata(cl.load_raw_entries(str(unresumed)))
    # Ends at the original's last turn, not at the archive note.
    assert meta.end_time == datetime(2026, 1, 2, 10, 0, 5, tzinfo=timezone.utc)
    msgs = cl.load_messages(str(stub))
    assert any("kumquats" in json.dumps(m.raw_data) for m in msgs)


def test_missing_archive_reads_stub_and_warns_once(store, capsys):
    projects, archive = store
    gone = archive / KEY / "nowhere.jsonl.zst"
    stub = _stub(projects, gone)
    texts = _texts(cl.load_raw_entries(str(stub)))
    assert "first prompt" in texts and "reply one" not in texts
    cl.load_raw_entries(str(stub))
    assert capsys.readouterr().err.count("archive was not found") == 1


def test_binary_archive_stream_reads_by_line(store):
    # usage-viz iterates the binary stream; zstandard's own reader can't.
    _, archive = store
    with cl._zstd_open_binary(_archive(archive)) as fh:
        assert len(list(fh)) == ORIGINAL.count("\n")


def test_unreadable_archive_reads_the_stub_alone(store, capsys):
    projects, archive = store
    path = _archive(archive)
    data = bytearray(path.read_bytes())
    data[12:40] = b"\xff" * 28  # garbage before the first line decodes
    path.write_bytes(bytes(data))
    stub = _stub(projects, path, tail=_user("after resume", "2026-04-01T00:00:00Z"))
    texts = _texts(cl.load_raw_entries(str(stub)))
    assert texts[0] == "first prompt" and "reply one" not in texts
    assert texts[-1] == "after resume"
    assert "could not be read" in capsys.readouterr().err


def test_archive_damaged_partway_keeps_what_it_read(store, capsys):
    projects, archive = store
    body = "".join(
        _assistant(f"reply {i} " + "x" * 200, "2026-01-01T10:00:05Z") for i in range(5000)
    )
    path = _archive(archive, content=body)
    whole = path.read_bytes()
    mid = len(whole) // 2
    path.write_bytes(whole[:mid] + bytes(64) + whole[mid + 64 :])
    stub = _stub(projects, path, tail=_user("after resume", "2026-04-01T00:00:00Z"))
    texts = _texts(cl.load_raw_entries(str(stub)))
    assert texts[0] == "reply 0 " + "x" * 200 and len(texts) < 5000
    assert texts[-1] == "after resume"
    assert "archive is damaged" in capsys.readouterr().err


def test_an_archive_that_appears_later_is_found(store):
    projects, archive = store
    path = archive / KEY / f"{SID}.jsonl.zst"
    stub = _stub(projects, Path("/moved/away") / path.name)
    assert cl.resolve_transcript_archive(stub) is None
    _archive(archive)
    assert cl.resolve_transcript_archive(stub) == path


def test_head_readers_stay_on_the_stub(store, capsys):
    # The stub's head is the original head, so listing-time sniffs never need
    # the archive; with it missing, they must not go looking (or warn).
    projects, archive = store
    stub = _stub(projects, archive / KEY / "nowhere.jsonl.zst")
    assert not cl._file_is_codex(stub)
    cl.read_session_header(stub)
    cl._head_facts.cache_clear()
    assert cl._head_facts(str(stub)).session_id == SID
    assert capsys.readouterr().err == ""


def test_archive_found_by_mirror_when_recorded_path_moved(store):
    projects, archive = store
    real = _archive(archive)
    stub = _stub(projects, Path("/moved/away") / real.name)
    assert cl.resolve_transcript_archive(stub) == real


def test_rearchive_picks_archive_matching_sha(store):
    projects, archive = store
    old = _archive(archive, content=ORIGINAL.replace("kumquats", "old"))
    newer = ORIGINAL + _user("more", "2026-02-01T00:00:00Z")
    new = _archive(archive, name=f"{SID}.1767225600.jsonl.zst", content=newer)
    os.utime(old, (2e9, 2e9))  # newest by mtime is the wrong one; the hash decides
    (archive / KEY / f"{SID}.stub-1767225600.jsonl").write_text("{}\n")
    stub = _stub(projects, Path("/moved/away.jsonl.zst"), content=newer)
    assert cl.resolve_transcript_archive(stub) == new


def test_plain_zst_transcript_reads(store):
    _, archive = store
    path = _archive(archive)
    assert _texts(cl.load_raw_entries(str(path)))[0] == "first prompt"


def test_stub_dates_like_its_original_and_resumes_later(store):
    projects, archive = store
    stub = _stub(projects, _archive(archive))
    want = datetime(2026, 1, 2, 10, 0, 5, tzinfo=timezone.utc).timestamp()
    assert cl.last_message_time(stub) == want
    resumed = _stub(projects, _archive(archive), tail=_user("back", "2026-04-01T00:00:00Z"))
    assert cl.last_message_time(resumed) == datetime(2026, 4, 1, tzinfo=timezone.utc).timestamp()


def test_preview_counts_archived_turns(store):
    projects, archive = store
    stub = _stub(projects, _archive(archive))
    _slug, first, turns = cl.get_session_preview(stub)
    assert first.startswith("first prompt")
    assert turns >= 2


@pytest.mark.skipif(
    shutil.which("rg") is None or shutil.which("zstd") is None,
    reason="search through archives needs ripgrep and the zstd binary",
)
def test_search_finds_archived_content_under_the_stub(store):
    projects, archive = store
    stub = _stub(projects, _archive(archive))
    results = cl.search_session_content(str(projects), "kumquats")
    assert [sess for _, sess, _ in results] == [stub]
    # Present in both stub and archive: one row, not two.
    assert len(cl.search_session_content(str(projects), "first prompt")) == 1


def test_search_skips_archives_whose_transcript_is_gone(store):
    projects, archive = store
    _archive(archive)
    if shutil.which("rg") is None:
        pytest.skip("ripgrep not installed")
    assert cl.search_session_content(str(projects), "kumquats") == []


@pytest.mark.skipif(
    shutil.which("rg") is None or shutil.which("zstd") is None,
    reason="needs ripgrep and the zstd CLI",
)
def test_search_finds_every_archive_that_matches_early(store, capsys):
    # With -l, rg stopped reading each archive at its first match; zstd died of
    # a broken pipe, and across several files rg dropped most of them from its
    # hits. It takes a few MB of incompressible text after the match to show.
    import random

    projects, archive = store
    rng = random.Random(7)
    filler = "".join(
        _assistant("".join(rng.choice("abcdefghij ") for _ in range(400)), "2026-01-02T11:00:00Z")
        for _ in range(5000)
    )
    blob = _compress((ORIGINAL + filler).encode())
    stubs = []
    for k in range(8):
        sid = f"{k:08d}-0000-0000-0000-000000000000"
        path = archive / KEY / f"{sid}.jsonl.zst"
        path.write_bytes(blob)
        stub = _stub(projects, path)
        stubs.append(stub.rename(stub.with_name(f"{sid}.jsonl")))
    results = cl.search_session_content(str(projects), "kumquats")
    assert sorted(sess for _, sess, _ in results) == sorted(stubs)
    assert "could not be searched" not in capsys.readouterr().err


_PIPE = "rg: /a/k/s.jsonl.zst: \n----\nzstd: error 70 : Write error : cannot write block : Broken pipe\n----\n"


def test_a_broken_pipe_from_an_archive_is_reported(capsys):
    # Archives are read with -c, to the end; a broken pipe means rg stopped
    # early and may have left the file out, so it is not passed over quietly.
    assert cl._settle_archive_errors(_PIPE * 2, 2, have_matches=True) == 0
    assert "2 archived transcript(s) could not be searched" in capsys.readouterr().err


def test_an_archive_timeout_keeps_the_store_hits(store, monkeypatch, capsys):
    projects, archive = store
    hit = projects / KEY / "live.jsonl"
    hit.write_text(_user("kumquats today", "2026-05-01T00:00:00Z"))
    _archive(archive)
    real = cl.subprocess.Popen

    class SlowArchiveRg:
        def __init__(self, cmd, **kw):
            self.cmd, self.proc = cmd, real(cmd, **kw)
            self.returncode = None

        def communicate(self, timeout=None):
            # The first wait times out; the one after kill() collects the output.
            if "-c" in self.cmd and timeout is not None:
                raise cl.subprocess.TimeoutExpired(self.cmd, timeout)
            out = self.proc.communicate(timeout=timeout)
            self.returncode = self.proc.returncode
            return out

        def poll(self):
            return self.proc.poll()

        def kill(self):
            self.proc.kill()

        def wait(self):
            return self.proc.wait()

    if shutil.which("rg") is None:
        pytest.skip("ripgrep not installed")
    monkeypatch.setattr(cl.subprocess, "Popen", SlowArchiveRg)
    results = cl.search_session_content(str(projects), "kumquats")
    assert [sess for _, sess, _ in results] == [hit]
    assert "archived transcripts timed out" in capsys.readouterr().err


def test_archive_only_errors_warn_instead_of_failing(capsys):
    err = "rg: /a/k/s.jsonl.zst: zstd: No such file or directory (os error 2)\n"
    assert cl._settle_archive_errors(err, 2, have_matches=False) == 1
    assert "could not be searched" in capsys.readouterr().err


def test_archive_path_containing_colon_space_is_still_an_archive(capsys):
    err = _PIPE.replace("/a/k/s.jsonl.zst", "/a/x: y/k/s.jsonl.zst")
    assert cl._settle_archive_errors(err, 2, have_matches=True) == 0
    assert "e.g. /a/x: y/k/s.jsonl.zst" in capsys.readouterr().err


def test_errors_outside_archives_still_fail():
    err = _PIPE + "rg: /p/k/s.jsonl: Permission denied (os error 13)\n"
    assert cl._settle_archive_errors(err, 2, have_matches=True) == 2


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, *sys.argv[1:]]))


def test_direct_reads_an_archived_sessions_messages_and_answers(store):
    projects, archive = store
    stub = _stub(projects, _archive(archive))
    with cl.open_transcript(stub) as fh:
        want = [t for t in map(cl._typed_message, map(json.loads, fh)) if t]
    got = cl._direct_messages(stub, 0)
    assert len(want) > 1  # the stub alone holds only the first
    assert [m.text for m in got] == want
    assert got[0].reply
