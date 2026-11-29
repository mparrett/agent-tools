"""A static HTML page over the canonical JSON document.

The page embeds the export document verbatim and draws it in the browser, so it
never re-derives lanes, links, or concurrency: like the terminal renderers, it is
one more view over `graph_to_doc`. That keeps the JSON shape the contract — a
consumer that wants a different page (a workstream-grouped one, say) reads the
same document rather than reaching into this module.

Self-contained on purpose: no CDN, no build step, so a page written to disk or
served over a tailnet still draws offline, and the file is the whole artifact.
Session content (prompts, paths) is data, never markup — the script only ever
assigns it through `textContent`, and the embed escapes `<`, `>` and `&` so a
prompt containing `</script>` cannot end the data block early.
"""

import html
import json

_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root {
  --bg: #fbfbfa; --fg: #1f2328; --muted: #6b7280; --rule: #e5e7eb; --panel: #ffffff;
  --span: #d1d5db; --hl: #111827; --sel: #2563eb;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #111315; --fg: #e6e6e6; --muted: #9aa0a6; --rule: #2a2e33; --panel: #181b1f;
    --span: #3a3f45; --hl: #f5f5f5; --sel: #60a5fa;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 14px/1.45 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif; }
header { padding: 16px 20px 8px; }
h1 { font-size: 18px; margin: 0 0 4px; font-weight: 600; }
.sub { color: var(--muted); font-size: 13px; }
.controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 8px 20px; }
.controls input, .controls select, .controls button {
  font: inherit; font-size: 13px; padding: 4px 8px; border: 1px solid var(--rule);
  border-radius: 6px; background: var(--panel); color: var(--fg); }
.controls button { cursor: pointer; }
.legend { display: flex; flex-wrap: wrap; gap: 6px; padding: 0 20px 10px; font-size: 12px; color: var(--muted); }
.legend button { font: inherit; color: inherit; background: transparent; cursor: pointer;
  border: 1px solid var(--rule); border-radius: 999px; padding: 2px 9px; }
.legend button[aria-pressed="true"] { color: var(--fg); border-color: var(--c, var(--sel));
  background: color-mix(in srgb, var(--c, var(--sel)) 18%, transparent); }
.legend .any { border-style: dashed; }
.legend button[data-p]::before { content: ""; display: inline-block; width: 10px; height: 10px;
  border-radius: 2px; margin-right: 5px; vertical-align: -1px; background: var(--c); }
#chartwrap { overflow-x: auto; border-top: 1px solid var(--rule); border-bottom: 1px solid var(--rule); background: var(--panel); }
svg text { fill: var(--muted); font-size: 11px; }
.grid { stroke: var(--rule); }
.span { stroke: var(--span); stroke-width: 2; }
.seg { cursor: pointer; }
.lineage { stroke: var(--muted); stroke-dasharray: 3 3; fill: none; }
.edge { stroke: var(--sel); stroke-width: 1.5; fill: none; opacity: .8; }
.dim { opacity: .18; }
.chosen .seg { stroke: var(--hl); stroke-width: 1.5; }
.label { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 10px; pointer-events: none; }
main { display: grid; grid-template-columns: minmax(0, 1fr) minmax(280px, 380px); gap: 0; }
@media (max-width: 860px) { main { grid-template-columns: 1fr; } }
#list { padding: 8px 20px 24px; }
#detail { padding: 12px 20px; border-left: 1px solid var(--rule); }
@media (max-width: 860px) { #detail { border-left: 0; border-top: 1px solid var(--rule); } }
.row { display: grid; grid-template-columns: 12px 72px 1fr; gap: 8px; padding: 6px 4px;
  border-bottom: 1px solid var(--rule); cursor: pointer; align-items: baseline; }
.row > div, main > * { min-width: 0; }  /* let the ellipsis win over the grid's min-content */
.row:hover { background: color-mix(in srgb, var(--sel) 8%, transparent); }
.row.on { background: color-mix(in srgb, var(--sel) 16%, transparent); }
.dot { width: 10px; height: 10px; border-radius: 50%; background: var(--c); align-self: center; }
.id { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
.meta { color: var(--muted); font-size: 12px; }
.quote { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.daysep { color: var(--muted); font-size: 12px; font-weight: 600; padding: 12px 4px 4px; }
#detail h2 { font-size: 15px; margin: 0 0 6px; font-family: ui-monospace, Menlo, monospace; }
#detail dl { display: grid; grid-template-columns: 84px 1fr; gap: 4px 8px; margin: 8px 0; font-size: 13px; }
#detail dt { color: var(--muted); }
#detail dd { margin: 0; overflow-wrap: anywhere; }
#detail .q { white-space: pre-wrap; font-size: 13px; border-left: 3px solid var(--rule); padding-left: 8px; margin: 8px 0; }
#detail ul { padding-left: 18px; margin: 4px 0; font-size: 13px; }
#detail a { color: var(--sel); cursor: pointer; text-decoration: underline; }
#tip { position: fixed; pointer-events: none; background: var(--panel); color: var(--fg);
  border: 1px solid var(--rule); border-radius: 6px; padding: 6px 8px; font-size: 12px;
  max-width: 360px; box-shadow: 0 4px 16px rgba(0,0,0,.15); display: none; z-index: 10; }
</style>
</head>
<body>
<header>
  <h1>__TITLE__</h1>
  <div class="sub" id="summary"></div>
</header>
<div class="controls">
  <input id="q" type="search" placeholder="filter: id, project, PR, prompt…" size="32">
  <span class="meta">zoom:</span>
  <button id="zin" title="zoom the time axis in">+</button>
  <button id="zout" title="zoom the time axis out">−</button>
  <button id="clear">clear selection</button>
</div>
<div class="legend" id="legend"></div>
<div id="chartwrap"><svg id="chart"></svg></div>
<main>
  <section id="list"></section>
  <aside id="detail"><div class="meta">Select a session in the chart or list.</div></aside>
</main>
<div id="tip"></div>
<script type="application/json" id="doc">__DOC__</script>
<script>
"use strict";
const doc = JSON.parse(document.getElementById("doc").textContent);
const NS = "http://www.w3.org/2000/svg";
const PALETTE = ["#4e79a7","#f28e2b","#59a14f","#e15759","#76b7b2","#edc948","#b07aa1","#ff9da7","#9c755f","#86bc86","#d37295","#8cd17d"];
const LANE_H = 26, TOP = 28, LEFT = 8, RIGHT = 72;

const t = s => (s ? Date.parse(s) : NaN);
const short = id => id.slice(0, 8);
const fmtTime = ms => new Date(ms).toLocaleString([], {month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit"});
const fmtDay = ms => new Date(ms).toLocaleDateString([], {weekday: "short", month: "2-digit", day: "2-digit"});
function fmtDur(ms) {
  const m = Math.round(ms / 60000);
  if (m < 1) return "<1m";
  if (m < 60) return m + "m";
  const h = Math.floor(m / 60);
  return h < 24 ? h + "h" + (m % 60 ? String(m % 60).padStart(2, "0") + "m" : "") : Math.floor(h / 24) + "d" + (h % 24 ? h % 24 + "h" : "");
}
function el(tag, attrs, text) {
  const n = tag.startsWith("svg:") ? document.createElementNS(NS, tag.slice(4)) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
  if (text != null) n.textContent = text;
  return n;
}

// Sessions with any datable activity; undatable ones still appear in the list.
const sessions = doc.sessions.map(s => {
  const segs = (s.segments || []).map(([a, b]) => [t(a), t(b)]).filter(([a, b]) => !isNaN(a) && !isNaN(b));
  const start = !isNaN(t(s.start)) ? t(s.start) : (segs[0] ? segs[0][0] : NaN);
  const endRaw = !isNaN(t(s.end)) ? t(s.end) : (segs.length ? segs[segs.length - 1][1] : start);
  const active = segs.reduce((acc, [a, b]) => acc + (b - a), 0);
  return {...s, segs, startMs: start, endMs: Math.max(endRaw, start), active};
});
const byId = new Map(sessions.map(s => [s.id, s]));
const projects = [...new Set(sessions.map(s => s.project || "?"))].sort();
const color = new Map(projects.map((p, i) => [p, PALETTE[i % PALETTE.length]]));
const neighbors = new Map(sessions.map(s => [s.id, []]));
for (const e of doc.edges) {
  if (neighbors.has(e.a)) neighbors.get(e.a).push({other: e.b, edge: e});
  if (neighbors.has(e.b)) neighbors.get(e.b).push({other: e.a, edge: e});
}

// The window is drawn from activity, not from the session span: a session open for
// weeks would otherwise stretch the axis until the window's real work is a sliver.
const dated = sessions.filter(s => s.segs.length);
// The axis also stops at the window's lower bound when the document has one: older
// segments of a session that is still running would otherwise pull it back weeks.
const ws = t(doc.window_start);
// A loop, not Math.min(...all): spreading every segment as an argument overflows the
// call stack on a whole-store seed document.
let lo = Infinity, hi = -Infinity;
for (const s of dated) for (const [a, b] of s.segs) { if (a < lo) lo = a; if (b > hi) hi = b; }
const anyDated = hi > -Infinity;
const t1 = anyDated ? hi : Date.now();
let t0 = anyDated ? lo : t1 - 864e5;
if (!isNaN(ws) && ws > t0 && ws < t1) t0 = ws;
// Everything drawn uses only in-window activity, clipped at t0, so arcs, lineage hops
// and the jump-to-selection scroll never anchor on a segment left of the axis, and a
// session whose work all predates the window takes no lane.
for (const s of sessions) s.vis = s.segs.filter(([, b]) => b >= t0).map(([a, b]) => [Math.max(a, t0), b]);
const shown = sessions.filter(s => s.vis.length);
let lanes = 1;
for (const s of shown) lanes = Math.max(lanes, s.lane + 1);
let pxPerHour = Math.max(6, Math.min(80, (window.innerWidth - LEFT - RIGHT) / Math.max(1, (t1 - t0) / 36e5)));
let selected = null;

const summary = document.getElementById("summary");
const pk = doc.peak_concurrency || {};
summary.textContent = [
  anyDated ? fmtDay(t0) + " → " + fmtDay(t1) : "no shown activity",
  sessions.length + " sessions" + (doc.window_total && doc.window_total > sessions.length ? " (of " + doc.window_total + " in window)" : ""),
  projects.length + " projects",
  pk.count ? "peak " + pk.count + " active" + (pk.at ? " (" + fmtTime(t(pk.at)) + ")" : "") : null,
  doc.linked_sessions + " linked",
  doc.seed ? "seed " + short(doc.seed) : null,
  doc.query ? "file ~ " + doc.query : null,
].filter(Boolean).join(" · ");

// The legend doubles as the project filter: each chip toggles its project, and with
// none chosen every project shows. Chips rather than <select multiple>, which needs
// modifier keys on desktop and a modal picker on a phone.
const legend = document.getElementById("legend");
const chosenProjects = new Set();
const anyChip = el("button", {class: "any", "aria-pressed": "true", title: "show every project"}, "all");
anyChip.addEventListener("click", () => { chosenProjects.clear(); syncChips(); redraw(); });
legend.append(anyChip);
const chips = projects.map(p => {
  const b = el("button", {"data-p": p, "aria-pressed": "false"}, p);
  b.style.setProperty("--c", color.get(p));
  b.addEventListener("click", () => {
    chosenProjects.has(p) ? chosenProjects.delete(p) : chosenProjects.add(p);
    syncChips(); redraw();
  });
  legend.append(b);
  return b;
});
function syncChips() {
  anyChip.setAttribute("aria-pressed", String(chosenProjects.size === 0));
  for (const b of chips) b.setAttribute("aria-pressed", String(chosenProjects.has(b.dataset.p)));
}

function matches(s) {
  const q = document.getElementById("q").value.trim().toLowerCase();
  if (chosenProjects.size && !chosenProjects.has(s.project || "?")) return false;
  if (!q) return true;
  return [s.id, s.project, s.first_user, ...(s.prs || []), ...(s.branches || [])]
    .some(v => v && String(v).toLowerCase().includes(q));
}

const svg = document.getElementById("chart");
const x = ms => LEFT + (ms - t0) / 36e5 * pxPerHour;
const laneY = lane => TOP + lane * LANE_H;

function drawChart() {
  svg.replaceChildren();
  const width = Math.ceil(x(t1) + RIGHT), height = laneY(lanes) + 8;
  svg.setAttribute("width", width); svg.setAttribute("height", height);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  // Gridlines: every local midnight, plus 6-hour ticks once there's room to read them.
  // Ticks advance by calendar fields, not by fixed milliseconds, so a DST change in
  // the window doesn't slide every later midnight to 23:00.
  const g = el("svg:g");
  const step = pxPerHour * 6 >= 48 ? 6 : 24;
  const d = new Date(t0); d.setHours(0, 0, 0, 0);
  for (; d.getTime() <= t1; step === 24 ? d.setDate(d.getDate() + 1) : d.setHours(d.getHours() + step)) {
    const ms = d.getTime();
    if (ms < t0) continue;
    const isDay = d.getHours() === 0;
    const xx = x(ms);
    g.append(el("svg:line", {x1: xx, x2: xx, y1: 14, y2: height, class: "grid", "stroke-width": isDay ? 1 : .5}));
    const label = isDay ? fmtDay(ms) : String(new Date(ms).getHours()).padStart(2, "0") + ":00";
    g.append(el("svg:text", {x: xx + 3, y: 12}, label));
  }
  svg.append(g);

  const focus = selected ? new Set([selected, ...neighbors.get(selected).map(n => n.other)]) : null;

  // /clear lineage: a dashed hop from the previous member of a pane's chain to the next.
  const chains = new Map();
  for (const s of shown) {
    const root = s.origin || s.id;
    if (!chains.has(root)) chains.set(root, []);
    chains.get(root).push(s);
  }
  for (const members of chains.values()) {
    members.sort((a, b) => a.startMs - b.startMs);
    for (let i = 1; i < members.length; i++) {
      const a = members[i - 1], b = members[i];
      const ya = laneY(a.lane) + LANE_H / 2, yb = laneY(b.lane) + LANE_H / 2;
      const xa = x(a.vis[a.vis.length - 1][1]), xb = x(b.vis[0][0]);
      svg.append(el("svg:path", {d: `M${xa},${ya} C${(xa + xb) / 2},${ya} ${(xa + xb) / 2},${yb} ${xb},${yb}`, class: "lineage" + (focus && !(focus.has(a.id) && focus.has(b.id)) ? " dim" : "")}));
    }
  }

  // A label goes after a session's last segment only when the next session in its
  // lane leaves room for it; otherwise neighbours' ids print on top of each other.
  const labelRoom = new Map();
  const byLane = new Map();
  for (const s of shown) { if (!byLane.has(s.lane)) byLane.set(s.lane, []); byLane.get(s.lane).push(s); }
  for (const ls of byLane.values()) {
    ls.sort((a, b) => a.vis[0][0] - b.vis[0][0]);
    ls.forEach((s, i) => {
      const next = ls[i + 1];
      labelRoom.set(s.id, !next || x(next.vis[0][0]) - x(s.vis[s.vis.length - 1][1]) > 64);
    });
  }

  for (const s of shown) {
    const y = laneY(s.lane) + LANE_H / 2;
    const off = !matches(s) || (focus && !focus.has(s.id));
    const grp = el("svg:g", {class: (off ? "dim" : "") + (s.id === selected ? " chosen" : "")});
    const first = s.vis[0][0], last = s.vis[s.vis.length - 1][1];
    grp.append(el("svg:line", {x1: x(first), x2: x(last), y1: y, y2: y, class: "span"}));
    for (const [a, b] of s.vis) {
      const r = el("svg:rect", {x: x(a), y: y - 7, width: Math.max(2, x(b) - x(a)), height: 14, rx: 3, fill: color.get(s.project || "?"), class: "seg"});
      r.addEventListener("mousemove", ev => tip(ev, s));
      r.addEventListener("mouseleave", () => tip(null));
      r.addEventListener("click", () => select(s.id));
      grp.append(r);
    }
    if (labelRoom.get(s.id) || s.id === selected) grp.append(el("svg:text", {x: x(last) + 4, y: y + 3.5, class: "label"}, short(s.id)));
    svg.append(grp);
  }

  // Edges of the selection: arcs from it to every session it shares an artifact with.
  if (selected && byId.get(selected).vis.length) {
    const s = byId.get(selected);
    const sx = x(s.vis[0][0]), sy = laneY(s.lane) + LANE_H / 2;
    for (const {other} of neighbors.get(selected)) {
      const o = byId.get(other);
      if (!o || !o.vis.length) continue;
      const ox = x(o.vis[0][0]), oy = laneY(o.lane) + LANE_H / 2;
      const lift = Math.min(60, 10 + Math.abs(ox - sx) / 8);
      svg.append(el("svg:path", {d: `M${sx},${sy} Q${(sx + ox) / 2},${Math.min(sy, oy) - lift} ${ox},${oy}`, class: "edge"}));
    }
  }
}

const tipEl = document.getElementById("tip");
function tip(ev, s) {
  if (!ev) { tipEl.style.display = "none"; return; }
  tipEl.replaceChildren(
    el("div", {class: "id"}, short(s.id) + " · " + (s.project || "?")),
    el("div", {class: "meta"}, fmtTime(s.startMs) + " · active " + fmtDur(s.active) + " · ~" + s.turns + "t"),
    el("div", {}, (s.first_user || "").slice(0, 160)),
  );
  tipEl.style.display = "block";
  tipEl.style.left = Math.min(ev.clientX + 12, window.innerWidth - 372) + "px";
  tipEl.style.top = (ev.clientY + 14) + "px";
}

const list = document.getElementById("list");
function drawList() {
  list.replaceChildren();
  let day = null;
  const rows = sessions.filter(matches).sort((a, b) => (b.endMs || 0) - (a.endMs || 0));
  for (const s of rows) {
    const d = isNaN(s.endMs) ? "undated" : fmtDay(s.endMs);
    if (d !== day) { list.append(el("div", {class: "daysep"}, d)); day = d; }
    const row = el("div", {class: "row" + (s.id === selected ? " on" : "")});
    const dot = el("span", {class: "dot"}); dot.style.setProperty("--c", color.get(s.project || "?"));
    const body = el("div");
    const links = neighbors.get(s.id).length;
    body.append(
      el("div", {class: "meta"}, [s.project || "?", isNaN(s.endMs) ? null : "last " + fmtTime(s.endMs), "active " + fmtDur(s.active), "~" + s.turns + "t", links ? links + " linked" : null, s.origin ? "↺ from " + short(s.origin) : null].filter(Boolean).join(" · ")),
      el("div", {class: "quote"}, s.first_user || ""),
    );
    row.append(dot, el("span", {class: "id"}, short(s.id)), body);
    row.addEventListener("click", () => select(s.id));
    list.append(row);
  }
  if (!rows.length) list.append(el("div", {class: "meta"}, "No sessions match."));
}

const detail = document.getElementById("detail");
function drawDetail() {
  detail.replaceChildren();
  if (!selected) { detail.append(el("div", {class: "meta"}, "Select a session in the chart or list.")); return; }
  const s = byId.get(selected);
  detail.append(el("h2", {}, s.id));
  const dl = el("dl");
  const add = (k, v) => { if (v) dl.append(el("dt", {}, k), el("dd", {}, v)); };
  add("project", s.project);
  add("first", isNaN(s.startMs) ? null : fmtTime(s.startMs));
  add("last", isNaN(s.endMs) ? null : fmtTime(s.endMs));
  add("active", fmtDur(s.active) + " in " + s.segs.length + " segment" + (s.segs.length === 1 ? "" : "s"));
  add("turns", "~" + s.turns);
  add("lane", String(s.lane));
  add("cleared from", s.origin ? short(s.origin) : null);
  add("PRs", (s.prs || []).join(", "));
  add("branches", (s.branches || []).join(", "));
  add("repos", (s.repos || []).join(", "));
  add("files", s.files && s.files.length ? s.files.length + " edited" : null);
  add("subagents", s.subagents && s.subagents.length ? String(s.subagents.length) : null);
  detail.append(dl);
  if (s.first_user) detail.append(el("div", {class: "q"}, s.first_user));
  const ns = neighbors.get(s.id);
  if (ns.length) {
    detail.append(el("div", {class: "meta"}, "Shares artifacts with"));
    const ul = el("ul");
    for (const {other, edge} of ns) {
      const li = el("li");
      const a = el("a", {}, short(other)); a.addEventListener("click", () => select(other));
      const arts = edge.artifacts.map(([k, v]) => k + " " + v.split("/").slice(-2).join("/"));
      li.append(a, document.createTextNode((edge.concurrent ? " · concurrent" : "") + " · " + arts.slice(0, 3).join(", ") + (arts.length > 3 ? " +" + (arts.length - 3) : "")));
      ul.append(li);
    }
    detail.append(ul);
  }
}

function select(id) {
  selected = selected === id ? null : id;
  redraw();
  if (selected) {
    const s = byId.get(selected);
    if (s.vis.length) {
      const wrap = document.getElementById("chartwrap");
      const sx = x(s.vis[0][0]);
      if (sx < wrap.scrollLeft || sx > wrap.scrollLeft + wrap.clientWidth) wrap.scrollLeft = sx - 40;
    }
  }
}
function redraw() { drawChart(); drawList(); drawDetail(); }

document.getElementById("q").addEventListener("input", redraw);
document.getElementById("clear").addEventListener("click", () => { selected = null; redraw(); });
function zoom(f) {
  const wrap = document.getElementById("chartwrap");
  const mid = (wrap.scrollLeft + wrap.clientWidth / 2 - LEFT) / pxPerHour;
  pxPerHour = Math.max(2, Math.min(400, pxPerHour * f));
  drawChart();
  wrap.scrollLeft = mid * pxPerHour + LEFT - wrap.clientWidth / 2;
}
document.getElementById("zin").addEventListener("click", () => zoom(1.5));
document.getElementById("zout").addEventListener("click", () => zoom(1 / 1.5));
if (doc.seed && byId.has(doc.seed)) selected = doc.seed;
redraw();
document.getElementById("chartwrap").scrollLeft = 1e9;  // land on the most recent work
</script>
</body>
</html>
"""


def _embed(doc) -> str:
    """The document as JSON that is safe inside a <script> element: `<`, `>` and `&`
    become JSON escapes, which JSON.parse reads back unchanged."""
    raw = json.dumps(doc, ensure_ascii=False)
    return raw.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def render_html(doc, *, title="claude-graph timeline") -> str:
    """The whole page, as one string."""
    return _TEMPLATE.replace("__TITLE__", html.escape(title)).replace("__DOC__", _embed(doc))
