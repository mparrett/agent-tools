"""Timeline renderer, string-asserted over synthetic graphs. Assertions avoid
exact clock times — rendering is in local time, and CI/dev machines differ."""

import io

from claude_graph.graph import SessionRecord, build_session_graph
from claude_graph.render import render_timeline
from rich.console import Console


def _console():
    return Console(file=io.StringIO(), no_color=True, width=200)


def _out(c):
    return c.file.getvalue()


def _rec(id, **kw):
    return SessionRecord(id=id, **kw)


def _burst(id, start, end, **kw):
    return _rec(id, start=start, end=end, segments=[(start, end)], **kw)


def test_timeline_rows_day_separators_and_legend():
    g = build_session_graph(
        [
            _burst(
                "aaaa1111",
                "2026-07-01T09:00:00Z",
                "2026-07-01T10:00:00Z",
                repos=["/x/webapp"],
                turns=5,
                first_user="fix the login flow",
            ),
            _burst("bbbb2222", "2026-07-04T09:00:00Z", "2026-07-04T09:30:00Z", repos=["/x/webapp"]),
        ]
    )
    c = _console()
    render_timeline(g, c)
    out = _out(c)
    assert "aaaa1111" in out and "bbbb2222" in out
    assert out.index("bbbb2222") < out.index("aaaa1111")  # newest first
    assert out.count("── ") == 2  # one separator per distinct day
    assert '"fix the login flow"' in out
    assert "◆ on the frontier" in out  # legend
    assert "2 sessions" in out


def test_timeline_concurrent_sessions_get_parallel_lanes():
    g = build_session_graph(
        [
            _burst("aaaa1111", "2026-07-01T09:00:00Z", "2026-07-01T11:00:00Z", repos=["/x/one"]),
            _burst("bbbb2222", "2026-07-01T09:30:00Z", "2026-07-01T10:30:00Z", repos=["/x/two"]),
        ]
    )
    c = _console()
    render_timeline(g, c)
    # conflicting sessions occupy different columns, and the one still running
    # at the other's anchor moment draws its bar there
    dot_rows = [ln for ln in _out(c).splitlines() if "◆" in ln and "on the frontier" not in ln]
    assert len(dot_rows) == 2
    assert dot_rows[0].index("◆") != dot_rows[1].index("◆")
    assert any("│" in ln for ln in dot_rows)


def test_ten_concurrent_sessions_get_ten_distinct_columns():
    """Review finding: the gutter used to cap at 8 lanes and clamp overflow into
    the last column — misdrawing exactly the high-concurrency bursts the view is
    for. Every concurrent session gets its own column."""
    g = build_session_graph(
        [
            _burst(
                f"cc{i:02d}aaaa",
                "2026-07-01T09:00:00Z",
                "2026-07-01T12:00:00Z",
                repos=[f"/x/p{i}"],
            )
            for i in range(10)
        ]
    )
    c = _console()
    render_timeline(g, c)
    dot_rows = [ln for ln in _out(c).splitlines() if "◆" in ln and "on the frontier" not in ln]
    assert len(dot_rows) == 10
    assert len({ln.index("◆") for ln in dot_rows}) == 10


def test_timeline_multiday_session_tagged_since():
    g = build_session_graph(
        [
            _rec(
                "aaaa1111",
                start="2026-07-01T09:00:00Z",
                end="2026-07-04T09:00:00Z",  # resumed days later — 'since' under any tz
                segments=[
                    ("2026-07-01T09:00:00Z", "2026-07-01T09:30:00Z"),
                    ("2026-07-04T08:00:00Z", "2026-07-04T09:00:00Z"),
                ],
                repos=["/x/webapp"],
            )
        ]
    )
    c = _console()
    render_timeline(g, c)
    assert "since " in _out(c)


def test_timeline_links_annotation_and_no_scaffold_links():
    g = build_session_graph(
        [
            _rec("aaaa1111", prs=["o/r#7"], files=["/x/r/MEMORY.md"], start="2026-07-01T09:00:00Z"),
            _rec("bbbb2222", prs=["o/r#7"], files=["/x/r/MEMORY.md"], start="2026-07-01T10:00:00Z"),
            _rec("cccc3333", files=["/x/r/MEMORY.md"], start="2026-07-01T11:00:00Z"),
        ]
    )
    c = _console()
    render_timeline(g, c)
    out = _out(c)
    assert "↔ PR o/r#7 with bbbb2222" in out
    # cccc3333 shares only MEMORY.md — scaffolding, so no link line for it
    ccc_lines = [ln for ln in out.splitlines() if "cccc3333" in ln]
    assert ccc_lines and all("↔" not in ln for ln in ccc_lines)


def test_timeline_empty():
    c = _console()
    render_timeline(build_session_graph([]), c)
    assert "no sessions" in _out(c)


def test_timeline_tags_a_cleared_session_and_explains_the_glyph():
    g = build_session_graph(
        [
            _burst("root0000", "2026-07-01T09:00:00Z", "2026-07-01T10:00:00Z", repos=["/x/webapp"]),
            _burst(
                "kid00001",
                "2026-07-01T11:00:00Z",
                "2026-07-01T12:00:00Z",
                repos=["/x/webapp"],
                origin="root0000",
            ),
        ]
    )
    c = _console()
    render_timeline(g, c)
    out = _out(c)
    assert "↺ cleared from root0000" in out
    assert "↺ /cleared: same pane, same lane" in out
    # a store with no clears keeps the legend short
    c = _console()
    render_timeline(
        build_session_graph([_burst("solo0000", "2026-07-01T09:00:00Z", "2026-07-01T10:00:00Z")]), c
    )
    assert "↺" not in _out(c)


def test_frontier_view_recent_and_by_project():
    from datetime import datetime, timezone

    from claude_graph.render import render_frontier
    from claude_graph.timeline import frontier

    recs = [
        _burst("aaaa1111", "2026-07-01T09:00:00Z", "2026-07-01T10:00:00Z", repos=["/r/alpha"]),
        _burst(
            "cccc3333",
            "2026-07-01T11:00:00Z",
            "2026-07-01T12:00:00Z",
            origin="aaaa1111",
            repos=["/r/alpha"],
            first_user="fix the parser",
        ),
        _burst("bbbb2222", "2026-07-01T09:00:00Z", "2026-07-01T11:30:00Z", repos=["/r/beta"]),
    ]
    g = build_session_graph(recs)
    now = datetime(2026, 7, 1, 12, 30, tzinfo=timezone.utc)
    c = _console()
    render_frontier(g, frontier(recs), c, by="recent", now=now)
    out = _out(c)
    assert "frontier · 2 threads · 2 projects" in out
    assert out.index("cccc3333") < out.index("bbbb2222")
    assert "aaaa1111" not in out  # stood for by its /clear child
    assert "30m ago" in out and "↺2" in out and '"fix the parser"' in out

    c = _console()
    render_frontier(g, frontier(recs), c, by="project", now=now)
    out = _out(c)
    assert out.index("── alpha · 1 · 30m ago") < out.index("── beta · 1 · 1h ago")


def test_timeline_keeps_a_one_column_left_margin():
    # The lane gutter used to start at column 0, flush against the terminal edge.
    g = build_session_graph(
        [
            _burst(
                "aaaa1111",
                "2026-07-01T09:00:00Z",
                "2026-07-01T10:00:00Z",
                repos=["/x/webapp"],
                first_user="fix the login flow",
            )
        ]
    )
    c = _console()
    render_timeline(g, c)
    lines = [ln for ln in _out(c).splitlines() if ln.strip()]
    # One session, one lane: every line's second character is already content.
    assert lines and all(ln[0] == " " and ln[1] != " " for ln in lines), lines
    assert any(ln.startswith(" ◆") for ln in lines)
    assert any(ln.startswith(" ── ") for ln in lines)


def test_empty_timeline_message_keeps_the_margin():
    c = _console()
    render_timeline(build_session_graph([]), c)
    assert _out(c).startswith(" no sessions")


def test_a_cleared_predecessor_is_hollow_and_its_successor_filled():
    # One pane: aaaa1111 was /cleared into bbbb2222, so only bbbb2222 is on the frontier.
    g = build_session_graph(
        [
            _burst("aaaa1111", "2026-07-01T09:00:00Z", "2026-07-01T09:30:00Z", repos=["/x/webapp"]),
            _burst(
                "bbbb2222",
                "2026-07-01T10:00:00Z",
                "2026-07-01T10:30:00Z",
                repos=["/x/webapp"],
                origin="aaaa1111",
            ),
        ]
    )
    c = _console()
    render_timeline(g, c)
    rows = {
        ln.split()[1]: ln.split()[0] for ln in _out(c).splitlines() if "1111" in ln or "2222" in ln
    }
    assert rows["aaaa1111"] == "◇" and rows["bbbb2222"] == "◆"


def test_turns_split_when_some_were_automated():
    g = build_session_graph(
        [
            _burst(
                "aaaa1111",
                "2026-07-01T09:00:00Z",
                "2026-07-01T10:00:00Z",
                turns=317,
                human_turns=47,
            ),
            _burst(
                "bbbb2222", "2026-07-02T09:00:00Z", "2026-07-02T10:00:00Z", turns=5, human_turns=5
            ),
            _burst("cccc3333", "2026-07-03T09:00:00Z", "2026-07-03T10:00:00Z", turns=4),
        ]
    )
    c = _console()
    render_timeline(g, c)
    out = _out(c)
    assert "47t +270 auto" in out
    assert "  5t" in out and "5t +" not in out
    assert "  4t" in out  # no human_turns recorded: the total alone


def test_a_session_nothing_replaced_is_never_hollow():
    # No datable activity: the frontier skips it, but no newer session replaced it.
    g = build_session_graph(
        [
            _burst("aaaa1111", "2026-07-01T09:00:00Z", "2026-07-01T09:30:00Z"),
            _rec("bbbb2222", repos=["/x/webapp"]),
        ]
    )
    c = _console()
    render_timeline(g, c)
    rows = {ln.split()[1]: ln.split()[0] for ln in _out(c).splitlines() if "2222" in ln}
    assert rows["bbbb2222"] == "●"
