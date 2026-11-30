"""`--agents`: serve every running session `claude agents --json` lists, from one server.

`/` is an index of the sessions; `/s/<id8>/` is that session's live deck, served by the
same routes single-session `--live` uses (live.make_routes). The deck's URLs are all relative
(`events?t=`, `img/…`, `send?t=`), so mounting it under a prefix needs no change to it.

A deck is built the first time someone opens it, not up front: most sessions on the
list are never looked at, and a build costs up to a second or so. Only MAX_WARM
builders are kept; the least recently opened one is dropped (and rebuilt if reopened),
which bounds the memory the build history holds.
"""

import contextlib
import html
import json
import secrets
import signal
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import sessions
from .live import _STOP_SIGNALS, Builder, _allowed_host, _interrupt, make_routes
from .render_html import THEME_CSS, THEME_HEAD_JS

MAX_WARM = 4
AGENTS_TTL = 5.0  # seconds a `claude agents --json` listing is reused


class Hub:
    def __init__(self, token, port_ref, build_for, reply_for, tailnet_ref):
        self.token, self.port_ref, self.tailnet_ref = token, port_ref, tailnet_ref
        self.build_for, self.reply_for = build_for, reply_for
        self._lock = threading.Lock()
        self._warm: OrderedDict = OrderedDict()  # id8 -> that session's routes
        self._agents, self._agents_at = [], 0.0
        self.error = None  # why the last listing failed, shown on the index

    def agents(self):
        with self._lock:
            if time.monotonic() - self._agents_at > AGENTS_TTL:
                try:
                    r = subprocess.run(
                        ["claude", "agents", "--json"], capture_output=True, text=True, timeout=15
                    )
                    if r.returncode != 0:
                        raise ValueError(f"exit {r.returncode}: {r.stderr.strip()[:200]}")
                    got = json.loads(r.stdout or "[]")
                    if not isinstance(got, list) or not all(isinstance(a, dict) for a in got):
                        raise ValueError("not a list of sessions")
                    self._agents, self.error = got, None
                except (OSError, subprocess.TimeoutExpired, ValueError) as e:
                    # Keep the last listing, and say why it may be stale (a bad JSON
                    # body is a ValueError too).
                    self.error = f"`claude agents --json` failed: {e}"
                self._agents_at = time.monotonic()
            return list(self._agents)

    def routes_for(self, id8):
        """The session's routes, building its Builder on first use; None for an id8 that
        isn't a running session."""
        with self._lock:
            if id8 in self._warm:
                self._warm.move_to_end(id8)
                return self._warm[id8]
        agent = next((a for a in self.agents() if a.get("sessionId", "")[:8] == id8), None)
        if agent is None:
            return None
        path = sessions.resolve_session(agent["sessionId"])
        if path is None:
            return None
        sender, note, check = self.reply_for(path)
        token = self.token
        builder = Builder(
            path, self.build_for(path), img=lambda tool_id, n: f"img/{tool_id}/{n}?t={token}"
        )
        routes = make_routes(
            builder,
            token,
            self.port_ref,
            sender,
            note,
            check,
            self.tailnet_ref[0],
            home=f"../../?t={token}",
        )
        with self._lock:
            self._warm[id8] = routes
            while len(self._warm) > MAX_WARM:
                self._warm.popitem(last=False)
        return routes

    def warm(self):
        with self._lock:
            return list(self._warm)


def _age(ms):
    s = max(0, time.time() - ms / 1000)
    return (
        f"{int(s // 60)}m" if s < 3600 else f"{s / 3600:.1f}h" if s < 86400 else f"{s / 86400:.0f}d"
    )


def index_html(agents, token, warm, error=None):
    order = {"working": 0, "blocked": 1, "done": 2}
    agents = sorted(
        agents, key=lambda a: (order.get(a.get("state"), 3), -(a.get("startedAt") or 0))
    )
    rows = []
    for a in agents:
        id8 = a.get("sessionId", "")[:8]
        state = a.get("state") or a.get("status") or "?"
        kind = a.get("kind", "?")
        proj = Path(a.get("cwd", "")).name
        reply = "replies" if kind == "background" else "read-only"
        rows.append(
            f'<a class="row {html.escape(state)}" href="s/{id8}/?t={token}">'
            f'<span class="st">{html.escape(state)}</span>'
            f'<span class="nm">{html.escape(a.get("name") or id8)}</span>'
            f'<span class="meta">{html.escape(proj)} · {id8} · {_age(a.get("startedAt") or 0)}'
            f" · {reply}{' · warm' if id8 in warm else ''}</span></a>"
        )
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>claude-reel · sessions</title><script>{THEME_HEAD_JS}</script>
<style>{THEME_CSS}
body {{ margin: 0; background: var(--bg); color: var(--ink); font-family: ui-sans-serif, system-ui, sans-serif; }}
main {{ max-width: 760px; margin: 0 auto; padding: calc(24px + env(safe-area-inset-top)) 16px 40px; }}
h1 {{ font-family: ui-monospace, monospace; font-size: 1rem; color: var(--ink); }}
h1 b {{ color: var(--amber); }} h1 span {{ color: var(--muted); font-weight: 400; }}
.row {{ display: grid; grid-template-columns: 74px 1fr; gap: 2px 12px; padding: 12px 14px; margin: 8px 0;
  background: var(--surface); border: 1px solid var(--line); border-radius: 8px; text-decoration: none; color: inherit; }}
.row:hover {{ border-color: var(--amber-d); }}
.st {{ grid-row: span 2; align-self: center; font-family: ui-monospace, monospace; font-size: .72rem;
  text-transform: uppercase; letter-spacing: .1em; color: var(--muted); }}
.working .st {{ color: var(--green); }} .blocked .st {{ color: var(--amber); }}
.nm {{ font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
.err {{ color: var(--red); font-family: ui-monospace, monospace; font-size: .8rem; }}
.meta {{ font-family: ui-monospace, monospace; font-size: .72rem; color: var(--muted); }}
</style></head><body><main>
<h1>claude<b>·</b>reel <span>· {len(agents)} running sessions</span></h1>
{f'<p class="err">{html.escape(error)}</p>' if error else ""}
{"".join(rows) or "<p>No running sessions.</p>"}
</main><script>setTimeout(function(){{ location.reload(); }}, 15000);</script></body></html>"""


def make_index_handler(hub):
    class Index(BaseHTTPRequestHandler):
        def log_message(self, *args):  # the terminal is the user's, not an access log
            pass

        def _deny(self, code, why):
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(why.encode())

        def _route(self, post):
            url = urlsplit(self.path)
            # Every path, a session's included, is gated here first, so an unknown id8
            # says nothing to a request without the token. The session's routes gate
            # again, as they do when served alone.
            if not _allowed_host(self.headers.get("Host", ""), hub.port_ref[0], hub.tailnet_ref[0]):
                return self._deny(403, "bad host\n")
            if not secrets.compare_digest(parse_qs(url.query).get("t", [""])[0], hub.token):
                return self._deny(403, "missing or wrong token\n")
            parts = url.path.split("/", 3)  # '', 's', id8, rest
            if len(parts) == 3 and parts[1] == "s":
                # Without the slash, the deck's relative URLs (events, send, img/…) would
                # resolve against /s/ and miss the session.
                self.send_response(308)
                self.send_header("Location", f"/s/{parts[2]}/?{url.query}")
                self.end_headers()
                return
            if len(parts) >= 3 and parts[1] == "s":
                routes = hub.routes_for(parts[2])
                if routes is None:
                    return self._deny(404, "no such running session\n")
                # The session's routes see the path as if it were mounted at '/'.
                rest = "/" + (parts[3] if len(parts) > 3 else "") + "?" + url.query
                return routes.post(self, rest) if post else routes.get(self, rest)
            if post or url.path != "/":
                return self._deny(404, "not found\n")
            body = index_html(hub.agents(), hub.token, hub.warm(), hub.error).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._route(post=False)

        def do_POST(self):
            self._route(post=True)

    return Index


def serve(build_for, reply_for, port=0, on_ready=None, tailscale=False):
    """Serve until interrupted, as live.serve does. `build_for(path)` makes a session's
    build_deck; `reply_for(path)` its (sender, reply_note, check)."""
    token = secrets.token_urlsafe(16)
    port_ref, tailnet_ref = [port], [None]
    server = ThreadingHTTPServer(("127.0.0.1", port), None)
    port_ref[0] = server.server_address[1]
    old = {}
    if threading.current_thread() is threading.main_thread():
        old = {sig: signal.signal(sig, _interrupt) for sig in _STOP_SIGNALS}
    with contextlib.ExitStack() as stack:
        stack.callback(server.server_close)
        for sig, handler in old.items():
            stack.callback(signal.signal, sig, handler)
        if tailscale:
            from . import tailnet

            tailnet_ref[0] = stack.enter_context(tailnet.expose(port_ref[0]))
        hub = Hub(token, port_ref, build_for, reply_for, tailnet_ref)
        server.RequestHandlerClass = make_index_handler(hub)
        server.daemon_threads = True
        url = f"http://127.0.0.1:{port_ref[0]}/?t={token}"
        ts_url = f"https://{tailnet_ref[0]}:{port_ref[0]}/?t={token}" if tailnet_ref[0] else None
        if on_ready:
            on_ready(url, ts_url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    print("claude-reel: stopped", file=sys.stderr)
