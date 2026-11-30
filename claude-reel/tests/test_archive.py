"""Archived-transcript stubs read through to their zstd archive. Synthetic data."""

import json
import sys

import pytest
from claude_reel import archive, sessions

zstd = pytest.importorskip("compression.zstd") if sys.version_info >= (3, 14) else None

KEY = "-home-demo-proj"
SID = "aaaaaaaa-0000-0000-0000-000000000000"


def _line(**kw):
    return json.dumps(kw) + "\n"


ORIGINAL = _line(
    type="user", timestamp="2026-01-01T00:00:00Z", message={"role": "user", "content": "hello"}
) + _line(
    type="assistant",
    timestamp="2026-01-01T00:00:01Z",
    message={"role": "assistant", "content": [{"type": "text", "text": "archived reply"}]},
)


@pytest.fixture
def stub(tmp_path, monkeypatch):
    projects, arch = tmp_path / "projects", tmp_path / "archive"
    (projects / KEY).mkdir(parents=True)
    (arch / KEY).mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(projects))
    monkeypatch.setenv("CLAUDE_TRANSCRIPT_ARCHIVE_DIR", str(arch))
    archive._warned.clear()
    zpath = arch / KEY / f"{SID}.jsonl.zst"
    if zstd is not None:
        zpath.write_bytes(zstd.compress(ORIGINAL.encode()))
    path = projects / KEY / f"{SID}.jsonl"
    path.write_text(
        ORIGINAL.splitlines(keepends=True)[0]
        + _line(type="system", subtype="informational", transcriptArchive={"path": "/moved/x.zst"})
        + _line(
            type="user", isMeta=True, timestamp="2026-03-01T00:00:00Z", message={"content": "note"}
        )
        + _line(
            type="user",
            timestamp="2026-04-01T00:00:00Z",
            message={"role": "user", "content": "resumed"},
        )
    )
    return path


def test_projects_dir_honours_env(stub, tmp_path):
    assert sessions.projects_dir() == tmp_path / "projects"


@pytest.mark.skipif(sys.version_info < (3, 14), reason="stdlib zstd needs 3.14+")
def test_stub_reads_through_via_mirror(stub):
    lines = [json.loads(x) for x in archive.iter_text_lines(stub)]
    texts = [json.dumps(x["message"]) for x in lines if "message" in x]
    assert "archived reply" in texts[1]
    assert "resumed" in texts[-1]
    assert not any(x.get("isMeta") or "transcriptArchive" in x for x in lines)


@pytest.mark.skipif(sys.version_info < (3, 14), reason="stdlib zstd needs 3.14+")
def test_rearchive_picks_the_archive_matching_the_stub(stub, tmp_path):
    import hashlib

    newer = ORIGINAL + _line(
        type="user",
        timestamp="2026-02-01T00:00:00Z",
        message={"role": "user", "content": "between archives"},
    )
    second = tmp_path / "archive" / KEY / f"{SID}.1767225600.jsonl.zst"
    second.write_bytes(zstd.compress(newer.encode()))
    sha = hashlib.sha256(newer.encode()).hexdigest()
    stub.write_text(
        stub.read_text().replace('"/moved/x.zst"}', f'"/moved/x.zst", "sha256": "{sha}"}}')
    )
    assert archive._ts.resolve_archive(stub) == second


def test_missing_archive_reads_stub_with_warning(stub, capsys, tmp_path):
    (tmp_path / "archive" / KEY / f"{SID}.jsonl.zst").unlink(missing_ok=True)
    lines = list(archive.iter_text_lines(stub))
    assert len(lines) == 4
    assert "stub only" in capsys.readouterr().err
