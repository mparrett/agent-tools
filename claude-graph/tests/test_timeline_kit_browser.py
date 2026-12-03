"""The timeline kit's logic, run in a real browser.

The kit is plain JavaScript inlined into two pages (this package's and workstream's),
so nothing on the Python side can see whether a gap is found, where x() puts a
moment, or which settings a page opens with. These load the kit, and the page that
uses it, in Chromium and ask.

Needs the chromium binary once: `uvx playwright install chromium`. Without
playwright the module skips, so the plain `pytest` run stays green; `just test` runs
it again with playwright.
"""

import pytest
from claude_graph.htmlpage import KIT_JS, render_html
from test_htmlpage import _doc

playwright_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")

H = 3_600_000
ORIGIN = "http://kit.test/"


@pytest.fixture(scope="module")
def browser():
    with playwright_api.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def _open(browser, html):
    """A page served from a real origin, so localStorage works (about:blank has none)."""
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route(ORIGIN, lambda route: route.fulfill(body=html, content_type="text/html"))
    page.goto(ORIGIN)
    page.errors = errors
    return page


@pytest.fixture
def kit(browser):
    page = _open(browser, f"<!doctype html><body><script>{KIT_JS.read_text()}</script>")
    yield page
    assert page.errors == []
    page.close()


def gaps(kit, intervals, t0, t1, min_ms):
    return kit.evaluate(
        "([iv, a, b, m]) => TimelineKit.findGaps(iv, a, b, m)", [intervals, t0, t1, min_ms]
    )


def test_a_gap_is_a_stretch_no_interval_covers(kit):
    assert gaps(kit, [[0, H], [5 * H, 6 * H]], 0, 6 * H, 3 * H) == [[H, 5 * H]]


def test_a_stretch_exactly_at_the_threshold_collapses_and_one_just_short_does_not(kit):
    assert gaps(kit, [[0, H], [4 * H, 5 * H]], 0, 5 * H, 3 * H) == [[H, 4 * H]]
    assert gaps(kit, [[0, H], [4 * H - 1, 5 * H]], 0, 5 * H, 3 * H) == []


def test_a_point_event_splits_a_gap(kit):
    # A PR merging midway through an otherwise quiet stretch is activity.
    assert gaps(kit, [[0, H], [4 * H, 4 * H], [8 * H, 9 * H]], 0, 9 * H, 3 * H) == [
        [H, 4 * H],
        [4 * H, 8 * H],
    ]


def test_overlapping_and_unsorted_intervals_leave_no_false_gap(kit):
    # The long session covers the hole between the two short ones.
    assert gaps(kit, [[6 * H, 7 * H], [0, 10 * H], [0, H]], 0, 10 * H, 3 * H) == []


def test_the_stretch_after_the_last_activity_is_a_gap_when_the_axis_runs_on(kit):
    assert gaps(kit, [[0, H]], 0, 5 * H, 3 * H) == [[H, 5 * H]]


def test_scale_gives_a_gap_its_fixed_width_and_inverts(kit):
    r = kit.evaluate(
        """() => {
          const H = 36e5;
          const sc = TimelineKit.scale({t0: 0, t1: 10 * H, gaps: [[2 * H, 8 * H]], pxPerHour: 10, left: 5});
          const probe = [0, H, 2 * H, 5 * H, 8 * H, 9 * H, 10 * H];
          return {
            xs: probe.map(sc.x),
            round: probe.map(t => Math.round(sc.msAt(sc.x(t)))),
            kept: sc.keptMs,
            gapPx: TimelineKit.GAP_PX,
          };
        }"""
    )
    g = r["gapPx"]
    assert r["xs"] == [5, 15, 25, 25 + g / 2, 25 + g, 35 + g, 45 + g]
    assert r["round"] == [0, H, 2 * H, 5 * H, 8 * H, 9 * H, 10 * H]
    assert r["kept"] == 4 * H


def test_axis_draws_no_tick_inside_a_gap_and_labels_the_band(kit):
    r = kit.evaluate(
        """() => {
          const H = 36e5, t0 = Date.parse("2026-07-01T00:00:00");
          const gaps = [[t0 + 2 * H, t0 + 20 * H]];
          const sc = TimelineKit.scale({t0, t1: t0 + 24 * H, gaps, pxPerHour: 60, left: 0});
          const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
          svg.innerHTML = TimelineKit.axisSvg(sc, {height: 100});
          const xa = sc.x(gaps[0][0]), xb = xa + TimelineKit.GAP_PX;
          return {
            inside: [...svg.querySelectorAll(".tk-grid")].map(l => +l.getAttribute("x1")).filter(x => x > xa && x < xb).length,
            band: svg.querySelector(".tk-gap text").textContent,
            title: svg.querySelector(".tk-gap title").textContent,
          };
        }"""
    )
    assert r["inside"] == 0
    assert r["band"] == "18h"
    assert r["title"].startswith("idle 18h:")


def test_the_tail_band_under_ends_now_is_not_called_idle(kit):
    title = kit.evaluate(
        """() => {
          const H = 36e5;
          const sc = TimelineKit.scale({t0: 0, t1: 10 * H, gaps: [[2 * H, 10 * H]], pxPerHour: 10});
          const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
          svg.innerHTML = TimelineKit.axisSvg(sc, {height: 100, now: true});
          return svg.querySelector(".tk-gap title").textContent;
        }"""
    )
    assert title.startswith("no activity in this page for 8h")


def test_settings_default_then_persist_and_ignore_junk(kit):
    assert kit.evaluate("() => TimelineKit.loadSettings()") == {
        "idle": "collapse",
        "threshold": "3h",
        "ends": "last",
        "prompts": "on",
        "theme": "auto",
        "weekends": "show",
    }
    kit.evaluate(
        "() => { TimelineKit.saveSetting('threshold', '90m'); localStorage.setItem('timeline-kit-ends', 'sideways'); }"
    )
    assert kit.evaluate("() => TimelineKit.loadSettings()") == {
        "idle": "collapse",
        "threshold": "90m",
        "ends": "last",
        "prompts": "on",
        "theme": "auto",
        "weekends": "show",
    }


def test_weekends_shade_saturday_and_sunday_only(kit):
    # Friday 2026-07-03 00:00 local to Tuesday 00:00: one band per weekend day, a day wide.
    bands = kit.evaluate("""() => {
      const t0 = new Date(2026, 6, 3).getTime(), t1 = new Date(2026, 6, 7).getTime();
      const sc = TimelineKit.scale({t0, t1, pxPerHour: 1});
      const host = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      host.innerHTML = TimelineKit.weekendSvg(sc, {top: 0, height: 10});
      return [...host.querySelectorAll('.tk-weekend')].map(r => [+r.getAttribute('x'), +r.getAttribute('width')]);
    }""")
    assert bands == [[24, 24], [48, 24]]


def test_project_chips_light_every_chip_until_one_is_picked(kit):
    pressed = kit.evaluate("""() => {
      const host = document.createElement('div'), chosen = new Set(), seen = [];
      document.body.append(host);
      const colors = TimelineKit.projectColors(['a', 'b']);
      TimelineKit.projectChips(host, ['a', 'b'], colors, chosen, () => {});
      const state = () => [...host.querySelectorAll('button')].map(b => b.getAttribute('aria-pressed'));
      seen.push(state());
      host.querySelector('[data-p=a]').click(); seen.push(state(), [...chosen]);
      host.querySelector('[data-p=b]').click(); seen.push(state(), [...chosen]);
      return seen;
    }""")
    # Nothing chosen: "all" and every chip lit. A click narrows to that project; choosing
    # every project is the same as choosing none.
    assert pressed == [
        ["true", "true", "true"],
        ["false", "true", "false"],
        ["a"],
        ["true", "true", "true"],
        [],
    ]


def test_a_legacy_key_carries_over_until_the_kit_key_is_set(kit):
    kit.evaluate("() => localStorage.setItem('claude-graph-idle', 'show')")
    legacy = "{idle: 'claude-graph-idle'}"
    assert kit.evaluate(f"() => TimelineKit.loadSettings({legacy}).idle") == "show"
    kit.evaluate("() => TimelineKit.saveSetting('idle', 'collapse')")
    assert kit.evaluate(f"() => TimelineKit.loadSettings({legacy}).idle") == "collapse"


def test_claude_graph_page_draws_and_switches_the_axis(browser):
    page = _open(browser, render_html(_doc()))
    # The fixture's two sessions overlap, so there is nothing to collapse; the page
    # must still draw its axis and offer every setting.
    assert page.locator(".tk-grid").count() > 0
    for name, value in [("threshold", "90m"), ("ends", "now"), ("idle", "show")]:
        page.click(f"#tk-{name} button[data-value='{value}']")
        assert (
            page.locator(f"#tk-{name} button[aria-pressed='true']").get_attribute("data-value")
            == value
        )
    assert page.locator(".tk-now").count() == 1
    assert page.evaluate("localStorage.getItem('timeline-kit-ends')") == "now"
    assert page.errors == []
    page.close()


# ------------------------------------------------------------------ project colors
COLORS = "names => Object.fromEntries(TimelineKit.projectColors(names))"


def _slot(kit, name):
    return kit.evaluate("n => TimelineKit.hashSlot(n)", name)


def _distinct_names(kit, n):
    """Names whose hashed slots differ, so none of them has to move."""
    out, slots = [], set()
    for i in range(200):
        name = f"proj{i}"
        if (s := _slot(kit, name)) not in slots:
            out.append(name)
            slots.add(s)
        if len(out) == n:
            return out
    raise AssertionError("ran out of names")


def test_a_project_keeps_its_color_whatever_else_is_shown(kit):
    a, b, c = _distinct_names(kit, 3)
    alone = kit.evaluate(COLORS, [a])[a]
    assert kit.evaluate(COLORS, [c, b, a])[a] == alone
    palette = kit.evaluate("TimelineKit.PALETTE")
    assert alone == palette[_slot(kit, a)]


def test_two_names_on_one_slot_get_different_colors(kit):
    by_slot = {}
    for i in range(200):
        name = f"proj{i}"
        by_slot.setdefault(_slot(kit, name), []).append(name)
    first, second = next(v for v in by_slot.values() if len(v) > 1)[:2]
    got = kit.evaluate(COLORS, [second, first])
    assert got[first] != got[second]
    # The name that sorts first keeps the hashed slot.
    assert got[first] == kit.evaluate("TimelineKit.PALETTE")[_slot(kit, first)]


def test_an_unknown_project_is_grey_and_takes_no_slot(kit):
    got = kit.evaluate(COLORS, ["?", "proj0"])
    assert got["?"] == kit.evaluate("TimelineKit.NO_PROJECT")
    assert got["proj0"] == kit.evaluate("TimelineKit.PALETTE")[_slot(kit, "proj0")]
    # Thirteen projects fill all twelve slots, and the thirteenth still gets a color.
    many = kit.evaluate(COLORS, [f"proj{i}" for i in range(13)])
    assert len(set(many.values())) == 12


def test_claude_graph_colors_a_project_by_its_name(browser, kit):
    page = _open(browser, render_html(_doc()))
    try:
        fill = page.locator("rect.seg").first.get_attribute("fill")
        assert fill == kit.evaluate("TimelineKit.PALETTE")[_slot(kit, "repo")]
        assert page.errors == []
    finally:
        page.close()


def test_mark_markup_escapes_what_a_page_adds(kit):
    got = kit.evaluate(
        """() => TimelineKit.markSvg(TimelineKit.bar({x0: 0, x1: 10, cy: 7, color: 'red', style: 'outline'}),
                                    {'data-tip': '"a" <b> & c'})"""
    )
    assert 'stroke="red"' in got
    assert 'data-tip="&quot;a&quot; &lt;b> &amp; c"' in got


def test_id_pills_keep_the_mono_font(browser):
    page = _open(browser, render_html(_doc()))
    try:
        fam = page.evaluate(
            "() => { const t = document.querySelector('g.pill text'); return t && getComputedStyle(t).fontFamily; }"
        )
        assert fam and fam.startswith('"Atkinson Hyperlegible Mono"'), fam
        assert page.errors == []
    finally:
        page.close()


def test_claude_graph_theme_is_the_kit_setting_and_keeps_the_old_choice(browser):
    page = browser.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.add_init_script("localStorage.setItem('claude-graph-theme', 'dark')")
    page.route(
        ORIGIN, lambda route: route.fulfill(body=render_html(_doc()), content_type="text/html")
    )
    page.goto(ORIGIN)
    try:
        assert page.evaluate("document.documentElement.dataset.theme") == "dark"
        assert (
            page.locator("#tk-theme button[aria-pressed='true']").get_attribute("data-value")
            == "dark"
        )
        page.click("#tk-theme button[data-value='auto']")
        assert page.evaluate("document.documentElement.dataset.theme") is None
        assert page.evaluate("localStorage.getItem('timeline-kit-theme')") == "auto"
        assert page.locator("#legend .tk-any").count() == 1
        assert page.errors == []
    finally:
        page.close()


def test_a_legacy_choice_moves_to_the_shared_key(kit):
    kit.evaluate("() => localStorage.setItem('claude-graph-theme', 'dark')")
    assert (
        kit.evaluate("() => TimelineKit.loadSettings({theme: 'claude-graph-theme'}).theme")
        == "dark"
    )
    assert kit.evaluate("() => localStorage.getItem('timeline-kit-theme')") == "dark"


def _ten_days():
    from claude_graph.export import graph_to_doc
    from claude_graph.graph import SessionRecord, build_session_graph

    def rec(i, day):
        a, b = f"2026-07-{day:02d}T09:00:00Z", f"2026-07-{day:02d}T17:00:00Z"
        return SessionRecord(id=f"s{i:07d}", repos=["/x/repo"], start=a, end=b, segments=[(a, b)])

    return graph_to_doc(
        build_session_graph([rec(i, d) for i, d in enumerate(range(1, 11))]), window_total=10
    )


@pytest.mark.parametrize("days", [1, 3, 7])
def test_a_zoom_preset_fits_the_last_days_to_the_view(browser, days):
    page = _open(browser, render_html(_ten_days()))
    page.evaluate(
        "TimelineKit.saveSetting('idle', 'show'); TimelineKit.saveSetting('ends', 'last')"
    )
    page.reload()
    page.click(f"#zpresets button[data-days='{days}']")
    # The moment at the chart's left margin, as seen through the scrolled wrap.
    shown = page.evaluate(
        """() => {
          const wrap = document.getElementById("chartwrap");
          const edge = svg.getBoundingClientRect().left - wrap.getBoundingClientRect().left;
          return (t1 - msAt(LEFT - edge)) / 864e5;
        }"""
    )
    assert shown == pytest.approx(days, rel=0.05)
    assert page.locator("#zpresets button[aria-pressed='true']").get_attribute("data-days") == str(
        days
    )
    page.click("#zin")  # any other zoom leaves the preset
    assert page.locator("#zpresets button[aria-pressed='true']").count() == 0
    assert page.errors == []
    page.close()


def test_a_zoom_preset_squeezes_a_gap_its_start_falls_in(browser):
    """1d starts at 04:00 on the 10th, inside the night before: that night's hours there
    are a collapsed band, so they must not count toward what the view has to fit."""
    from claude_graph.export import graph_to_doc
    from claude_graph.graph import SessionRecord, build_session_graph

    def rec(i, a, b):
        return SessionRecord(id=f"s{i:07d}", repos=["/x/repo"], start=a, end=b, segments=[(a, b)])

    recs = [
        rec(d, f"2026-07-{d:02d}T09:00:00Z", f"2026-07-{d:02d}T17:00:00Z") for d in range(1, 11)
    ]
    recs.append(rec(99, "2026-07-11T03:00:00Z", "2026-07-11T04:00:00Z"))
    page = _open(browser, render_html(graph_to_doc(build_session_graph(recs), window_total=11)))
    page.evaluate(
        "TimelineKit.saveSetting('idle', 'collapse'); TimelineKit.saveSetting('ends', 'last')"
    )
    page.reload()
    page.click("#zpresets button[data-days='1']")
    span, room = page.evaluate(
        """() => [x(t1) - x(t1 - 864e5),
                  document.getElementById("chartwrap").clientWidth - LEFT - RIGHT]"""
    )
    # A moment inside a band sits somewhere across its fixed width, hence the slack.
    assert abs(span - room) <= 30
    assert page.errors == []
    page.close()


# ------------------------------------------------------------------ folding a project
def _fold_page(browser):
    page = _open(browser, render_html(_doc()))
    # The fixture's two sessions are two pane chains of one project, "repo".
    assert page.evaluate("slots.filter(sl => sl.e).length") == 2
    return page


def test_folding_a_project_draws_its_sessions_on_its_header_lane(browser):
    page = _fold_page(browser)
    page.click("#frontier .fgh .ftoggle")
    state = page.evaluate(
        """() => ({
          lanes: shown.map(s => s.lane),
          folded: shown.map(s => s.folded),
          header: slots.findIndex(sl => sl.header),
          rows: document.querySelectorAll('#frontier .fr').length,
          diamonds: svg.querySelectorAll('.fdiamond:not(.hollow)').length,
          spans: svg.querySelectorAll('g.folded .span').length,
          saved: localStorage.getItem('claude-graph-folded'),
        })"""
    )
    assert state["lanes"] == [state["header"]] * 2
    assert state["folded"] == [True, True]
    assert state["rows"] == 0  # its frontier rows go
    assert state["diamonds"] == 1  # one ◆, on the newest session
    assert state["spans"] == 0  # no idle lines on a folded row
    assert state["saved"] == '["repo"]'
    # Remembered across a reload, then undone by the same chip.
    page.reload()
    assert page.evaluate("shown.every(s => s.folded)")
    page.click("#frontier .fgh .ftoggle")
    assert page.evaluate("shown.every(s => !s.folded)")
    assert page.locator("#frontier .fr").count() == 2
    assert page.errors == []
    page.close()


def test_turning_align_off_unfolds_and_turning_it_on_restores(browser):
    page = _fold_page(browser)
    page.click(".ffoldall")
    assert page.evaluate("shown.every(s => s.folded)")
    page.click(".falign")
    assert page.evaluate("shown.every(s => !s.folded && s.lane === s.lane0)")
    # No fold controls without align, nor in the other modes.
    assert page.locator(".ffold, .ffoldall").count() == 0
    page.click(".falign")
    assert page.evaluate("shown.every(s => s.folded)")
    page.click("#frontier .fmode button:has-text('recent')")
    assert page.locator(".ffold, .ffoldall").count() == 0
    assert page.evaluate("shown.every(s => !s.folded)")
    assert page.errors == []
    page.close()


def test_a_folded_row_lists_the_sessions_active_under_the_cursor(browser):
    page = _fold_page(browser)
    page.click("#frontier .fgh .ftoggle")
    # 09:45 falls in both sessions (09:00-10:00 and 09:30-11:00).
    text = page.evaluate(
        """() => {
          const ms = Date.parse('2026-07-01T09:45:00Z');
          const r = svg.getBoundingClientRect();
          foldTip({clientX: r.left + x(ms), clientY: r.top + 40}, 'repo');
          return document.getElementById('tip').innerText;
        }"""
    )
    assert "2 sessions active" in text
    assert "aaaa1111" in text and "bbbb2222" in text
    assert page.errors == []
    page.close()


def test_a_folded_row_leaves_filtered_sessions_out_of_its_list(browser):
    page = _fold_page(browser)
    page.click("#frontier .fgh .ftoggle")
    page.fill("#q", "aaaa1111")
    text = page.evaluate(
        """() => {
          const r = svg.getBoundingClientRect();
          foldTip({clientX: r.left + x(Date.parse('2026-07-01T09:45:00Z')), clientY: r.top + 40}, 'repo');
          return document.getElementById('tip').innerText;
        }"""
    )
    assert "1 session active · 1 faded" in text
    assert "aaaa1111" in text and "bbbb2222" not in text
    # Selecting both sessions in turn leaves at most one pill on the folded row.
    for sid in ["aaaa1111", "bbbb2222"]:
        page.evaluate(f"select('{sid}')")
        assert page.locator("#chart .pill").count() == 0
    assert page.errors == []
    page.close()


def test_the_activity_control_keeps_a_choice_saved_under_its_old_names(browser):
    page = _open(browser, render_html(_doc()))
    labels = page.locator("#wakes button").all_inner_texts()
    assert labels == ["all", "human"]
    page.evaluate("localStorage.setItem('claude-graph-wakes', 'mark')")
    page.reload()
    assert page.locator("#wakes button[aria-pressed='true']").inner_text() == "human"
    page.click("#wakes button[data-wakes='plain']")
    assert page.evaluate("localStorage.getItem('claude-graph-wakes')") == "plain"
    assert page.errors == []
    page.close()


def test_the_detail_names_a_session_as_one_and_links_its_prs(browser):
    page = _open(browser, render_html(_doc()))
    try:
        page.evaluate("select('aaaa1111')")
        assert page.locator("#detail h2").inner_text().split() == ["session", "aaaa1111"]
        link = page.locator("#detail dd a", has_text="o/r#1")
        assert link.get_attribute("href") == "https://github.com/o/r/pull/1"
        assert link.get_attribute("target") == "_blank"
        assert page.errors == []
    finally:
        page.close()
