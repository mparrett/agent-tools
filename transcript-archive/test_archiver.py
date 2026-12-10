#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pytest"]
# [tool.uv]
# exclude-newer = "2026-12-01T00:00:00Z"
# ///
"""Tests for the transcript archiver. All data is synthetic; needs the zstd CLI."""

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import pytest

_loader = importlib.machinery.SourceFileLoader(
    "transcript_archive", str(Path(__file__).resolve().parent / "transcript-archive.py")
)
_spec = importlib.util.spec_from_loader("transcript_archive", _loader)
ta = importlib.util.module_from_spec(_spec)
_loader.exec_module(ta)

SID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture(autouse=True)
def config_dir(tmp_path, monkeypatch):
    """A Claude config dir with no settings, so no test reads the real ones."""
    d = tmp_path / "claude-config"
    d.mkdir()
    monkeypatch.setattr(ta, "CONFIG", str(d))
    monkeypatch.setattr(ta, "MANAGED_SETTINGS", [str(d / "managed-settings.json")])
    return d


def rec(**kw):
    return json.dumps(kw, separators=(",", ":")) + "\n"


def make_transcript(path, filler=200):
    lines = [
        rec(type="mode", mode="normal", sessionId=SID),
        rec(type="file-history-snapshot", messageId="x", snapshot={}),
        rec(
            parentUuid=None,
            type="user",
            uuid="u1",
            sessionId=SID,
            cwd="/w",
            version="2.1.0",
            message={"role": "user", "content": "first prompt"},
        ),
    ]
    parent = "u1"
    for i in range(filler):
        u = f"a{i}"
        lines.append(
            rec(
                parentUuid=parent,
                type="assistant",
                uuid=u,
                sessionId=SID,
                message={
                    "role": "assistant",
                    "content": [{"type": "text", "text": "x" * 500}],
                },
            )
        )
        lines.append(rec(type="api-request", blob="y" * 300))
        parent = u
    lines += [
        rec(type="ai-title", aiTitle="old title", sessionId=SID),
        rec(type="ai-title", aiTitle="new title", sessionId=SID),
        rec(type="pr-link", prNumber=1, sessionId=SID),
        rec(type="pr-link", prNumber=2, sessionId=SID),
        rec(type="last-prompt", lastPrompt="bye", leafUuid=parent, sessionId=SID),
    ]
    path.parent.mkdir(parents=True)
    path.write_text("".join(lines))
    os.utime(path, (1_700_000_000, 1_700_000_000))


def setup(tmp_path):
    projects, archive = tmp_path / "projects", tmp_path / "archive"
    t = projects / "-proj" / f"{SID}.jsonl"
    make_transcript(t)
    return projects, archive, t


def archive(projects, archive_dir):
    ta.main(
        [
            SID[:8],
            "--min-size",
            "1K",
            "--idle-days",
            "0",
            "--apply",
            "--projects-dir",
            str(projects),
            "--archive-dir",
            str(archive_dir),
        ]
    )


def test_dry_run_changes_nothing(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    before = t.read_bytes()
    ta.main(
        [
            "--min-size",
            "1K",
            "--idle-days",
            "0",
            "--projects-dir",
            str(projects),
            "--archive-dir",
            str(archive_dir),
        ]
    )
    assert t.read_bytes() == before and not archive_dir.exists()


def test_stub_keeps_titles_chain_and_mtime(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    orig = t.read_bytes()
    archive(projects, archive_dir)
    recs = [json.loads(line) for line in t.read_text().splitlines()]
    assert t.stat().st_mtime == 1_700_000_000
    assert len(t.read_bytes()) < len(orig) // 10
    types = [r["type"] for r in recs]
    assert "api-request" not in types and "assistant" not in types
    assert [r["aiTitle"] for r in recs if r["type"] == "ai-title"] == ["new title"]
    assert sorted(r["prNumber"] for r in recs if r["type"] == "pr-link") == [1, 2]
    by_uuid = {r["uuid"]: r for r in recs if "uuid" in r}
    note = next(r for r in recs if "transcriptArchive" in r)
    assert (note["type"], note["subtype"], note["parentUuid"]) == (
        "system",
        "informational",
        "u1",
    )
    meta = next(r for r in recs if r.get("isMeta"))
    assert meta["parentUuid"] == note["uuid"]
    last = next(r for r in recs if r["type"] == "last-prompt")
    assert last["leafUuid"] == meta["uuid"] and last["leafUuid"] in by_uuid
    info = note["transcriptArchive"]
    assert info["sha256"] == hashlib.sha256(orig).hexdigest()
    assert info["origBytes"] == len(orig)


def test_restore_is_byte_identical(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    orig = t.read_bytes()
    archive(projects, archive_dir)
    ta.restore(str(projects), str(archive_dir), SID[:8])
    assert t.read_bytes() == orig
    # An old mtime isn't put back: the cleanup would delete the file again.
    assert t.stat().st_mtime > time.time() - 60


def test_restore_keeps_a_recent_mtime(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    recent = time.time() - 3 * 86400
    os.utime(t, (recent, recent))
    archive(projects, archive_dir)
    ta.restore(str(projects), str(archive_dir), SID[:8])
    assert t.stat().st_mtime == recent


def test_restore_carries_records_added_after_archiving(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    orig = t.read_bytes()
    archive(projects, archive_dir)
    meta = next(json.loads(line) for line in t.read_text().splitlines() if '"isMeta":true' in line)
    with open(t, "a") as f:
        f.write(
            rec(
                parentUuid=meta["uuid"],
                type="user",
                uuid="late",
                sessionId=SID,
                message={"role": "user", "content": "after"},
            )
        )
    ta.restore(str(projects), str(archive_dir), SID[:8])
    data = t.read_bytes()
    assert data.startswith(orig)
    added = [json.loads(line) for line in data[len(orig) :].decode().splitlines()]
    uuids = [r.get("uuid") for r in added]
    assert uuids.index(meta["uuid"]) < uuids.index("late")
    assert list(archive_dir.glob("-proj/*.stub-*.jsonl"))


def test_stub_is_not_archived_again(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    archive(projects, archive_dir)
    stub = t.read_bytes()
    ta.main(
        [
            "--min-size",
            "1",
            "--idle-days",
            "0",
            "--apply",
            "--projects-dir",
            str(projects),
            "--archive-dir",
            str(archive_dir),
        ]
    )
    assert t.read_bytes() == stub


def test_metadata_before_first_prompt_is_kept(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    archive(projects, archive_dir)
    recs = [json.loads(line) for line in t.read_text().splitlines()]
    assert [r["mode"] for r in recs if r["type"] == "mode"] == ["normal"]


def test_rearchive_after_restore_and_failures_dont_stop_the_run(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    orig = t.read_bytes()
    archive(projects, archive_dir)
    ta.restore(str(projects), str(archive_dir), SID[:8])
    os.utime(t, (1_700_000_000, 1_700_000_000))
    archive(projects, archive_dir)
    assert len(list(archive_dir.glob("-proj/*.jsonl.zst"))) == 2
    ta.restore(str(projects), str(archive_dir), SID[:8])
    assert t.read_bytes() == orig

    other = projects / "-proj" / "99999999-0000-0000-0000-000000000000.jsonl"
    other.write_text(t.read_text())
    os.utime(other, (1_700_000_000, 1_700_000_000))
    real = ta.archive_one

    def flaky(path, sid, *rest):
        if sid == SID:
            raise RuntimeError("boom")
        return real(path, sid, *rest)

    ta.archive_one = flaky
    try:
        rc = ta.main(
            [
                "--min-size",
                "1K",
                "--idle-days",
                "0",
                "--apply",
                "--projects-dir",
                str(projects),
                "--archive-dir",
                str(archive_dir),
            ]
        )
    finally:
        ta.archive_one = real
    assert rc and "1 of 2 failed" in rc
    assert ta.is_stub(str(other)) and not ta.is_stub(str(t))


def test_grown_stub_still_restores_and_mention_is_not_a_stub(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    orig = t.read_bytes()
    archive(projects, archive_dir)
    with open(t, "a") as f:
        f.writelines(rec(type="api-request", blob="z" * 1000, n=i) for i in range(3000))
    assert t.stat().st_size > 2 << 20
    ta.restore(str(projects), str(archive_dir), SID[:8])
    assert t.read_bytes().startswith(orig)

    talk = tmp_path / "talk.jsonl"
    talk.write_text(rec(type="user", uuid="x", message={"content": 'see "transcriptArchive"'}))
    assert not ta.is_stub(str(talk))


def run(projects, archive_dir, *args):
    return ta.main([*args, "--projects-dir", str(projects), "--archive-dir", str(archive_dir)])


def test_age_mode_takes_old_files_of_any_size_and_leaves_recent_ones(tmp_path):
    projects, archive_dir, old = setup(tmp_path)
    recent = projects / "-proj" / "22222222-0000-0000-0000-000000000000.jsonl"
    recent.write_text(old.read_text())
    tiny_old = projects / "-proj" / "33333333-0000-0000-0000-000000000000.jsonl"
    tiny_old.write_text(old.read_text().splitlines(keepends=True)[2])
    os.utime(tiny_old, (1_700_000_000, 1_700_000_000))
    run(projects, archive_dir, "--older-than", "75d", "--apply")
    assert ta.is_stub(str(old)) and ta.is_stub(str(tiny_old))
    assert not ta.is_stub(str(recent))
    # A second run finds only stubs and changes nothing.
    before = old.read_bytes()
    run(projects, archive_dir, "--older-than", "75", "--apply")
    assert old.read_bytes() == before


def test_age_mode_still_honours_an_explicit_min_size(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    run(projects, archive_dir, "--older-than", "75d", "--min-size", "1G", "--apply")
    assert not ta.is_stub(str(t))


def test_subagent_transcript_archives_under_its_session_and_restores(tmp_path):
    projects, archive_dir, _ = setup(tmp_path)
    sub = projects / "-proj" / SID / "subagents" / "agent-abc123.jsonl"
    make_transcript(sub)
    orig = sub.read_bytes()
    run(
        projects,
        archive_dir,
        "agent-abc",
        "--min-size",
        "1K",
        "--idle-days",
        "0",
        "--apply",
    )
    assert (archive_dir / "-proj" / SID / "subagents" / "agent-abc123.jsonl.zst").exists()
    assert ta.is_stub(str(sub))
    assert not ta.is_stub(str(projects / "-proj" / f"{SID}.jsonl"))
    ta.restore(str(projects), str(archive_dir), "agent-abc")
    assert sub.read_bytes() == orig


def test_subagent_stub_records_stay_sidechain(tmp_path):
    projects, archive_dir, _ = setup(tmp_path)
    sub = projects / "-proj" / SID / "subagents" / "agent-abc123.jsonl"
    sub.parent.mkdir(parents=True)
    sub.write_text(
        rec(
            parentUuid=None,
            isSidechain=True,
            agentId="abc123",
            type="user",
            uuid="s1",
            sessionId=SID,
            message={"role": "user", "content": "task"},
        )
        + rec(parentUuid="s1", type="assistant", uuid="s2", isSidechain=True, x="y" * 5000)
    )
    os.utime(sub, (1_700_000_000, 1_700_000_000))
    run(projects, archive_dir, "agent-abc", "--older-than", "75d", "--apply")
    recs = [json.loads(line) for line in sub.read_text().splitlines()]
    added = [r for r in recs if r["uuid"] != "s1"]
    assert added and all(r["isSidechain"] and r["agentId"] == "abc123" for r in added)


def test_subagent_of_a_live_session_is_skipped(tmp_path, monkeypatch):
    projects, archive_dir, _ = setup(tmp_path)
    sub = projects / "-proj" / SID / "subagents" / "agent-abc123.jsonl"
    make_transcript(sub)
    monkeypatch.setattr(ta, "process_commands", lambda: f"claude --resume {SID}")
    run(projects, archive_dir, "--older-than", "75d", "--apply")
    assert not ta.is_stub(str(sub))


def with_subagent(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    sub = projects / "-proj" / SID / "subagents" / "agent-abc123.jsonl"
    make_transcript(sub)
    return projects, archive_dir, t, sub


def manifest(archive_dir):
    text = (archive_dir / "manifest.jsonl").read_text()
    return [json.loads(line) for line in text.splitlines()]


def test_restoring_a_session_restores_its_subagents_and_lists_both(tmp_path, capsys):
    projects, archive_dir, t, sub = with_subagent(tmp_path)
    orig_t, orig_sub = t.read_bytes(), sub.read_bytes()
    run(projects, archive_dir, "--older-than", "75d", "--apply")
    assert ta.is_stub(str(t)) and ta.is_stub(str(sub))
    ta.restore(str(projects), str(archive_dir), SID[:8])
    assert (t.read_bytes(), sub.read_bytes()) == (orig_t, orig_sub)
    restores = {r["sid"] for r in manifest(archive_dir) if r["action"] == "restore"}
    assert restores == {SID, "agent-abc123"}
    capsys.readouterr()
    ta.cmd_list(str(archive_dir))
    assert capsys.readouterr().out.count("restored") == 2


def test_restore_works_after_the_cleanup_deleted_the_stub(tmp_path):
    projects, archive_dir, t, sub = with_subagent(tmp_path)
    orig = sub.read_bytes()
    run(projects, archive_dir, "--older-than", "75d", "--apply")
    sub.unlink()
    sub.parent.rmdir()
    ta.restore(str(projects), str(archive_dir), "agent-abc")
    assert sub.read_bytes() == orig and sub.stat().st_mtime > time.time() - 60
    assert ta.is_stub(str(t))


def test_restore_refuses_a_prefix_naming_two_sessions(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    other = projects / "-proj" / "11111111-9999-0000-0000-000000000000.jsonl"
    other.write_text(t.read_text())
    os.utime(other, (1_700_000_000, 1_700_000_000))
    run(projects, archive_dir, "--older-than", "75d", "--apply")
    try:
        ta.restore(str(projects), str(archive_dir), "1111")
    except SystemExit as e:
        assert "found 2" in str(e)
    else:
        raise AssertionError("restore took an ambiguous prefix")


def test_archive_records_first_and_last_message_times(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    t.write_text(
        rec(type="user", uuid="m", isMeta=True, timestamp="2026-01-01T00:00:00Z")
        + rec(
            parentUuid=None,
            type="user",
            uuid="u1",
            timestamp="2026-01-02T00:00:00Z",
            message={"role": "user", "content": "hi"},
        )
        + rec(
            parentUuid="u1",
            message={"content": [{"type": "text", "text": "x" * 3000}]},
            type="assistant",
            uuid="a1",
            timestamp="2026-01-03T00:00:00Z",
        )
        + rec(type="ai-title", aiTitle="t", timestamp="2026-01-09T00:00:00Z")
    )
    os.utime(t, (1_700_000_000, 1_700_000_000))
    run(projects, archive_dir, "--older-than", "75d", "--apply")
    recs, i = ta.read_stub(str(t))
    info = recs[i]["transcriptArchive"]
    assert (info["firstMessageAt"], info["lastMessageAt"]) == (
        "2026-01-02T00:00:00Z",
        "2026-01-03T00:00:00Z",
    )
    # The stub's own records date the session by its last message.
    assert recs[i]["timestamp"] == recs[i + 1]["timestamp"] == "2026-01-03T00:00:00Z"


def test_restamp_fixes_an_old_stub_and_keeps_everything_else(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    t.write_text(
        rec(
            parentUuid=None,
            type="user",
            uuid="u1",
            timestamp="2026-01-02T00:00:00Z",
            message={"role": "user", "content": "hi " + "x" * 3000},
        )
    )
    os.utime(t, (1_700_000_000, 1_700_000_000))
    run(projects, archive_dir, "--older-than", "75d", "--apply")
    # Make it look like a stub written before the fix.
    lines = t.read_text().splitlines(keepends=True)
    recs, i = ta.read_stub(str(t))
    info = {k: v for k, v in recs[i]["transcriptArchive"].items() if not k.endswith("MessageAt")}
    old = "2026-02-01T00:00:00.000Z"
    lines[i] = rec(**dict(recs[i], timestamp=old, transcriptArchive=info))
    lines[i + 1] = rec(**dict(recs[i + 1], timestamp=old))
    lines.append('{"type":"custom-title",  "customTitle":"kept as written"}\n')
    t.write_text("".join(lines))
    os.utime(t, (1_700_000_000, 1_700_000_000))

    before = t.read_bytes()
    ta.restamp(str(projects), apply=False)
    assert t.read_bytes() == before
    ta.restamp(str(projects), apply=True)
    recs, i = ta.read_stub(str(t))
    assert recs[i]["timestamp"] == recs[i + 1]["timestamp"] == "2026-01-02T00:00:00Z"
    assert recs[i]["transcriptArchive"]["lastMessageAt"] == "2026-01-02T00:00:00Z"
    after = t.read_text().splitlines(keepends=True)
    assert after[i + 2 :] == lines[i + 2 :] and after[:i] == lines[:i]
    assert t.stat().st_mtime == 1_700_000_000
    # A second run has nothing to do, and restore still gives the original.
    once = t.read_bytes()
    ta.restamp(str(projects), apply=True)
    assert t.read_bytes() == once
    ta.restore(str(projects), str(archive_dir), SID[:8])
    first, *rest = t.read_text().splitlines()
    assert json.loads(first)["uuid"] == "u1"
    # The title appended to the stub after archiving is carried over.
    assert [json.loads(x)["customTitle"] for x in rest] == ["kept as written"]


def old_style_stubs(tmp_path, n):
    """n stubs as written before the timestamp fix, lacking lastMessageAt."""
    projects, archive_dir, t = setup(tmp_path)
    paths = [t] + [
        projects / "-proj" / f"{k}{k}{k}{k}0000-0000-0000-0000-000000000000.jsonl"
        for k in range(2, n + 1)
    ]
    for p in paths[1:]:
        p.write_text(t.read_text())
        os.utime(p, (1_700_000_000, 1_700_000_000))
    run(projects, archive_dir, "--older-than", "75d", "--apply")
    for p in paths:
        recs, i = ta.read_stub(str(p))
        info = recs[i]["transcriptArchive"]
        info.pop("lastMessageAt", None)
        recs[i]["timestamp"] = recs[i + 1]["timestamp"] = "2026-02-01T00:00:00.000Z"
        p.write_text("".join(rec(**r) for r in recs))
    return projects, paths


def test_restamp_skips_an_unparseable_stub_and_carries_on(tmp_path):
    projects, (a, b) = old_style_stubs(tmp_path, 2)
    with open(a, "a") as f:
        f.write('{"type":"user","half')
    torn = a.read_bytes()
    ta.restamp(str(projects), apply=True)
    assert a.read_bytes() == torn
    recs, i = ta.read_stub(str(b))
    assert recs[i]["timestamp"] != "2026-02-01T00:00:00.000Z"


def test_restamp_abandons_a_stub_appended_to_mid_rewrite(tmp_path, monkeypatch):
    projects, (a,) = old_style_stubs(tmp_path, 1)
    real = ta.archive_times

    def append_then_read(zst):
        with open(a, "a") as f:
            f.write(rec(type="user", uuid="late", parentUuid=None))
        return real(zst)

    monkeypatch.setattr(ta, "archive_times", append_then_read)
    ta.restamp(str(projects), apply=True)
    assert a.read_text().endswith(rec(type="user", uuid="late", parentUuid=None))


@pytest.mark.parametrize(
    "settings, expected",
    [
        (None, 15),  # no settings.json: Claude Code's default of 30
        ({}, 15),  # settings without the key
        ({"cleanupPeriodDays": 30}, 15),
        ({"cleanupPeriodDays": 90}, 72),
        ({"cleanupPeriodDays": 365}, 292),  # 20% beats 15 days
        ({"cleanupPeriodDays": 10}, 5),  # never under half the period
    ],
)
def test_auto_age_stays_ahead_of_cleanup(config_dir, settings, expected):
    if settings is not None:
        (config_dir / "settings.json").write_text(json.dumps(settings))
    assert ta.auto_older_than(str(config_dir))[0] == expected


@pytest.mark.parametrize("other", ["settings.local.json", "managed-settings.json"])
def test_auto_age_takes_the_shortest_period_of_any_source(config_dir, other):
    (config_dir / "settings.json").write_text('{"cleanupPeriodDays": 90}')
    (config_dir / other).write_text('{"cleanupPeriodDays": 30}')
    days, why = ta.auto_older_than(str(config_dir))
    assert days == 15 and other in why


def test_unusable_settings_count_as_the_default(config_dir):
    (config_dir / "settings.json").write_text("[]")
    assert ta.auto_older_than(str(config_dir))[0] == 15
    (config_dir / "settings.json").write_text("{not json")
    assert ta.auto_older_than(str(config_dir))[0] == 15


def test_restore_works_when_the_cleanup_period_is_zero(tmp_path, config_dir):
    projects, archive_dir, t = setup(tmp_path)
    orig = t.read_bytes()
    archive(projects, archive_dir)
    (config_dir / "settings.json").write_text('{"cleanupPeriodDays": 0}')
    ta.restore(str(projects), str(archive_dir), SID[:8])
    assert t.read_bytes() == orig
    assert not list(projects.glob("-proj/*.restore"))


def test_a_session_id_after_a_bare_older_than_is_an_error(tmp_path, capsys):
    projects, archive_dir, t = setup(tmp_path)
    with pytest.raises(SystemExit):
        run(projects, archive_dir, "--older-than", "20251101", "--apply")
    assert "session id" in capsys.readouterr().err
    assert not ta.is_stub(str(t))


def test_auto_age_refuses_a_zero_cleanup_period(config_dir):
    (config_dir / "settings.json").write_text('{"cleanupPeriodDays": 0}')
    with pytest.raises(SystemExit):
        ta.auto_older_than(str(config_dir))


def test_bare_older_than_uses_the_auto_age(tmp_path, config_dir, capsys):
    (config_dir / "settings.json").write_text('{"cleanupPeriodDays": 90}')
    projects, archive_dir, old = setup(tmp_path)
    t70 = time.time() - 70 * 86400
    t80 = time.time() - 80 * 86400
    os.utime(old, (t80, t80))
    young = projects / "-proj" / "22222222-0000-0000-0000-000000000000.jsonl"
    young.write_text(old.read_text())
    os.utime(young, (t70, t70))
    run(projects, archive_dir, "--older-than", "--apply")
    assert "archiving at 72d" in capsys.readouterr().out
    assert ta.is_stub(str(old)) and not ta.is_stub(str(young))


def test_a_huge_head_is_capped_so_the_stub_stays_detectable(tmp_path):
    # No text-only prompt: every small uuid-less record would be head.
    projects, archive_dir, t = setup(tmp_path)
    t.write_text(
        "".join(rec(type="queue-operation", blob="q" * 60_000, n=i) for i in range(100))
        + rec(type="user", uuid="u1", message={"content": [{"type": "image"}]})
    )
    os.utime(t, (1_700_000_000, 1_700_000_000))
    run(projects, archive_dir, "--older-than", "75d", "--apply")
    assert t.stat().st_size < 2 * ta.MAX_HEAD_BYTES
    assert ta.is_stub(str(t))


def test_restore_keeps_a_rename_made_after_archiving(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    orig = t.read_bytes()
    archive(projects, archive_dir)
    renamed = rec(type="custom-title", customTitle="renamed later", sessionId=SID)
    with open(t, "a") as f:
        f.write(renamed)
    ta.restore(str(projects), str(archive_dir), SID[:8])
    assert t.read_bytes() == orig + renamed.encode()
    assert list(archive_dir.glob("-proj/*.stub-*.jsonl"))


def test_restore_without_changes_adds_nothing(tmp_path):
    projects, archive_dir, t = setup(tmp_path)
    orig = t.read_bytes()
    archive(projects, archive_dir)
    ta.restore(str(projects), str(archive_dir), SID[:8])
    assert t.read_bytes() == orig
    assert not list(archive_dir.glob("-proj/*.stub-*.jsonl"))


def test_restore_refuses_a_live_session(tmp_path, monkeypatch):
    projects, archive_dir, t = setup(tmp_path)
    archive(projects, archive_dir)
    stub = t.read_bytes()
    monkeypatch.setattr(ta, "process_commands", lambda: f"claude --resume {SID}")
    with pytest.raises(SystemExit, match="live"):
        ta.restore(str(projects), str(archive_dir), SID[:8])
    assert t.read_bytes() == stub


def test_restore_stops_if_the_stub_changes_meanwhile(tmp_path, monkeypatch):
    projects, archive_dir, t = setup(tmp_path)
    archive(projects, archive_dir)
    real = ta.unpack_verified

    def unpack_then_append(info, tmp):
        real(info, tmp)
        with open(t, "a") as f:
            f.write(rec(type="user", uuid="late", parentUuid=None))

    monkeypatch.setattr(ta, "unpack_verified", unpack_then_append)
    with pytest.raises(SystemExit, match="changed"):
        ta.restore(str(projects), str(archive_dir), SID[:8])
    assert ta.is_stub(str(t)) and t.read_text().endswith(
        rec(type="user", uuid="late", parentUuid=None)
    )
    assert not list(projects.glob("-proj/*.restore"))


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, *sys.argv[1:]]))
