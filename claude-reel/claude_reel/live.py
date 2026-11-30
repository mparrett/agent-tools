"""Live mode: serve one session's deck and push its tail as the transcript grows.

A stdlib HTTP server on 127.0.0.1. `GET /` is the deck; `GET /events` is a
server-sent-event stream that sends the slides which changed since the last
build; `POST /send` types a reply into the session (see send.py), when it is a
background session. The transcript is polled rather than watched: stdlib has no file watcher,
and one stat a second is nothing.

Every request must carry the token the server printed. The page shows a session's
whole transcript, so without one any other page on this machine could read it.
The Host check stops DNS rebinding, where a hostile domain resolves to 127.0.0.1
and its pages count as same-origin with this server.
"""

import contextlib
import hashlib
import html as htmllib
import json
import re
import secrets
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from .render_html import render, render_parts
from .send import SendError
from .shots import Shots

POLL_SECONDS = 1.0
# An SSE comment line, so a client that went away is noticed on the next write.
HEARTBEAT_SECONDS = 15.0
HISTORY = 16


class Builder:
    """Builds the deck for the transcript's current state, once per change.

    `build_deck` is the CLI's own extract → filter → curate pipeline, so the live
    deck is the one a plain run would write. Builds are shared across connections
    and keyed on the file's (size, mtime).
    """

    def __init__(self, path: Path, build_deck, img=None):
        self.path = path
        self.build_deck = build_deck
        self.img = img
        self._lock = threading.Lock()
        self._key = None
        self._built = None
        # Recent builds' slides by version, so a stream can diff against the build
        # its page was rendered from (or the last it saw, after a reconnect).
        self._history: dict = {}
        # Chip bodies kept off the page (render_html._lazy), by content hash, with the
        # keys each recent build used, so a page from an older build can still fill.
        self._bodies: dict = {}
        self._body_keys: dict = {}
        self._text: dict = {}  # key -> the body's lowercased text, for find
        self.error = None

    def stamp(self):
        st = self.path.stat()
        return (st.st_size, st.st_mtime_ns)

    def current(self):
        """(version, deck, slides_html, session_html) for the file as it is now.

        A failed build keeps the last good one: live mode is the one place the
        pipeline sees half-written turns, and a transcript can move or vanish. The
        next poll retries. With no good build yet, the error propagates.
        """
        with self._lock:
            try:
                key = self.stamp()
                if key == self._key:
                    return self._built
                deck = self.build_deck()
                keys = set()
                slides, session = render_parts(deck, self.img, self._stasher(keys))
            except Exception as e:
                if self._built is None:
                    raise
                if repr(e) != self.error:
                    print(
                        f"claude-reel: rebuild failed, showing the last good one: {e!r}",
                        file=sys.stderr,
                        flush=True,
                    )
                self.error = repr(e)
                return self._built
            self.error = None
            version = f"{key[0]}-{key[1]}"
            self._key, self._built = key, (version, deck, slides, session)
            self._history[version] = slides
            self._body_keys[version] = keys
            while len(self._history) > HISTORY:
                self._history.pop(next(iter(self._history)))
            while len(self._body_keys) > HISTORY:
                self._body_keys.pop(next(iter(self._body_keys)))
            live = set().union(*self._body_keys.values())
            for k in [k for k in self._bodies if k not in live]:
                del self._bodies[k]
                self._text.pop(k, None)
            return self._built

    def _stasher(self, keys):
        def stash(body_html):
            key = hashlib.sha1(body_html.encode()).hexdigest()[:16]
            self._bodies[key] = body_html
            keys.add(key)
            return key

        return stash

    def stash(self, body_html):
        """For a page rendered from the current build: the same bodies, so the same
        keys, already stored."""
        with self._lock:
            key = hashlib.sha1(body_html.encode()).hexdigest()[:16]
            self._bodies.setdefault(key, body_html)
            return key

    def body(self, key):
        with self._lock:
            return self._bodies.get(key)

    def find(self, query):
        """Keys of the kept-back bodies whose text contains `query` (lowercased)."""
        with self._lock:
            out = []
            for k, h in self._bodies.items():
                t = self._text.get(k)
                if t is None:
                    t = self._text[k] = htmllib.unescape(re.sub(r"<[^>]+>", "", h)).lower()
                if query in t:
                    out.append(k)
            return out

    def slides_at(self, version):
        """A recent build's slides, or None once it has aged out."""
        with self._lock:
            return self._history.get(version)


def diff(old: list, new: list) -> list:
    """The slides to send: every index whose HTML changed, plus any new ones."""
    return [{"i": i, "html": h} for i, h in enumerate(new) if i >= len(old) or old[i] != h]


def _split_host(host: str):
    name, sep, p = (host or "").rpartition(":")
    if not sep or not p.isdigit():
        return host or "", None
    return name, p


def _allowed_host(host: str, port: int, tailnet: str | None = None) -> bool:
    """Loopback or *.localhost, on this port or none (a local proxy drops it); or, with
    --tailscale, this machine's tailnet name, which `tailscale serve` maps to the same
    port number."""
    name, p = _split_host(host)
    if p is not None and p != str(port):
        return False
    if tailnet and name == tailnet:
        return True
    return name in ("127.0.0.1", "localhost") or name.endswith(".localhost")


# A reply is a message, not a document; this is generous and stops a runaway body.
MAX_REPLY_BYTES = 64 * 1024


def make_routes(
    builder: Builder,
    token: str,
    port_ref: list,
    sender=None,
    reply_note=None,
    check=None,
    tailnet: str | None = None,
    home: str | None = None,
):
    """One session's routes, as `get(h)` and `post(h)` over a request handler `h`, so the
    single-session server and the multi-session index (which mounts each session under
    /s/<id8>/ and passes the rest of the path) share them. `home` is the deck's link back
    to that index, if any.
    `sender(text)` delivers a reply and returns whether the session has recorded it
    yet (raising send.SendError when it can't deliver);
    without one there is no reply bar, and `reply_note` says why. `check` names where
    to look when a reply is never recorded (the session's attach command)."""

    shots = Shots(builder.path)

    def deny(h, code, why):
        h.send_response(code)
        h.send_header("Content-Type", "text/plain; charset=utf-8")
        h.end_headers()
        h.wfile.write(why.encode())

    def get(h, path):
        url = urlsplit(path)
        if not _allowed_host(h.headers.get("Host", ""), port_ref[0], tailnet):
            return deny(h, 403, "bad host\n")
        if not secrets.compare_digest(parse_qs(url.query).get("t", [""])[0], token):
            return deny(h, 403, "missing or wrong token\n")
        if url.path == "/":
            return page(h)
        if url.path.startswith("/img/"):
            return image(h, url.path)
        if url.path.startswith("/body/"):
            return body(h, url.path[len("/body/") :])
        if url.path == "/find":
            _ensure_built()
            q = parse_qs(url.query).get("q", [""])[0].lower()
            return send_json(h, 200, {"keys": builder.find(q) if q else []})
        if url.path == "/events":
            # EventSource reconnects to the same URL, so `v` is the page's first
            # build; Last-Event-ID is the last one this browser applied.
            since = h.headers.get("Last-Event-ID") or parse_qs(url.query).get("v", [""])[0]
            return events(h, since)
        return deny(h, 404, "not found\n")

    def send_json(h, code, obj):
        body = json.dumps(obj).encode()
        h.send_response(code)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    def post(h, path):
        url = urlsplit(path)
        host = h.headers.get("Host", "")
        if not _allowed_host(host, port_ref[0], tailnet):
            return send_json(h, 403, {"error": "bad host"})
        if not secrets.compare_digest(parse_qs(url.query).get("t", [""])[0], token):
            return send_json(h, 403, {"error": "missing or wrong token"})
        if url.path != "/send":
            return send_json(h, 404, {"error": "not found"})
        # This route types into an agent with a shell, so it is held tighter than
        # the reads: the request must come from this page's own origin, and a JSON
        # body means a cross-site form can't send it without a CORS preflight,
        # which nothing here answers.
        # The tailnet page is HTTPS: `tailscale serve` terminates TLS in front of us.
        scheme = "https" if tailnet and _split_host(host)[0] == tailnet else "http"
        if h.headers.get("Origin") != f"{scheme}://{host}":
            return send_json(h, 403, {"error": "bad origin"})
        if not h.headers.get("Content-Type", "").startswith("application/json"):
            return send_json(h, 415, {"error": "send JSON"})
        if sender is None:
            return send_json(h, 409, {"error": reply_note or "replies are off"})
        try:
            n = int(h.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0:  # read(-1) would wait for the client to hang up
            return send_json(h, 400, {"error": "bad Content-Length"})
        if n > MAX_REPLY_BYTES:
            return send_json(h, 413, {"error": "reply too long"})
        try:
            text = json.loads(h.rfile.read(n) or b"{}").get("text", "")
        except (ValueError, AttributeError):  # bad JSON or bad UTF-8, or not an object
            return send_json(h, 400, {"error": "bad JSON"})
        if not isinstance(text, str) or not text.strip():
            return send_json(h, 400, {"error": "nothing to send"})
        try:
            recorded = sender(text)
        except SendError as e:
            return send_json(h, 502, {"error": str(e)})
        # Only an explicit False is pending: a sender that returns nothing delivered.
        if recorded is False:
            return send_json(h, 200, {"ok": True, "pending": True, "check": check})
        return send_json(h, 200, {"ok": True, "pending": False})

    def page(h):
        try:
            version, deck, _, _ = builder.current()
        except Exception as e:  # no good build yet: say so rather than hang up
            return deny(h, 500, f"claude-reel: can't build the deck: {e!r}\n")
        body = render(
            deck,
            live_events=f"events?t={token}&v={version}",
            live_send=f"send?t={token}" if sender else None,
            reply_note=reply_note,
            img=builder.img,
            lazy=builder.stash,
            home=home,
        ).encode()
        h.send_response(200)
        h.send_header("Content-Type", "text/html; charset=utf-8")
        h.send_header("Cache-Control", "no-store")
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    def _ensure_built():
        # The bodies a page holds back come from a build. Under --agents a session's
        # Builder can be dropped and remade while its tab stays open, and the new one
        # has built nothing until something asks; a cheap stat once it has.
        try:
            builder.current()
        except Exception:
            pass  # no good build: the lookup below finds nothing and says so

    def body(h, key):
        _ensure_built()
        got = builder.body(key)
        if got is None:
            return deny(h, 404, "no such chip body\n")
        data = got.encode()
        h.send_response(200)
        h.send_header("Content-Type", "text/html; charset=utf-8")
        h.send_header("X-Content-Type-Options", "nosniff")
        # Keyed by a hash of its content, so a key always means the same bytes.
        h.send_header("Cache-Control", "private, max-age=86400, immutable")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        try:
            h.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def image(h, path):
        _, _, tool_id, n = (path.split("/") + [""])[:4]
        # isascii too: isdigit() accepts '²', which int() then refuses.
        got = shots.get(tool_id, int(n)) if n.isascii() and n.isdigit() else None
        if got is None:
            return deny(h, 404, "no such image\n")
        data, ctype = got
        h.send_response(200)
        h.send_header("Content-Type", ctype)
        h.send_header("X-Content-Type-Options", "nosniff")
        # A tool result never changes, so the browser can keep it.
        h.send_header("Cache-Control", "private, max-age=86400, immutable")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        try:
            h.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def events(h, since):
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        # Diff against the build the browser holds, so a change landing between
        # the page load (or a dropped connection) and this one still arrives.
        # Aged out, or unknown: resend everything.
        sent = builder.slides_at(since) or []
        sent_version, last_write = None, time.monotonic()
        try:
            while True:
                # Cheap when nothing changed: a stat, and the cached build.
                version, _, slides, session = builder.current()
                if version != sent_version:
                    msg = {
                        "changed": diff(sent, slides),
                        "count": len(slides),
                        "session": session,
                    }
                    h.wfile.write(f"id: {version}\ndata: {json.dumps(msg)}\n\n".encode())
                    h.wfile.flush()
                    sent, sent_version, last_write = slides, version, time.monotonic()
                elif time.monotonic() - last_write > HEARTBEAT_SECONDS:
                    h.wfile.write(b": hb\n\n")
                    h.wfile.flush()
                    last_write = time.monotonic()
                time.sleep(POLL_SECONDS)
        except (BrokenPipeError, ConnectionResetError):
            return

    return SimpleNamespace(get=get, post=post)


def make_handler(*args, **kwargs):
    """A request handler class serving one session at '/' (see make_routes)."""
    routes = make_routes(*args, **kwargs)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # the terminal is the user's, not an access log
            pass

        def do_GET(self):
            routes.get(self, self.path)

        def do_POST(self):
            routes.post(self, self.path)

    return Handler


_STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)


def _interrupt(signum, frame):
    # The first signal starts the shutdown; later ones are ignored so they can't cut the
    # cleanup short. They come in pairs: the `claude-reel` script runs under uv, which
    # forwards a signal it gets to this process, and `pkill -f` or Ctrl+C reaches both.
    for sig in _STOP_SIGNALS:
        signal.signal(sig, signal.SIG_IGN)
    raise KeyboardInterrupt


def serve(
    path: Path,
    build_deck,
    port: int = 0,
    on_ready=None,
    sender=None,
    reply_note=None,
    check=None,
    tailscale: bool = False,
):
    """Serve until interrupted. `on_ready(url, tailnet_url)` runs once the port is bound
    (and, with `tailscale`, mapped on the tailnet; tailnet_url is None otherwise)."""
    token = secrets.token_urlsafe(16)
    builder = Builder(path, build_deck, img=lambda tool_id, n: f"img/{tool_id}/{n}?t={token}")
    port_ref = [port]
    tailnet_ref = [None]
    server = ThreadingHTTPServer(("127.0.0.1", port), None)
    port_ref[0] = server.server_address[1]
    # SIGTERM (a plain `kill`) unwinds like Ctrl+C, so the tailnet mapping comes down too.
    # Python only lets the main thread install a handler.
    old = {}
    if threading.current_thread() is threading.main_thread():
        old = {sig: signal.signal(sig, _interrupt) for sig in _STOP_SIGNALS}
    with contextlib.ExitStack() as stack:
        # Registered first so they run last: the socket closes and the signal handlers go
        # back to what they were however the block ends, including a failed tailnet setup.
        stack.callback(server.server_close)
        for sig, handler in old.items():
            stack.callback(signal.signal, sig, handler)
        if tailscale:
            from . import tailnet

            tailnet_ref[0] = stack.enter_context(tailnet.expose(port_ref[0]))
        server.RequestHandlerClass = make_handler(
            builder, token, port_ref, sender, reply_note, check, tailnet_ref[0]
        )
        server.daemon_threads = True
        url = f"http://127.0.0.1:{port_ref[0]}/?t={token}"
        ts_url = f"https://{tailnet_ref[0]}:{port_ref[0]}/?t={token}" if tailnet_ref[0] else None
        if on_ready:
            on_ready(url, ts_url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return server
