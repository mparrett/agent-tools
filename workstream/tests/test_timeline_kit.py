"""The timeline kit workstream's page shares with claude-graph's.

claude-graph holds the canonical kit; workstream ships a copy because the two
packages install separately and each page must be self-contained. The copy is only
worth having while it is identical, which is what the first test is for.

The browser test is skipped without playwright; `just test` runs it with it.
"""

import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from workstream import timeline

PKG = Path(timeline.__file__).parent
CANON = Path(__file__).resolve().parents[2] / "claude-graph" / "claude_graph"
# Read before conftest's autouse fixture points XDG_CACHE_HOME at a temp dir: on Linux
# playwright finds its browsers under it, so the browser tests put it back.
REAL_XDG_CACHE = os.environ.get("XDG_CACHE_HOME")


@pytest.fixture
def real_cache(monkeypatch):
    if REAL_XDG_CACHE is None:
        monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_CACHE_HOME", REAL_XDG_CACHE)


@pytest.mark.parametrize(
    "name",
    [
        "timeline_kit.js",
        "timeline_kit.css",
        *(f"fonts/{p.name}" for p in sorted((CANON / "fonts").iterdir())),
    ],
)
def test_kit_copy_matches_claude_graph(name):
    assert (PKG / name).read_bytes() == (CANON / name).read_bytes(), (
        f"workstream/workstream/{name} has drifted from claude-graph's; run `just sync-timeline-kit`"
    )


def test_render_inlines_the_kit():
    html = timeline.render(
        [{"workstream": {"name": "x"}, "frontier": {}}], datetime.now(timezone.utc)
    )
    assert "const TimelineKit" in html and ".tk-gap" in html
    assert all(marker not in html for marker in timeline.KIT_MARKERS)


def test_a_marker_in_the_data_is_left_alone():
    title = "/*__KIT_JS__*/ and /*__KIT_CSS__*/"
    html = timeline.render(
        [{"workstream": {"name": "x", "title": title}, "frontier": {}}], datetime.now(timezone.utc)
    )
    assert timeline.extract(html)["workstreams"][0]["workstream"]["title"] == title


def _show(name, sessions):
    return {
        "workstream": {"name": name, "title": name},
        "frontier": {
            "workstream": {"name": name, "title": name, "state": "open"},
            "as_of": "2026-07-02T00:00:00Z",
            "sessions": sessions,
            "timeline": [],
            "anchors": [],
            "messages": [],
        },
    }


def test_page_collapses_the_quiet_stretch_between_sessions(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    sessions = [
        {
            "id": "a" * 36,
            "kind": "claude",
            "role": "canonical",
            "started": "2026-07-01T09:00:00Z",
            "last_seen": "2026-07-01T10:00:00Z",
        },
        {
            "id": "b" * 36,
            "kind": "claude",
            "role": "ancillary",
            "started": "2026-07-01T18:00:00Z",
            "last_seen": "2026-07-01T19:00:00Z",
        },
    ]
    html = timeline.render([_show("w", sessions)], datetime(2026, 7, 2, tzinfo=timezone.utc))
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        origin = "http://ws.test/"
        page.route(origin, lambda route: route.fulfill(body=html, content_type="text/html"))
        page.goto(origin)
        assert page.locator(".tk-gap").count() == 1
        assert page.locator(".tk-gap").get_attribute("data-tip").startswith("idle 8h:")
        # Over 6h still collapses the 8h stretch; showing idle time removes it.
        page.click("#tk-threshold button[data-value='6h']")
        assert page.locator(".tk-gap").count() == 1
        page.click("#tk-idle button[data-value='show']")
        assert page.locator(".tk-gap").count() == 0
        assert errors == []
        b.close()


def _page(sync_api, html, init_script=None):
    p = sync_api.sync_playwright().start()
    b = p.chromium.launch()
    page = b.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    if init_script:
        page.add_init_script(init_script)
    origin = "http://ws.test/"
    page.route(origin, lambda route: route.fulfill(body=html, content_type="text/html"))
    page.goto(origin)
    return p, b, page


def test_review_fixes_claims_clamp_legacy_compress_and_startless_subagents(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    parent = "a" * 36
    sessions = [
        {
            "id": parent,
            "kind": "claude",
            "role": "canonical",
            "started": "2026-07-01T09:00:00Z",
            "last_seen": "2026-07-01T10:00:00Z",
            # Never released, and the page is written long after: not activity.
            "intervals": [{"at": "2026-07-01T09:00:00Z", "expires": "2026-07-01T23:00:00Z"}],
        },
        # Its start went unrecorded; its last-seen still marks 14:00 as active.
        {
            "id": "c" * 36,
            "kind": "subagent",
            "parent_id": parent,
            "last_seen": "2026-07-01T14:00:00Z",
        },
        {
            "id": "b" * 36,
            "kind": "claude",
            "role": "ancillary",
            "started": "2026-07-01T18:00:00Z",
            "last_seen": "2026-07-01T19:00:00Z",
        },
    ]
    html = timeline.render([_show("w", sessions)], datetime(2026, 7, 2, tzinfo=timezone.utc))

    p, b, page = _page(sync_api, html)
    try:
        # 10:00→14:00 and 14:00→18:00, not one 8h gap over the subagent.
        assert page.locator(".tk-gap").count() == 2
        width = float(page.locator(".scroll svg").get_attribute("width"))
        claim = page.locator(".scroll rect[fill='var(--claim)']")
        assert float(claim.get_attribute("x")) + float(claim.get_attribute("width")) <= width
        assert page.errors == []
    finally:
        b.close()
        p.stop()

    p, b, page = _page(
        sync_api, html, "localStorage.setItem('ws-timeline', JSON.stringify({compress: false}))"
    )
    try:
        assert page.locator(".tk-gap").count() == 0
        assert (
            page.locator("#tk-idle button[aria-pressed='true']").get_attribute("data-value")
            == "show"
        )
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_sessions_wear_their_project_hue_and_role_by_outline(real_cache, tmp_path):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    # A real repo, so the cwd fallback finds its root as claude-graph would.
    beta = tmp_path / "beta"
    subprocess.run(["git", "init", "-q", str(beta)], check=True)
    (beta / "src").mkdir()
    sessions = [
        {
            "id": "a" * 36,
            "kind": "claude",
            "role": "canonical",
            "repos": ["/x/alpha"],
            "cwd": "/x/alpha",
            "started": "2026-07-01T09:00:00Z",
            "last_seen": "2026-07-01T10:00:00Z",
        },
        # No recorded repo: named for the repo its cwd sits in, not left grey.
        {
            "id": "b" * 36,
            "kind": "claude",
            "role": "ancillary",
            "repos": [],
            "cwd": str(beta / "src"),
            "started": "2026-07-01T09:30:00Z",
            "last_seen": "2026-07-01T10:30:00Z",
        },
    ]
    html = timeline.render([_show("w", sessions)], datetime(2026, 7, 2, tzinfo=timezone.utc))
    p, b, page = _page(sync_api, html)
    try:
        want = page.evaluate("Object.fromEntries(TimelineKit.projectColors(['alpha', 'beta']))")
        bars = page.locator("rect.sbar")
        assert bars.count() == 2
        canon, anc = bars.nth(0), bars.nth(1)
        assert canon.get_attribute("fill") == want["alpha"]
        assert canon.get_attribute("stroke") is None
        assert anc.get_attribute("stroke") == want["beta"]
        assert anc.get_attribute("fill").startswith(f"color-mix(in srgb, {want['beta']} 22%")
        assert page.locator(".labels .pj").all_text_contents() == ["alpha", "beta"]
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_project_of_follows_claude_graphs_naming(tmp_path):
    assert timeline.project_of({"repos": ["/x/alpha/"], "cwd": "/elsewhere"}) == "alpha"
    assert timeline.project_of({"repos": [], "cwd": str(tmp_path / "nowhere")}) is None
    assert timeline.project_of({}) is None


def test_marks_take_the_kit_shapes_and_prompts_toggle(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    parent = "a" * 36
    show = _show(
        "w",
        [
            {
                "id": parent,
                "kind": "claude",
                "role": "canonical",
                "repos": ["/x/alpha"],
                "started": "2026-07-01T09:00:00Z",
                "last_seen": "2026-07-01T12:00:00Z",
                "human_prompts": [["2026-07-01T09:05:00Z", "go"]],
            },
            {
                "id": "c" * 36,
                "kind": "subagent",
                "parent_id": parent,
                "started": "2026-07-01T10:00:00Z",
                "last_seen": "2026-07-01T10:30:00Z",
            },
        ],
    )
    show["frontier"]["timeline"] = [
        ["2026-07-01T11:00:00Z", "lifecycle", f"{parent[:8]} SessionStart(compact)"]
    ]
    show["frontier"]["anchors"] = [
        {
            "ref": "gh:o/r#1",
            "scheme": "gh",
            "value": "o/r#1",
            "status": "merged",
            "liveness": {"merged_at": "2026-07-01T10:00:00Z"},
        },
        {
            "ref": "gh:o/r#2",
            "scheme": "gh",
            "value": "o/r#2",
            "status": "open",
            "liveness": {"updated_at": "2026-07-01T11:00:00Z"},
        },
    ]
    html = timeline.render([show], datetime(2026, 7, 2, tzinfo=timezone.utc))
    p, b, page = _page(sync_api, html)
    try:
        hue = page.locator("rect.sbar").get_attribute("fill")
        # The subagent runs under its parent, in the parent's hue.
        strip = page.locator(".scroll rect[opacity='0.55']")
        assert strip.count() == 1 and strip.get_attribute("fill") == hue
        assert page.locator(".scroll .tk-chevron").count() == 1
        # Merged is filled, open is a ring.
        merged = page.locator(".scroll circle[stroke='var(--merged)']")
        ring = page.locator(".scroll circle[stroke='var(--open)']")
        assert merged.get_attribute("fill") == "var(--merged)"
        assert ring.get_attribute("fill") == "var(--tk-panel)"
        assert page.locator(".scroll .tk-prompt").count() == 1
        assert page.locator("#legend .tk-prompt").count() == 1
        page.click("#tk-prompts button[data-value='off']")
        assert page.locator(".scroll .tk-prompt").count() == 0
        assert page.locator("#legend .tk-prompt").count() == 0
        assert page.evaluate("localStorage.getItem('timeline-kit-prompts')") == "off"
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_tool_calls_and_zoom_use_the_shared_toggles(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    session = {
        "id": "a" * 36,
        "kind": "claude",
        "role": "canonical",
        "started": "2026-07-01T09:00:00Z",
        "last_seen": "2026-07-01T10:00:00Z",
        "last_tools": [["2026-07-01T09:30:00Z", "Bash", "ls"]],
    }
    html = timeline.render([_show("w", [session])], datetime(2026, 7, 2, tzinfo=timezone.utc))
    p, b, page = _page(sync_api, html)
    try:
        dots = page.locator(".scroll circle[r='1.8']")
        assert dots.count() == 0
        page.click("#tools button[data-value='on']")
        assert dots.count() == 1
        assert page.evaluate("JSON.parse(localStorage.getItem('ws-timeline')).tools") is True
        width = page.locator(".scroll svg").get_attribute("width")
        page.click("#zin")
        assert page.locator(".scroll svg").get_attribute("width") != width
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def _two_shows():
    return [
        _show(
            name,
            [
                {
                    "id": c * 36,
                    "kind": "claude",
                    "role": "canonical",
                    "started": "2026-07-01T09:00:00Z",
                    "last_seen": "2026-07-01T10:00:00Z",
                }
            ],
        )
        for name, c in (("one", "a"), ("two", "b"))
    ]


@pytest.mark.parametrize("start, shown", [("first", 1), ("all", 2)])
def test_page_opens_on_what_the_run_asked_for(real_cache, start, shown):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    html = timeline.render(_two_shows(), datetime(2026, 7, 2, tzinfo=timezone.utc), start=start)
    p, b, page = _page(sync_api, html)
    try:
        assert page.locator("rect.sbar").count() == shown
        assert page.locator("#groups").is_visible() == (shown > 1)
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_collapse_and_expand_all(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    html = timeline.render(_two_shows(), datetime(2026, 7, 2, tzinfo=timezone.utc), start="all")
    p, b, page = _page(sync_api, html)
    try:
        page.click("#gcollapse")
        assert page.locator("rect.sbar").count() == 0
        page.click("#gexpand")
        assert page.locator("rect.sbar").count() == 2
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_collapse_all_folds_a_workstream_known_only_by_id(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    shows = _two_shows()
    for show in shows:
        show["frontier"]["workstream"]["id"] = "ws-" + show["frontier"]["workstream"]["name"]
    shows[1]["frontier"]["workstream"]["name"] = None
    html = timeline.render(shows, datetime(2026, 7, 2, tzinfo=timezone.utc), start="all")
    p, b, page = _page(sync_api, html)
    try:
        page.click("#gcollapse")
        assert page.locator("rect.sbar").count() == 0
        page.click(".labels .ws >> nth=1")
        assert page.locator("rect.sbar").count() == 1
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_render_refuses_an_unknown_start():
    with pytest.raises(ValueError):
        timeline.render([], datetime(2026, 7, 2, tzinfo=timezone.utc), start="All")


def test_font_copies_are_exactly_claude_graphs():
    """A font removed or renamed in claude-graph must not linger here: the wheel ships it."""
    assert {p.name for p in (PKG / "fonts").iterdir()} == {
        p.name for p in (CANON / "fonts").iterdir()
    }


def test_render_inlines_the_fonts():
    page = timeline.render([], datetime(2026, 7, 2, tzinfo=timezone.utc))
    assert timeline.FONTS_MARKER not in page
    assert page.count("data:font/woff2;base64,") == 2


def test_chips_and_filter_fade_what_does_not_match_and_theme_is_shared(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    sessions = [
        {
            "id": c * 36,
            "kind": "claude",
            "role": "canonical",
            "repos": [f"/x/{proj}"],
            "started": "2026-07-01T09:00:00Z",
            "last_seen": "2026-07-01T10:00:00Z",
            "human_prompts": [["2026-07-01T09:05:00Z", prompt]],
        }
        for c, proj, prompt in (("a", "alpha", "fix the lanes"), ("b", "beta", "write docs"))
    ]
    html = timeline.render([_show("w", sessions)], datetime(2026, 7, 2, tzinfo=timezone.utc))
    p, b, page = _page(sync_api, html)
    try:
        faded = page.locator(".labels .sess.tk-faded")
        assert faded.count() == 0
        page.click("#chips button[data-p='beta']")
        assert faded.count() == 1 and "alpha" in faded.inner_text()
        assert page.locator(".scroll g.tk-faded rect.sbar").count() == 1
        page.click("#chips .tk-any")
        page.fill("#q", "lanes")
        assert faded.count() == 1 and "beta" in faded.inner_text()
        page.fill("#q", "")
        assert faded.count() == 0
        # A chosen project keeps its pressed chip even with no session of its own shown.
        page.click("#chips button[data-p='beta']")
        page.evaluate("chosenProjects.add('gamma'); render()")
        assert page.locator("#chips button[data-p='gamma'][aria-pressed='true']").count() == 1
        page.click("#chips .tk-any")
        page.click("#tk-theme button[data-value='dark']")
        assert page.evaluate("document.documentElement.dataset.theme") == "dark"
        assert page.evaluate("localStorage.getItem('timeline-kit-theme')") == "dark"
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_a_folded_workstream_draws_its_sessions_on_its_header(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    html = timeline.render(_two_shows(), datetime(2026, 7, 2, tzinfo=timezone.utc), start="all")
    p, b, page = _page(sync_api, html)
    try:
        assert page.locator("rect.fbar").count() == 0
        page.click("#gcollapse")
        # The expanded bars go and each header carries its sessions instead.
        assert page.locator("rect.sbar").count() == 0
        assert page.locator("rect.fbar").count() == 2
        strip = page.locator("[data-fold='0']")
        bar = page.locator("rect.fbar").first.bounding_box()
        page.mouse.move(bar["x"] + bar["width"] / 2, strip.bounding_box()["y"] + 9)
        tip = page.locator("#tip").inner_text()
        assert "aaaaaaaa" in tip and "one" in tip
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_a_workstreams_info_button_opens_its_details_and_leaves_the_fold_alone(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    html = timeline.render(_two_shows(), datetime(2026, 7, 2, tzinfo=timezone.utc), start="all")
    p, b, page = _page(sync_api, html)
    try:
        assert page.locator("#side").is_hidden()
        # Closed, the column takes no width: the board spans the row.
        assert page.evaluate("getComputedStyle(document.getElementById('side')).display") == "none"
        page.click("[data-ws-info='two'] >> nth=0")
        assert page.locator("#side").is_visible()
        assert page.locator("rect.sbar").count() == 2
        card = page.locator("#side .card").first
        assert "workstream" in card.inner_text().lower() and "two" in card.inner_text()
        page.click("#side .close")
        assert page.locator("#side").is_hidden()
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_the_dev_panel_says_where_the_data_came_from(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    dev = timeline.dev_info(
        {
            "version": "0.1",
            "store": "/x/.weft",
            "log": "/x/.weft/log.jsonl",
            "events": 7,
            "actor": "user:someone",
        },
        home="/y",
        weft_nodes=3,
        build_seconds=0.5,
        missing=None,
    )
    assert dev == {
        "weft_nodes": 3,
        "build_seconds": 0.5,
        "weft": {"version": "0.1", "store": "/x/.weft", "log": "/x/.weft/log.jsonl", "events": 7},
    }
    # Paths under home lose the account name.
    assert timeline.dev_info(
        {"store": "/home/me/.weft"}, home="/home/me", command="x -o /home/me/t.html"
    ) == {"command": "x -o ~/t.html", "weft": {"store": "~/.weft"}}
    html = timeline.render(
        _two_shows(), datetime(2026, 7, 2, tzinfo=timezone.utc), start="all", dev=dev
    )
    p, b, page = _page(sync_api, html)
    try:
        assert page.locator("#dev").is_hidden()
        page.click("#devbtn")
        text = page.locator("#dev").inner_text()
        assert "/x/.weft" in text and "7 events" in text and "someone" not in text
        assert page.evaluate("JSON.parse(localStorage.getItem('ws-timeline')).dev") is True
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_an_anchor_label_is_a_pill(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    show = _show("w", [])
    show["frontier"]["anchors"] = [
        {
            "ref": "gh:o/r#467",
            "scheme": "gh",
            "value": "o/r#467",
            "status": "merged",
            "liveness": {"merged_at": "2026-07-01T09:30:00Z"},
        },
    ]
    html = timeline.render([show], datetime(2026, 7, 2, tzinfo=timezone.utc))
    p, b, page = _page(sync_api, html)
    try:
        pill = page.locator("a rect.apill")
        assert pill.count() == 1
        assert pill.bounding_box()["width"] >= 30
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def _ten_days():
    # One session a day for ten days, so no stretch is idle long enough to collapse.
    sessions = [
        {
            "id": f"{d:02d}" * 18,
            "kind": "claude",
            "role": "canonical",
            "started": f"2026-07-{d:02d}T00:00:00Z",
            "last_seen": f"2026-07-{d:02d}T23:59:00Z",
        }
        for d in range(1, 11)
    ]
    return timeline.render([_show("w", sessions)], datetime(2026, 7, 11, tzinfo=timezone.utc))


def test_a_zoom_preset_fits_the_last_days_to_the_view(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    p, b, page = _page(sync_api, _ten_days())
    try:
        page.set_viewport_size({"width": 1400, "height": 800})
        page.wait_for_timeout(300)  # the page re-renders 150ms after a resize
        page.click("#zpresets button[data-days='3']")
        assert page.locator("#zpresets button[aria-pressed='true']").inner_text() == "3d"
        # The view's left edge sits about three days before the axis end.
        span_h = page.evaluate(
            "(() => { const el = document.querySelector('.scroll'), sc = state.sc;"
            " return (sc.t1 - sc.msAt(el.scrollLeft + 24)) / 36e5; })()"
        )
        assert 66 < span_h < 78
        page.click("#zin")
        assert page.locator("#zpresets button[aria-pressed='true']").count() == 0
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_ctrl_wheel_zooms_about_the_cursor(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    p, b, page = _page(sync_api, _ten_days())
    try:
        page.set_viewport_size({"width": 1400, "height": 800})
        page.wait_for_timeout(300)  # the page re-renders 150ms after a resize
        box = page.locator(".scroll").bounding_box()
        at = box["width"] / 3
        under = "(at) => state.sc.msAt(document.querySelector('.scroll').scrollLeft + at)"
        before_ms = page.evaluate(under, at)
        width = page.locator(".scroll svg").get_attribute("width")
        page.mouse.move(box["x"] + at, box["y"] + 100)
        page.keyboard.down("Control")
        page.mouse.wheel(0, -200)
        page.keyboard.up("Control")
        page.wait_for_function(
            f"document.querySelector('.scroll svg').getAttribute('width') !== '{width}'"
        )
        assert int(float(page.locator(".scroll svg").get_attribute("width"))) > int(float(width))
        # The moment under the cursor stays under it, to within a few minutes.
        assert abs(page.evaluate(under, at) - before_ms) < 10 * 60e3
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_a_drag_pans_the_chart_and_is_not_a_click(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    p, b, page = _page(sync_api, _ten_days())
    try:
        page.set_viewport_size({"width": 1400, "height": 800})
        page.wait_for_timeout(300)  # the page re-renders 150ms after a resize
        page.click("#zpresets button[data-days='1']")
        el = page.locator(".scroll")
        start = page.evaluate("document.querySelector('.scroll').scrollLeft")
        box = el.bounding_box()
        page.mouse.move(box["x"] + 400, box["y"] + 60)
        page.mouse.down()
        page.mouse.move(box["x"] + 600, box["y"] + 60, steps=5)
        page.mouse.up()
        assert page.evaluate("document.querySelector('.scroll').scrollLeft") == start - 200
        assert page.locator("#tip").inner_text().startswith("copied") is False
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_zooming_in_on_a_short_timeline_never_shrinks_it(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    session = {
        "id": "a" * 36,
        "kind": "claude",
        "role": "canonical",
        "started": "2026-07-01T09:00:00Z",
        "last_seen": "2026-07-01T10:00:00Z",
    }
    html = timeline.render([_show("w", [session])], datetime(2026, 7, 2, tzinfo=timezone.utc))
    p, b, page = _page(sync_api, html)
    try:
        page.set_viewport_size({"width": 1400, "height": 800})
        page.wait_for_timeout(300)
        before = page.evaluate("state.sc.pxPerHour")
        assert before > 400  # an hour's work fitted to the view
        page.click("#zin")
        assert page.evaluate("state.sc.pxPerHour") > before
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_a_drag_clears_the_preset(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    p, b, page = _page(sync_api, _ten_days())
    try:
        page.set_viewport_size({"width": 1400, "height": 800})
        page.wait_for_timeout(300)
        page.click("#zpresets button[data-days='1']")
        box = page.locator(".scroll").bounding_box()
        page.mouse.move(box["x"] + 300, box["y"] + 60)
        page.mouse.down()
        page.mouse.move(box["x"] + 900, box["y"] + 60, steps=5)
        page.mouse.up()
        assert page.locator("#zpresets button[aria-pressed='true']").count() == 0
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_opening_info_refits_a_preset_without_losing_the_place(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    sessions = [
        {
            "id": f"{d:02d}" * 18,
            "kind": "claude",
            "role": "canonical",
            "started": f"2026-07-{d:02d}T00:00:00Z",
            "last_seen": f"2026-07-{d:02d}T23:59:00Z",
        }
        for d in range(1, 11)
    ]
    html = timeline.render(
        [_show("one", sessions), _show("two", sessions[:1])],
        datetime(2026, 7, 11, tzinfo=timezone.utc),
        start="all",
    )
    left = "state.sc.msAt(document.querySelector('.scroll').scrollLeft + 24)"
    p, b, page = _page(sync_api, html)
    try:
        page.set_viewport_size({"width": 1400, "height": 800})
        page.wait_for_timeout(300)
        page.click("#zpresets button[data-days='1']")
        # Scrolled back from the end, by the scrollbar's route rather than a drag.
        page.evaluate("document.querySelector('.scroll').scrollLeft -= 2000")
        before = page.evaluate(left)
        page.click("[data-ws-info='one'] >> nth=0")
        assert page.locator("#side").is_visible()
        assert page.locator("#zpresets button[aria-pressed='true']").inner_text() == "1d"
        assert abs(page.evaluate(left) - before) < 30 * 60e3
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_clustered_anchor_pills_never_overlap(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    # A ten-day session stretches the axis, so twelve PRs minutes apart bunch up:
    # more than the levels allow.
    long = {
        "id": "a" * 36,
        "kind": "claude",
        "role": "canonical",
        "started": "2026-07-01T00:00:00Z",
        "last_seen": "2026-07-10T00:00:00Z",
    }
    show = _show("w", [long])
    show["frontier"]["anchors"] = [
        {
            "ref": f"gh:o/r#{1100 + n}",
            "scheme": "gh",
            "value": f"o/r#{1100 + n}",
            "status": "merged",
            "liveness": {"merged_at": f"2026-07-01T09:{n:02d}:00Z"},
        }
        for n in range(12)
    ]
    html = timeline.render([show], datetime(2026, 7, 11, tzinfo=timezone.utc))
    p, b, page = _page(sync_api, html)
    try:
        boxes = page.evaluate(
            "[...document.querySelectorAll('rect.apill')].map(r => { const b = r.getBoundingClientRect();"
            " return [b.left, b.right, b.top, b.bottom]; })"
        )
        assert 0 < len(boxes) < 12
        for i, a in enumerate(boxes):
            for c in boxes[i + 1 :]:
                assert not (a[0] < c[1] and c[0] < a[1] and a[2] < c[3] and c[2] < a[3])
        # Every anchor still links, pill or not.
        assert page.locator("a[href*='/pull/']").count() == 12
        # The row says how many went without a label.
        assert f"{12 - len(boxes)} unlabelled" in page.locator(".labels .row").first.inner_text()
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_a_workstream_wears_its_projects_shares_and_its_main_colour(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")

    def sess(c, proj, start, end):
        return {
            "id": c * 36,
            "kind": "claude",
            "role": "canonical",
            "repos": [f"/x/{proj}"],
            "started": f"2026-07-01T{start}:00:00Z",
            "last_seen": f"2026-07-01T{end}:00:00Z",
        }

    # alpha has three hours to beta's one: alpha is the main colour, 75% of the stripe.
    shows = [
        _show("mixed", [sess("a", "alpha", "09", "12"), sess("b", "beta", "12", "13")]),
        _show("plain", [sess("c", "beta", "09", "10")]),
    ]
    html = timeline.render(shows, datetime(2026, 7, 2, tzinfo=timezone.utc), start="all")
    p, b, page = _page(sync_api, html)
    try:
        colors = page.evaluate("Object.fromEntries(PROJECT_COLOR)")
        stripe = page.locator(".labels .ws[data-ws='mixed'] .wsstripe i")
        assert stripe.count() == 2
        assert [stripe.nth(i).evaluate("e => e.style.flexGrow") for i in range(2)] == [
            "0.75",
            "0.25",
        ]
        main = page.evaluate("modelOf(0).colors.main")
        assert main["p"] == "alpha" and main["c"] == colors["alpha"]
        assert page.locator(".labels .ws[data-ws='plain'] .wsstripe i").count() == 1
        # A session with no usable span still puts its project in the stripe.
        assert (
            page.evaluate(
                "colorsOf([{started: '2026-07-01T09:00:00Z', last_seen: '2026-07-01T12:00:00Z', project: 'alpha'},"
                " {started: '2026-07-01T09:00:00Z', project: 'beta'}]).shares.map(x => x.p + (x.f > 0)).join()"
            )
            == "alphatrue,betatrue"
        )
        # The picker shows each workstream's main colour.
        assert page.locator("#menu .wssw").count() == 2
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def _sortable():
    # In file (touched) order: mid, zed, ann. zed is live; ann has the most sessions
    # and started first; mid was active last among the ones not live.
    def sess(c, start, end, live=False):
        return {
            "id": c * 36,
            "kind": "claude",
            "role": "canonical",
            "started": f"2026-07-0{start}T09:00:00Z",
            "last_seen": f"2026-07-0{end}T10:00:00Z",
            "live": live,
        }

    return timeline.render(
        [
            _show("mid", [sess("a", 3, 6)]),
            _show("zed", [sess("b", 2, 4, live=True)]),
            _show("ann", [sess("c", 1, 2), sess("d", 1, 3)]),
        ],
        datetime(2026, 7, 7, tzinfo=timezone.utc),
        start="all",
    )


def test_workstreams_sort_by_each_key_reverse_and_put_live_first(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    p, b, page = _page(sync_api, _sortable())
    order = "[...document.querySelectorAll('.labels .ws')].map(e => e.dataset.ws)"
    # A sort key this page doesn't know falls back to touched, with its button pressed.
    page.evaluate("localStorage.setItem('ws-timeline', JSON.stringify({sort: 'gone'}))")
    page.reload()
    assert (
        page.locator("#sortkeys button[aria-pressed='true']").get_attribute("data-value")
        == "touched"
    )
    page.evaluate("localStorage.clear()")
    page.reload()
    try:
        # Default: touched order, live first.
        assert page.evaluate(order) == ["zed", "mid", "ann"]
        page.click("#livefirst")
        assert page.evaluate(order) == ["mid", "zed", "ann"]
        for key, want in [
            ("name", ["ann", "mid", "zed"]),
            ("sessions", ["ann", "mid", "zed"]),
            ("age", ["ann", "zed", "mid"]),
            ("active", ["zed", "mid", "ann"]),
        ]:
            page.click(f"#sortkeys button[data-value='{key}']")
            assert page.evaluate(order) == want, key
        page.click("#sortkeys button[data-value='name']")
        page.click("#sortrev")
        assert page.evaluate(order) == ["zed", "mid", "ann"]
        assert page.locator("#sortrev").inner_text() == "↑"
        # The choice is remembered.
        page.reload()
        assert page.evaluate(order) == ["zed", "mid", "ann"]
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_show_live_keeps_only_workstreams_with_a_live_session(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    p, b, page = _page(sync_api, _sortable())
    try:
        page.click("#showlive button[data-value='live']")
        assert page.evaluate(
            "[...document.querySelectorAll('.labels .ws')].map(e => e.dataset.ws)"
        ) == ["zed"]
        assert page.locator("#title").inner_text() == "1 of 3 workstreams"
        page.click("#showlive button[data-value='all']")
        assert page.locator(".labels .ws").count() == 3
        assert page.errors == []
    finally:
        b.close()
        p.stop()


def test_show_live_with_nothing_live_says_so(real_cache):
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    html = timeline.render(_two_shows(), datetime(2026, 7, 2, tzinfo=timezone.utc), start="all")
    p, b, page = _page(sync_api, html)
    try:
        page.click("#showlive button[data-value='live']")
        assert "live session" in page.locator("#board .empty").inner_text()
        assert page.locator("#chips").count() == 0
        page.click("#showlive button[data-value='all']")
        assert page.locator(".labels .ws").count() == 2
        assert page.errors == []
    finally:
        b.close()
        p.stop()
