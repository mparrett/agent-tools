"""--agents: one server, an index of `claude agents --json`, each session's deck under
/s/<id8>/. Synthetic transcripts and a faked listing; no store, no `claude`."""

import http.client
import json
import subprocess
import threading
from http.server import ThreadingHTTPServer

import pytest
from claude_reel import multi
from claude_reel.curate import curate
from claude_reel.extract import extract

IDS = ["aaaa1111-0000", "bbbb2222-0000", "cccc3333-0000"]


def _transcript(path, words):
    ts = "2026-11-24T12:00:00Z"
    lines = [
        {
            "type": "user",
            "timestamp": ts,
            "message": {"role": "user", "content": f"{words} please"},
        },
        {
            "type": "assistant",
            "timestamp": ts,
            "message": {
                "role": "assistant",
                "model": "m",
                "content": [
                    {"type": "thinking", "thinking": f"thinking about {words}"},
                    {"type": "text", "text": words},
                ],
            },
        },
    ]
    path.write_text("".join(json.dumps(x) + "\n" for x in lines))


@pytest.fixture
def hub(tmp_path, monkeypatch):
    paths = {}
    for i, sid in enumerate(IDS):
        paths[sid] = tmp_path / f"{sid}.jsonl"
        _transcript(paths[sid], f"session number {i}")
    listing = [
        {
            "sessionId": IDS[0],
            "kind": "background",
            "name": "first <b>job</b>",
            "cwd": "/x/proj",
            "state": "working",
            "startedAt": 0,
        },
        {
            "sessionId": IDS[1],
            "kind": "interactive",
            "name": "second",
            "cwd": "/x/proj",
            "state": "done",
            "startedAt": 0,
        },
        {
            "sessionId": IDS[2],
            "kind": "background",
            "name": "third",
            "cwd": "/x/proj",
            "state": "blocked",
            "startedAt": 0,
        },
    ]
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(listing), stderr="")

    monkeypatch.setattr(multi.subprocess, "run", fake_run)
    monkeypatch.setattr(multi.sessions, "resolve_session", lambda sid: paths.get(sid))
    sent = []

    def reply_for(path):
        if path == paths[IDS[1]]:
            return None, "Replies need a background session; this one is interactive.", None
        return (lambda text: sent.append((path.stem, text))), None, "`claude attach x`"

    port = [0]
    h = multi.Hub("tok", port, lambda p: lambda: curate(extract(p)), reply_for, [None])
    srv = ThreadingHTTPServer(("127.0.0.1", 0), multi.make_index_handler(h))
    srv.daemon_threads = True
    port[0] = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield h, port[0], sent, calls, listing
    srv.shutdown()
    srv.server_close()


def _req(port, path, method="GET", body=None, headers=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    hdrs = {"Host": host or f"127.0.0.1:{port}", **(headers or {})}
    c.request(method, path, body=body, headers=hdrs)
    r = c.getresponse()
    return r.status, r.read().decode()


def test_every_path_wants_the_token_and_host_before_saying_anything(hub):
    _, port, *_ = hub
    assert _req(port, "/")[0] == 403
    assert _req(port, "/?t=tok", host=f"evil.example:{port}")[0] == 403
    # An unknown session is a 404 only to someone holding the token.
    assert _req(port, "/s/zzzzzzzz/")[0] == 403
    assert _req(port, "/s/zzzzzzzz/?t=tok")[0] == 404
    assert _req(port, f"/s/{IDS[0][:8]}/?t=nope")[0] == 403
    assert _req(port, "/elsewhere?t=tok")[0] == 404


def test_the_index_lists_the_running_sessions_with_what_each_allows(hub):
    _, port, *_ = hub
    status, page = _req(port, "/?t=tok")
    assert status == 200 and "3 running sessions" in page
    assert f'href="s/{IDS[0][:8]}/?t=tok"' in page
    assert "first &lt;b&gt;job&lt;/b&gt;" in page  # names are the session's, escaped
    # working first, then blocked, then done
    assert page.index("first &lt;b&gt;") < page.index(">third<") < page.index(">second<")
    assert page.count("· replies") == 2 and page.count("· read-only") == 1


def test_a_session_deck_is_built_when_opened_and_links_home(hub):
    h, port, *_ = hub
    assert h.warm() == []  # the index alone builds nothing
    status, page = _req(port, f"/s/{IDS[0][:8]}/?t=tok")
    assert status == 200 and "session number 0" in page
    assert 'href="../../?t=tok"' in page  # the deck's way back to the index
    assert h.warm() == [IDS[0][:8]]
    # The deck's own routes work under the prefix: its relative URLs resolve there.
    status, body = _req(port, f"/s/{IDS[0][:8]}/find?t=tok&q=x")
    assert status == 200 and json.loads(body) == {"keys": []}


def test_only_the_most_recently_opened_decks_stay_warm(hub, monkeypatch):
    h, port, *_ = hub
    monkeypatch.setattr(multi, "MAX_WARM", 2)
    for sid in IDS:
        assert _req(port, f"/s/{sid[:8]}/?t=tok")[0] == 200
    assert h.warm() == [IDS[1][:8], IDS[2][:8]]
    _req(port, f"/s/{IDS[1][:8]}/?t=tok")  # reopening moves it to the newest end
    assert h.warm() == [IDS[2][:8], IDS[1][:8]]


def test_a_reply_goes_to_the_session_whose_deck_sent_it(hub):
    _, port, sent, *_ = hub
    origin = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
    body = json.dumps({"text": "hi there"})
    status, out = _req(port, f"/s/{IDS[2][:8]}/send?t=tok", "POST", body, origin)
    assert status == 200 and json.loads(out)["ok"]
    assert sent == [(IDS[2], "hi there")]
    # The same origin rule as a single-session server.
    bad = {**origin, "Origin": "http://evil.example"}
    assert _req(port, f"/s/{IDS[2][:8]}/send?t=tok", "POST", body, bad)[0] == 403
    # An interactive session has no reply bar, and its /send says why.
    status, out = _req(port, f"/s/{IDS[1][:8]}/send?t=tok", "POST", body, origin)
    assert status == 409 and "interactive" in json.loads(out)["error"]
    assert len(sent) == 1


def test_a_failed_listing_keeps_the_last_and_says_why(hub, monkeypatch):
    h, port, _, calls, _ = hub
    assert "3 running sessions" in _req(port, "/?t=tok")[1]

    def broken(argv, **kw):
        raise FileNotFoundError("claude")

    monkeypatch.setattr(multi.subprocess, "run", broken)
    monkeypatch.setattr(multi, "AGENTS_TTL", 0)
    page = _req(port, "/?t=tok")[1]
    assert "3 running sessions" in page and "failed" in page


def test_the_listing_is_reused_for_a_few_seconds(hub):
    _, port, _, calls, _ = hub
    for _ in range(3):
        _req(port, "/?t=tok")
    assert len(calls) == 1


def test_agents_refuses_a_session_or_a_written_deck():
    from claude_reel.cli import main

    for argv in (["--agents", "abc"], ["--agents", "--live"], ["--agents", "-o", "x.html"]):
        with pytest.raises(SystemExit) as e:
            main(argv)
        assert e.value.code == 2


def test_a_tab_open_on_an_evicted_deck_still_gets_its_bodies_and_finds(hub, monkeypatch):
    from claude_reel import render_html

    h, port, *_ = hub
    monkeypatch.setattr(render_html, "LAZY_MIN", 10)  # every chip body is held back
    monkeypatch.setattr(multi, "MAX_WARM", 1)
    first = f"/s/{IDS[0][:8]}/"
    page = _req(port, first + "?t=tok")[1]
    import re

    keys = re.findall(r'data-body="([0-9a-f]{16})"', page)
    assert keys
    _req(port, f"/s/{IDS[2][:8]}/?t=tok")  # evicts the first deck's builder
    assert h.warm() == [IDS[2][:8]]
    # The first tab asks for a body and searches: a fresh builder must answer both.
    status, body = _req(port, f"{first}body/{keys[0]}?t=tok")
    assert status == 200 and body
    status, out = _req(port, f"{first}find?t=tok&q=session")
    assert status == 200 and json.loads(out)["keys"]


def test_a_listing_that_fails_quietly_is_still_a_failure(hub, monkeypatch):
    _, port, *_ = hub
    assert "3 running sessions" in _req(port, "/?t=tok")[1]
    monkeypatch.setattr(multi, "AGENTS_TTL", 0)
    for out in (
        subprocess.CompletedProcess([], 1, stdout="", stderr="unknown command agents"),
        subprocess.CompletedProcess([], 0, stdout='{"agents": []}', stderr=""),
    ):
        monkeypatch.setattr(multi.subprocess, "run", lambda argv, out=out, **kw: out)
        page = _req(port, "/?t=tok")[1]
        assert "3 running sessions" in page and "failed" in page


def test_a_session_path_without_its_slash_redirects_to_it(hub):
    _, port, *_ = hub
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("GET", f"/s/{IDS[0][:8]}?t=tok", headers={"Host": f"127.0.0.1:{port}"})
    r = c.getresponse()
    assert r.status == 308 and r.getheader("Location") == f"/s/{IDS[0][:8]}/?t=tok"
    assert _req(port, f"/s/{IDS[0][:8]}")[0] == 403  # still gated first
