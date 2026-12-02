"""The static HTML page: it embeds the export document intact and safely."""

import json
import re

import pytest
from claude_graph import cli
from claude_graph.export import graph_to_doc
from claude_graph.graph import SessionRecord, build_session_graph
from claude_graph.htmlpage import render_html


def _doc(first_user="fix the lanes"):
    g = build_session_graph(
        [
            SessionRecord(
                id="aaaa1111",
                prs=["o/r#1"],
                repos=["/x/repo"],
                start="2026-07-01T09:00:00Z",
                end="2026-07-01T10:00:00Z",
                segments=[("2026-07-01T09:00:00Z", "2026-07-01T10:00:00Z")],
                first_user=first_user,
            ),
            SessionRecord(
                id="bbbb2222",
                prs=["o/r#1"],
                repos=["/x/repo"],
                start="2026-07-01T09:30:00Z",
                segments=[("2026-07-01T09:30:00Z", "2026-07-01T11:00:00Z")],
            ),
        ]
    )
    return graph_to_doc(g, window_total=2)


def _embedded(page):
    m = re.search(r'<script type="application/json" id="doc">(.*?)</script>', page, re.S)
    assert m, "data block missing"
    return json.loads(m.group(1))


def test_page_embeds_the_document_unchanged():
    doc = _doc()
    assert _embedded(render_html(doc)) == doc


def test_prompt_cannot_break_out_of_the_data_block():
    hostile = "</script><script>alert(1)</script> & <b>"
    page = render_html(_doc(first_user=hostile))
    # Exactly one data block, closed where the template closes it, and the text
    # still round-trips — the escapes are JSON's, so JSON.parse undoes them.
    assert page.count('<script type="application/json"') == 1
    assert "alert(1)</script>" not in page
    assert _embedded(page)["sessions"][0]["first_user"] == hostile


def test_title_is_escaped():
    page = render_html(_doc(), title="<x> & y")
    assert "<title>&lt;x&gt; &amp; y</title>" in page


def test_html_mode_writes_file_and_prints_path(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "_load_window", lambda c, p, n, **kw: ([], 0))
    out = tmp_path / "page.html"
    assert cli.main(["html", "3d", "-o", str(out)]) == 0
    assert capsys.readouterr().out.strip() == str(out)
    assert _embedded(out.read_text())["sessions"] == []


def test_html_mode_defaults_to_cache_dir(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "_load_window", lambda c, p, n, **kw: ([], 0))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    cli.main(["html"])
    assert (tmp_path / "claude-graph" / "timeline.html").exists()


def test_html_mode_to_stdout(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_load_window", lambda c, p, n, **kw: ([], 0))
    cli.main(["html", "-o", "-"])
    assert capsys.readouterr().out.startswith("<!doctype html>")


def test_output_flag_needs_html_view():
    with pytest.raises(SystemExit):
        cli.main(["scan", "-o", "x.html"])


def test_page_inlines_the_timeline_kit():
    page = render_html(_doc())
    assert "const TimelineKit" in page and ".tk-gap" in page
    assert "__KIT_JS__" not in page and "__KIT_CSS__" not in page


def test_a_kit_marker_in_the_document_is_left_alone():
    page = render_html(_doc(first_user="__KIT_JS__ __KIT_CSS__"))
    firsts = {s.get("first_user") for s in _embedded(page)["sessions"]}
    assert "__KIT_JS__ __KIT_CSS__" in firsts


def test_page_inlines_the_kit_fonts():
    page = render_html(_doc())
    assert "/*__TK_FONTS__*/" not in page
    assert page.count("data:font/woff2;base64,") == 2
    assert '"Atkinson Hyperlegible Next"' in page
