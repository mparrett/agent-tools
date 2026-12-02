"""The timeline kit workstream's page shares with claude-graph's.

claude-graph holds the canonical kit; workstream ships a copy because the two
packages install separately and each page must be self-contained. The copy is only
worth having while it is identical, which is what the first test is for.

The browser test is skipped without playwright; `just test` runs it with it.
"""

from datetime import datetime, timezone
from pathlib import Path

import pytest

from workstream import timeline

PKG = Path(timeline.__file__).parent
CANON = Path(__file__).resolve().parents[2] / "claude-graph" / "claude_graph"


@pytest.mark.parametrize("name", ["timeline_kit.js", "timeline_kit.css"])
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


def test_page_collapses_the_quiet_stretch_between_sessions():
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
