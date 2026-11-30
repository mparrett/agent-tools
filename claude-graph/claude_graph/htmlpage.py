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
<script>
// Apply a saved theme before first paint; the main script runs after the embedded
// document is parsed, which on a big page is long enough to flash the other theme.
try {
  const th = localStorage.getItem("claude-graph-theme");
  if (th === "light" || th === "dark") document.documentElement.dataset.theme = th;
} catch (e) { /* storage blocked: auto until the toggle is used */ }
</script>
<style>
:root {
  --bg: #fbfbfa; --fg: #1f2328; --muted: #6b7280; --rule: #e5e7eb; --panel: #ffffff;
  --span: #d1d5db; --hl: #111827; --sel: #2563eb;
}
/* The theme toggle sets data-theme; "auto" removes it and the OS preference decides. */
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #111315; --fg: #e6e6e6; --muted: #9aa0a6; --rule: #2a2e33; --panel: #181b1f;
    --span: #3a3f45; --hl: #f5f5f5; --sel: #60a5fa;
  }
}
:root[data-theme="dark"] {
  --bg: #111315; --fg: #e6e6e6; --muted: #9aa0a6; --rule: #2a2e33; --panel: #181b1f;
  --span: #3a3f45; --hl: #f5f5f5; --sel: #60a5fa;
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 14px/1.45 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif; }
header { padding: 16px 20px 8px; display: flex; justify-content: space-between;
  align-items: flex-start; gap: 12px; }
h1 { font-size: 18px; margin: 0 0 4px; font-weight: 600; }
.sub { color: var(--muted); font-size: 13px; }
.controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 8px 20px; }
.controls .zoom { margin-left: auto; display: inline-flex; gap: 8px; align-items: center; }
.controls input, .controls select, .controls button {
  font: inherit; font-size: 13px; padding: 4px 8px; border: 1px solid var(--rule);
  border-radius: 6px; background: var(--panel); color: var(--fg); }
.controls button { cursor: pointer; }
.legend { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; padding: 0 20px 10px; font-size: 12px; color: var(--muted); }
.legend button { font: inherit; color: inherit; background: transparent; cursor: pointer;
  border: 1px solid var(--rule); border-radius: 999px; padding: 2px 9px; }
.legend button[aria-pressed="true"] { color: var(--fg); border-color: var(--c, var(--sel));
  background: color-mix(in srgb, var(--c, var(--sel)) 18%, transparent); }
.legend .any { border-style: dashed; }
.legend button[data-p]::before { content: ""; display: inline-block; width: 10px; height: 10px;
  border-radius: 2px; margin-right: 5px; vertical-align: -1px; background: var(--c); }
/* Inset from the window: the chart opens scrolled to the newest work, so a gutter at
   the axis start alone never shows; the panel itself has to stop short of the edges. */
#chartrow { display: flex; align-items: flex-start; margin: 0 16px; border: 1px solid var(--rule);
  border-radius: 8px; overflow: hidden; background: var(--panel); }
@media (max-width: 860px) { #chartrow { margin: 0 8px; } }
#chartwrap { overflow-x: auto; flex: 1 1 auto; min-width: 0; cursor: grab; }
#chartwrap svg { user-select: none; -webkit-user-select: none; }
#chartwrap.panning, #chartwrap.panning * { cursor: grabbing; }
/* Zoomed out narrower than the panel, the chart hugs the right, next to the frontier;
   wider, the auto margin collapses to 0 and scrolling is unchanged. */
#chart { display: block; margin-left: auto; }
#frontier { position: relative; flex: 0 0 240px; border-left: 1px solid var(--rule); }
#frontier .fh { position: absolute; top: 0; left: 8px; right: 8px; height: 20px; font-size: 11px;
  color: var(--muted); line-height: 20px; }
#frontier .fr { position: absolute; left: 0; right: 0; display: flex; flex-wrap: wrap; align-items: center;
  gap: 2px 6px; padding: 0 8px; font-size: 12px; cursor: pointer; white-space: nowrap; overflow: hidden; }
#frontier .fr:hover { background: color-mix(in srgb, var(--sel) 8%, var(--panel)); }
#frontier .fr.dim { opacity: .3; }
/* Closed rows stay on one line (wrapping would hide the time on the clipped second
   line); the time gives way first when the column is narrow. */
#frontier .fr:not(.on) { flex-wrap: nowrap; }
#frontier .fr .meta { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
/* The selected row opens over the rows below it rather than pushing them down, so
   every other row stays level with its lane. */
#frontier .fr.on { background: color-mix(in srgb, var(--sel) 16%, var(--panel)); z-index: 3;
  padding: 4px 8px 6px; box-shadow: 0 6px 14px rgba(0,0,0,.18); }
#frontier .fchip { flex: none; width: 12ch; overflow: hidden; text-overflow: ellipsis; font-size: 11px;
  padding: 0 6px; border-radius: 999px; border: 1px solid color-mix(in srgb, var(--c) 60%, var(--rule));
  background: color-mix(in srgb, var(--c) 18%, transparent); color: var(--fg); }
#frontier .fchip::before { content: ""; display: inline-block; width: 7px; height: 7px; border-radius: 50%;
  margin-right: 4px; vertical-align: 0; background: var(--c); }
#frontier .fq { flex-basis: 100%; white-space: normal; color: var(--muted); line-height: 1.35;
  display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; overflow: hidden; }
#frontier .ftog { font: inherit; font-size: 11px; color: var(--muted); background: none; border: 0;
  padding: 0; cursor: pointer; }
#frontier .ftog:hover { color: var(--fg); }
#frontier .fh { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
#frontier .fmode { display: inline-flex; }
#frontier .fmode button { font: inherit; font-size: 10px; color: var(--muted); background: none; cursor: pointer;
  border: 1px solid var(--rule); padding: 0 5px; margin-left: -1px; line-height: 16px; }
#frontier .fmode button:first-child { border-radius: 4px 0 0 4px; margin-left: 0; }
#frontier .fmode button:last-child { border-radius: 0 4px 4px 0; }
#frontier .fmode button[aria-pressed="true"] { color: var(--fg); background: color-mix(in srgb, var(--sel) 18%, var(--panel)); }
/* Sorted modes: a list that scrolls on its own, not rows pinned to lanes. */
#frontier .flist { position: absolute; top: 24px; left: 0; right: 0; bottom: 0; overflow-y: auto; }
#frontier.flow .fr { position: relative; left: auto; right: auto; top: auto; }
#frontier.flow .fr.on { box-shadow: none; }
#frontier .fgh { display: flex; align-items: center; gap: 6px; padding: 8px 8px 2px; font-size: 11px; }
#frontier .fgh .fchip { width: auto; max-width: 16ch; white-space: nowrap; }
#frontier .fempty { padding: 8px; }
#frontier .fgh.pinned { position: absolute; left: 0; right: 0; height: 22px; padding: 0 8px; }
/* rows: compact. A pinned project header takes one lane, so it shrinks with it. */
.compact #frontier .fr { font-size: 11px; }
.compact #frontier .fchip { font-size: 10px; line-height: 1.2; padding-top: 0; padding-bottom: 0; }
.compact #frontier .fgh.pinned { font-size: 10px; }
#frontier .falign { font: inherit; font-size: 10px; color: var(--muted); background: none; cursor: pointer;
  border: 1px solid var(--rule); border-radius: 4px; padding: 0 5px; line-height: 16px; }
#frontier .falign[aria-pressed="true"] { color: var(--fg); background: color-mix(in srgb, var(--sel) 18%, var(--panel)); }
g.lit { opacity: 1; }
g.lit .seg { stroke: var(--sel); stroke-width: 2; }
.fdiamond { stroke: var(--panel); stroke-width: 1.5; cursor: pointer; }
.fdiamond.dim { opacity: .3; }
/* ◇: a session whose pane was /cleared into a newer one, so not on the frontier. */
.fdiamond.hollow { fill: var(--bg); stroke-width: 1.6; }
/* Collapsed, and on a phone, the chip shrinks to its dot. */
#frontier.collapsed .fchip { width: auto; padding: 0; border: 0; background: none;
  font-size: 0; }
#frontier.collapsed .fchip::before { margin: 0; width: 10px; height: 10px; }
#frontier .falign .aicon { display: none; }
/* Phone width: just wide enough for the header's controls on one line (align becomes
   an icon). Row chips shrink to their dot; group headers keep the project name, since
   the name is all they say. */
@media (max-width: 860px) {
  #frontier { flex-basis: 176px; }
  #frontier .fh { gap: 4px; }
  #frontier .fword, #frontier .falign .aword { display: none; }
  #frontier .falign .aicon { display: inline; }
  #frontier .fmode button, #frontier .falign { padding: 0 4px; }
  #frontier .fr .fchip { width: auto; padding: 0; border: 0; background: none; font-size: 0; }
  #frontier .fgh .fchip { max-width: 11ch; }
}
/* A long project name gives way before the header's count and age run off the column. */
#frontier .fgh { min-width: 0; overflow: hidden; }
#frontier .fgh .fchip { flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
#frontier .fgh .meta { flex: none; white-space: nowrap; }
#frontier.collapsed { flex-basis: 30px; }
#frontier.collapsed .fh { left: 0; right: 0; text-align: center; }
#frontier.collapsed .fr, #frontier.collapsed .fr.on { justify-content: center; padding: 0; box-shadow: none; }
#frontier.collapsed .fr > :not(.fchip) { display: none; }
.pill { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 10px; cursor: pointer; }
span.pill { padding: 0 6px; border-radius: 999px; border: 1px solid var(--rule);
  background: color-mix(in srgb, var(--panel) 80%, transparent); color: var(--fg); }
g.pill rect { fill: var(--panel); fill-opacity: .8; stroke: var(--rule); }
g.pill text { fill: var(--fg); font-size: 10px; }
.key { display: flex; flex-wrap: wrap; gap: 4px 16px; padding: 8px 20px; font-size: 12px; color: var(--muted);
  border-bottom: 1px solid var(--rule); }
.key span { display: inline-flex; align-items: center; gap: 6px; }
.key svg { overflow: visible; }
.seg-toggle { display: inline-flex; flex: none; }
.seg-toggle button { font: inherit; font-size: 12px; padding: 3px 8px; border: 1px solid var(--rule);
  background: var(--panel); color: var(--fg); cursor: pointer; border-radius: 0; margin-left: -1px; }
.seg-toggle button:first-child { border-radius: 6px 0 0 6px; margin-left: 0; }
.seg-toggle button:last-child { border-radius: 0 6px 6px 0; }
.seg-toggle button[aria-pressed="true"] { background: color-mix(in srgb, var(--sel) 18%, var(--panel)); }
#toast { position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%); background: var(--fg);
  color: var(--bg); padding: 6px 12px; border-radius: 6px; font-size: 12px; opacity: 0;
  transition: opacity .2s; pointer-events: none; z-index: 20; user-select: all; }
#toast.show { opacity: .92; pointer-events: auto; }
svg text { fill: var(--muted); font-size: 11px; }
.grid { stroke: var(--rule); }
.span { stroke: var(--span); stroke-width: 2; }
/* idle: collapse squeezes a stretch with no activity into a narrow hatched band. */
.gap rect { fill: url(#gaphatch); stroke: var(--rule); }
.gap text { font-size: 10px; text-anchor: middle; }
.gaphatch line { stroke: var(--rule); stroke-width: 2; }
/* wakes: mark. Stripes over a bar's automated stretch, in the page background. */
.autohatch line { stroke: var(--bg); stroke-width: 2.5; }
.auto { pointer-events: none; }
.nowline { stroke: var(--sel); stroke-width: 1; stroke-dasharray: 2 3; }
.seg { cursor: pointer; }
.lineage { stroke: var(--muted); stroke-dasharray: 3 3; fill: none; }
.edge { stroke: var(--sel); stroke-width: 1.5; fill: none; opacity: .8; }
/* Ambient links (links: cross-project / all): faint until hovered. */
.edge.ambient { stroke-width: 1.2; opacity: .3; cursor: help; }
.edge.ambient:hover { stroke-width: 2.5; opacity: 1; }
.hright { display: inline-flex; gap: 8px; align-items: flex-start; flex: none; }
#help { font: inherit; font-size: 12px; width: 26px; height: 24px; border: 1px solid var(--rule); border-radius: 999px;
  background: var(--panel); color: var(--fg); cursor: pointer; }
#guide { max-width: 640px; border: 1px solid var(--rule); border-radius: 10px; background: var(--panel); color: var(--fg);
  padding: 16px 22px; font-size: 13px; line-height: 1.5; box-shadow: 0 12px 40px rgba(0,0,0,.25); }
#guide::backdrop { background: rgba(0,0,0,.3); }
#guide h2 { font-size: 16px; margin: 0 0 6px; } #guide h3 { font-size: 13px; margin: 14px 0 4px; }
#guide ul { padding-left: 18px; margin: 4px 0; } #guide li { margin: 3px 0; } #guide p { margin: 4px 0; }
#guide .gclose { position: absolute; top: 8px; right: 10px; font-size: 18px; background: none; border: 0; color: var(--muted); cursor: pointer; }
.dim { opacity: .18; }
.chosen .seg { stroke: var(--hl); stroke-width: 1.5; }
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
.dot { width: 10px; height: 10px; border-radius: 50%; background: var(--c); align-self: center; flex: none; }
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
  <div>
    <h1>__TITLE__</h1>
    <div class="sub" id="summary"></div>
  </div>
  <span class="hright">
    <button id="help" title="what the controls and marks do">?</button>
    <span class="seg-toggle" id="theme" title="theme">
      <button data-theme="auto">auto</button><button data-theme="light">light</button><button data-theme="dark">dark</button>
    </span>
  </span>
</header>
<div class="controls">
  <input id="q" type="search" placeholder="filter: id, project, PR, prompt…" size="32">
  <button id="clear">clear selection</button>
  <span class="meta">links:</span>
  <span class="seg-toggle" id="links">
    <button data-links="none" title="no arcs, not even for the selected session">none</button><button data-links="selection" title="arcs for the selected session only">selection</button><button data-links="cross" title="every link between sessions in different projects">cross-project</button><button data-links="all" title="every link">all</button>
  </span>
  <span class="meta">rows:</span>
  <span class="seg-toggle" id="rows">
    <button data-rows="24" title="24px rows">comfortable</button><button data-rows="18" title="18px rows: about a third more lanes on screen">compact</button>
  </span>
  <span class="meta">wakes:</span>
  <span class="seg-toggle" id="wakes">
    <button data-wakes="plain" title="draw every stretch of activity alike">plain</button><button data-wakes="mark" title="stripe activity in turns nobody typed: /loop and cron wakeups, background tasks finishing, other sessions' messages, resumes">mark</button>
  </span>
  <span class="meta">idle:</span>
  <span class="seg-toggle" id="idle">
    <button data-idle="show" title="draw idle hours at full width">show</button><button data-idle="collapse" title="squeeze each stretch of 3h or more with no activity into a narrow band">collapse</button>
  </span>
  <span class="meta">ends:</span>
  <span class="seg-toggle" id="ends">
    <button data-ends="last" title="the axis stops at the latest activity">last activity</button><button data-ends="now" title="the axis runs to now, so a quiet spell since the last activity shows">now</button>
  </span>
  <span class="zoom">
    <span class="meta">zoom:</span>
    <button id="zout" title="zoom the time axis out (or ⌘/Ctrl + scroll, or pinch)">−</button>
    <button id="zin" title="zoom the time axis in (or ⌘/Ctrl + scroll, or pinch)">+</button>
  </span>
</div>
<div class="legend" id="legend"><span class="meta">projects:</span></div>
<div id="chartrow"><div id="chartwrap"><svg id="chart"></svg></div><div id="frontier"></div></div>
<div class="key" id="key"></div>
<dialog id="guide">
  <button class="gclose" title="close">×</button>
  <h2>Reading the timeline</h2>
  <p>Each row of the chart is a lane: a slot that sessions running at the same time don't share. Bars are stretches of activity; the thin line between them is a session left open but idle.</p>
  <h3>Links between sessions</h3>
  <p>Two sessions are linked when they share a PR, a branch or a file, in any project. Dashed lines are different: they join the sessions of one pane across <code>/clear</code>.</p>
  <ul>
    <li><b>links: none</b>: no arcs at all; the selected session's links are still listed beside the chart.</li>
    <li><b>links: selection</b>: arcs appear only for the selected session, from it to everything it shares something with, other projects included.</li>
    <li><b>links: cross-project</b>: every link between sessions in different projects, all at once, drawn faintly.</li>
    <li><b>links: all</b>: every link, same-project ones too.</li>
  </ul>
  <p>Hover a faint arc to see what the two sessions share and to light both ends. A selected session's arcs are always drawn at full strength.</p>
  <h3>The frontier column</h3>
  <ul>
    <li><b>lanes</b>: one row per lane, level with it: the lane's latest session.</li>
    <li><b>recent</b>: one row per pane chain (a session plus everything <code>/clear</code>ed from it), newest first. There are usually more chains than lanes, because a freed lane gets reused.</li>
    <li><b>project</b>: the same chains grouped by project; the project touched most recently comes first.</li>
    <li><b>align</b> (in recent and project): gives each row its own chart lane, in the column's order, so rows sit level with their bars. The chart gets taller.</li>
    <li>Tap a row for its prompt. A session the column lists ends in a ◆ in the chart instead of an id pill; click the ◆ to show the pill. <b>»</b> collapses the column.</li>
  </ul>
  <h3>Ids, zoom, filters</h3>
  <ul>
    <li>Id pills (<code>c8…</code>): click to expand and copy the full session id.</li>
    <li><b>idle: collapse</b> squeezes every stretch of 3 hours or more in which no shown session was active into a narrow hatched band labelled with its length; hover the band for its dates. <b>idle: show</b> draws time at full width.</li>
    <li><b>ends: now</b> runs the axis to the moment you opened the page, so days without activity since the last session still show; <b>last activity</b> stops at the newest work. The page holds activity only up to when it was generated.</li>
    <li><b>wakes: mark</b> stripes activity in turns nobody typed: <code>/loop</code> and cron wakeups, background tasks finishing, messages from other sessions, and resumes nobody typed into. Under <b>idle: collapse</b>, a stretch only automation filled then folds like any idle one. Each session's detail lists its wakes and the context tokens they read.</li>
    <li><b>rows: compact</b> draws 18px lanes instead of 24px, so more of a busy window fits on screen.</li>
    <li>Zoom: <b>−</b> / <b>+</b>, or ⌘/Ctrl + scroll, or pinch, around the point under the cursor. A plain scroll moves the page.</li>
    <li>Pan: drag the chart with the mouse, sideways through time or up and down through lanes. A press that barely moves is still a click.</li>
    <li>The filter box matches id, project, PR or prompt text; project chips pick projects. Filtered-out sessions fade rather than disappear.</li>
  </ul>
  <p class="meta">The theme, frontier mode, align, links, rows, wakes, idle and ends settings are remembered in this browser.</p>
</dialog>
<main>
  <section id="list"></section>
  <aside id="detail"><div class="meta">Select a session in the chart or list.</div></aside>
</main>
<div id="tip"></div>
<div id="toast"></div>
<script type="application/json" id="doc">__DOC__</script>
<script>
"use strict";
const doc = JSON.parse(document.getElementById("doc").textContent);
const NS = "http://www.w3.org/2000/svg";
const PALETTE = ["#4e79a7","#f28e2b","#59a14f","#e15759","#76b7b2","#edc948","#b07aa1","#ff9da7","#9c755f","#86bc86","#d37295","#8cd17d"];
// RIGHT leaves room for an expanded id pill after the newest segment.
// LANE_H and BAR_H follow the rows toggle (see setRows).
let LANE_H = 24, BAR_H = 14;
const TOP = 28, LEFT = 20, RIGHT = 72;

const t = s => (s ? Date.parse(s) : NaN);
const short = id => id.slice(0, 8);
const fmtTime = ms => new Date(ms).toLocaleString([], {month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit"});
const fmtClock = ms => new Date(ms).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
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

// Id pills: a click toggles that one pill between "c8…" and "c809d7c9" and copies the
// full session id, which is what `claude --resume` and claude-ls take. The chart and
// the frontier keep separate state: chart pills start short (they crowd the lanes),
// frontier pills start long (the column has room, and the id is what you came for).
const chartOpen = new Set();
const frontierShut = new Set();
const pillText = (id, open) => open ? short(id) : id.slice(0, 2) + "…";
const toastEl = document.getElementById("toast");
let toastTimer = null;
function toast(msg, ms = 1400) {
  toastEl.textContent = msg; toastEl.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => toastEl.classList.remove("show"), ms);
}
function pillClick(id, ev, state, redrawPart) {
  ev.stopPropagation();
  state.has(id) ? state.delete(id) : state.add(id);
  redrawPart();
  copyId(id);
}
function copyId(id) {
  // No clipboard (an insecure context, a denied permission): say so, and leave the id
  // up long enough to select by hand, so a failed copy can't pass for a working one.
  const failed = () => toast("copy failed: " + id, 6000);
  if (navigator.clipboard) navigator.clipboard.writeText(id).then(() => toast("copied " + id), failed);
  else failed();
}
function frontierPill(id) {
  const p = el("span", {class: "pill", title: id + " (click to toggle and copy)"}, pillText(id, !frontierShut.has(id)));
  p.addEventListener("click", ev => pillClick(id, ev, frontierShut, drawFrontier));
  return p;
}

const THEME_KEY = "claude-graph-theme";
function applyTheme(choice) {
  if (choice === "light" || choice === "dark") document.documentElement.dataset.theme = choice;
  else delete document.documentElement.dataset.theme;
  for (const b of document.querySelectorAll("#theme button")) b.setAttribute("aria-pressed", String(b.dataset.theme === choice));
  try { localStorage.setItem(THEME_KEY, choice); } catch (e) { /* storage blocked: the choice lasts this visit */ }
}
let savedTheme = "auto";
try { savedTheme = localStorage.getItem(THEME_KEY) || "auto"; } catch (e) { /* same */ }
for (const b of document.querySelectorAll("#theme button")) b.addEventListener("click", () => applyTheme(b.dataset.theme));
applyTheme(savedTheme);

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
// t1 moves with the ends toggle (see setAxis); t0 is fixed by the data.
let t1 = anyDated ? hi : Date.now();
let t0 = anyDated ? lo : t1 - 864e5;
if (!isNaN(ws) && ws > t0 && ws < t1) t0 = ws;
// Everything drawn uses only in-window activity, clipped at t0, so arcs, lineage hops
// and the jump-to-selection scroll never anchor on a segment left of the axis, and a
// session whose work all predates the window takes no lane.
for (const s of sessions) s.vis = s.segs.filter(([, b]) => b >= t0).map(([a, b]) => [Math.max(a, t0), b]);
// Automated activity (see wakes.py), clipped the same way, and what's left of each
// session's activity once it is taken out: the part a person drove.
for (const s of sessions) {
  s.auto = (s.auto_segments || []).map(([a, b]) => [t(a), t(b)]).filter(([a, b]) => !isNaN(a) && b >= t0).map(([a, b]) => [Math.max(a, t0), b]);
  s.human = [];
  for (const [a, b] of s.vis) {
    let from = a;
    for (const [c, d] of s.auto) {
      if (d < from || c > b) continue;
      if (c > from) s.human.push([from, c]);
      from = Math.max(from, d);
    }
    if (from < b) s.human.push([from, b]);
  }
}
const WAKES_KEY = "claude-graph-wakes";
let wakesMode = "plain";
try { if (localStorage.getItem(WAKES_KEY) === "mark") wakesMode = "mark"; } catch (e) { /* storage blocked */ }
const shown = sessions.filter(s => s.vis.length);
const shownIds = new Set(shown.map(s => s.id));
let lanes = 1;
for (const s of shown) lanes = Math.max(lanes, s.lane + 1);

// idle / ends settings. A gap is a stretch of IDLE_MIN or more in which no shown
// session has activity; collapsed, it takes GAP_PX on screen at any zoom, so it stays
// visible as a break rather than shrinking to nothing when zoomed out.
const IDLE_MIN = 3 * 36e5, GAP_PX = 30;
const IDLE_KEY = "claude-graph-idle", ENDS_KEY = "claude-graph-ends";
let idleMode = "show", endsMode = "last";
try {
  if (localStorage.getItem(IDLE_KEY) === "collapse") idleMode = "collapse";
  if (localStorage.getItem(ENDS_KEY) === "now") endsMode = "now";
} catch (e) { /* storage blocked */ }
let gaps = [];      // [[a, b]] in ms, sorted, disjoint
let gapCut = [];    // gapCut[i]: ms removed by gaps before gap i
let pxPerHour = 6;
let zoomed = false;  // once the user zooms, a toggle keeps their scale instead of refitting
function setAxis() {
  t1 = !anyDated ? Date.now() : endsMode === "now" ? Math.max(hi, Date.now()) : hi;
  gaps = []; gapCut = [];
  if (idleMode === "collapse" && anyDated) {
    const all = [];
    // Marked, a stretch only automation filled counts as idle: a weekend of polls folds.
    for (const s of shown) for (const v of (wakesMode === "mark" ? s.human : s.vis)) all.push(v);
    all.sort((p, q) => p[0] - q[0]);
    let end = t0;
    for (const [a, b] of all) { if (a - end >= IDLE_MIN) gaps.push([end, a]); if (b > end) end = b; }
    if (t1 - end >= IDLE_MIN) gaps.push([end, t1]);
    let cut = 0;
    for (const [a, b] of gaps) { gapCut.push(cut); cut += b - a; }
  }
  // Fit the shown time to the window: a collapsed week of nights is mostly gone.
  if (zoomed) return;
  const kept = (t1 - t0) - gaps.reduce((acc, [a, b]) => acc + b - a, 0);
  const room = Math.max(200, window.innerWidth - LEFT - RIGHT - gaps.length * GAP_PX);
  pxPerHour = Math.max(6, Math.min(80, room / Math.max(1, kept / 36e5)));
}
setAxis();
let selected = null;
// links: which artifact links the chart draws without a selection. See the guide.
const LINKS_KEY = "claude-graph-links";
let linksMode = "selection";
try {
  const m = localStorage.getItem(LINKS_KEY);
  if (["none", "selection", "cross", "all"].includes(m)) linksMode = m;
} catch (e) { /* storage blocked */ }

const summary = document.getElementById("summary");
const pk = doc.peak_concurrency || {};
function drawSummary() {
summary.textContent = [
  // The start is the window's own boundary; the end is the latest activity, which
  // moves, so it carries a clock time.
  !anyDated ? "no shown activity"
    : endsMode === "now" ? fmtDay(t0) + " → now (last activity " + fmtDay(hi) + " " + fmtClock(hi) + ")"
    : fmtDay(t0) + " → " + fmtDay(t1) + " " + fmtClock(t1),
  sessions.length + " sessions" + (doc.window_total && doc.window_total > sessions.length ? " (of " + doc.window_total + " in window)" : ""),
  projects.length + " projects",
  pk.count ? "peak " + pk.count + " active" + (pk.at ? " (" + fmtTime(t(pk.at)) + ")" : "") : null,
  doc.linked_sessions + " linked",
  doc.seed ? "seed " + short(doc.seed) : null,
  doc.query ? "file ~ " + doc.query : null,
].filter(Boolean).join(" · ");
if (anyDated) summary.title = "from " + fmtTime(t0) + " to " + fmtTime(t1);
}
drawSummary();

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

// What each mark means, drawn with the same classes the chart uses.
const key = document.getElementById("key");
function keyItem(label, draw) {
  const sv = el("svg:svg", {width: 28, height: 14, viewBox: "0 0 28 14"});
  draw(sv);
  const span = el("span"); span.append(sv, document.createTextNode(label)); key.append(span);
}
keyItem("active stretch", sv => sv.append(el("svg:rect", {x: 2, y: 2, width: 24, height: 10, rx: 3, fill: "var(--muted)"})));
keyItem("open, idle", sv => sv.append(el("svg:line", {x1: 2, x2: 26, y1: 7, y2: 7, class: "span"})));
keyItem("/clear: same pane, next session", sv => sv.append(el("svg:path", {d: "M2,3 C14,3 14,11 26,11", class: "lineage"})));
keyItem("shares a PR, branch or file (which ones are drawn follows the links: setting)", sv => sv.append(el("svg:path", {d: "M2,12 Q14,-2 26,12", class: "edge"})));
keyItem("faded: filtered out, or unrelated to the selection", sv => sv.append(el("svg:rect", {x: 2, y: 2, width: 24, height: 10, rx: 3, fill: "var(--muted)", class: "dim"})));
keyItem("session id: click to toggle and copy", sv => {
  const g = el("svg:g", {class: "pill"});
  g.append(el("svg:rect", {x: 1, y: 0, width: 26, height: 14, rx: 7}), el("svg:text", {x: 6, y: 10.5}, "c8…"));
  sv.append(g);
});
keyItem("right column: the frontier, each lane's latest session (or each pane chain's, when sorted)", sv => {
  sv.append(el("svg:line", {x1: 20, x2: 20, y1: 0, y2: 14, class: "grid", "stroke-width": 2}), el("svg:rect", {x: 2, y: 4, width: 14, height: 6, rx: 2, fill: "var(--muted)"}));
});
keyItem("on the frontier: its id is in the right column (click to show it here)", sv => {
  sv.append(el("svg:path", {d: "M14,1 L20,7 L14,13 L8,7 Z", fill: "var(--muted)", class: "fdiamond"}));
});
keyItem("superseded: its pane was /cleared into a newer session", sv => {
  const d = el("svg:path", {d: "M14,1 L20,7 L14,13 L8,7 Z", class: "fdiamond hollow"});
  d.style.stroke = "var(--muted)";
  sv.append(d);
});

function matches(s) {
  const q = document.getElementById("q").value.trim().toLowerCase();
  if (chosenProjects.size && !chosenProjects.has(s.project || "?")) return false;
  if (!q) return true;
  return [s.id, s.project, s.first_user, ...(s.prs || []), ...(s.branches || [])]
    .some(v => v && String(v).toLowerCase().includes(q));
}

const svg = document.getElementById("chart");
// Linear in time, except across a collapsed gap, which maps onto GAP_PX; a span line
// crossing one is interpolated through it. Binary search: x runs per mark per redraw.
function x(ms) {
  let lo = 0, hi = gaps.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (gaps[m][0] < ms) lo = m + 1; else hi = m; }
  if (lo === 0) return LEFT + (ms - t0) / 36e5 * pxPerHour;
  const i = lo - 1, [a, b] = gaps[i];
  const xa = LEFT + (a - t0 - gapCut[i]) / 36e5 * pxPerHour + i * GAP_PX;
  if (ms <= b) return xa + (ms - a) / (b - a) * GAP_PX;
  return xa + GAP_PX + (ms - b) / 36e5 * pxPerHour;
}
// The inverse, for zoom to keep the moment under the cursor in place.
function msAt(px) {
  let base = t0, from = LEFT;
  for (const [a, b] of gaps) {
    const xa = x(a);
    if (px < xa) break;
    if (px <= xa + GAP_PX) return a + (px - xa) / GAP_PX * (b - a);
    base = b; from = xa + GAP_PX;
  }
  return base + (px - from) / pxPerHour * 36e5;
}
const inGap = ms => gaps.some(([a, b]) => ms > a && ms < b);
const laneY = lane => TOP + lane * LANE_H;

function drawChart() {
  svg.replaceChildren();
  const width = Math.ceil(x(t1) + RIGHT), height = laneY(lanes) + 8;
  svg.setAttribute("width", width); svg.setAttribute("height", height);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  // Gridlines: every local midnight, plus 6-hour ticks once there's room to read them.
  // Ticks advance by calendar fields, not by fixed milliseconds, so a DST change in
  // the window doesn't slide every later midnight to 23:00.
  // Ticks inside a collapsed gap are dropped. A gap swallows midnights, so the day
  // it ends on is labelled at its right edge; labels that would overprint an earlier
  // one are skipped (their gridline still draws).
  const g = el("svg:g");
  const labels = [];
  const step = pxPerHour * 6 >= 48 ? 6 : 24;
  const d = new Date(t0); d.setHours(0, 0, 0, 0);
  for (; d.getTime() <= t1; step === 24 ? d.setDate(d.getDate() + 1) : d.setHours(d.getHours() + step)) {
    const ms = d.getTime();
    if (ms < t0 || inGap(ms)) continue;
    const isDay = d.getHours() === 0;
    const xx = x(ms);
    g.append(el("svg:line", {x1: xx, x2: xx, y1: 14, y2: height, class: "grid", "stroke-width": isDay ? 1 : .5}));
    labels.push([xx + 3, isDay ? fmtDay(ms) : String(new Date(ms).getHours()).padStart(2, "0") + ":00"]);
  }
  {
    const defs = el("svg:defs");
    const pat = el("svg:pattern", {id: "gaphatch", width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)", class: "gaphatch"});
    pat.append(el("svg:line", {x1: 0, y1: 0, x2: 0, y2: 6}));
    const apat = el("svg:pattern", {id: "autohatch", width: 5, height: 5, patternUnits: "userSpaceOnUse", patternTransform: "rotate(-45)", class: "autohatch"});
    apat.append(el("svg:line", {x1: 0, y1: 0, x2: 0, y2: 5}));
    defs.append(pat, apat);
    svg.append(defs);
  }
  // Band labels round to whole hours to fit GAP_PX; the tooltip has the exact span.
  // Two gaps split by a brief blip sit side by side, so a label that would overprint
  // the previous one is left off.
  let gapFree = -Infinity;
  for (const [a, b] of gaps) {
    const xa = x(a);
    const band = el("svg:g", {class: "gap"});
    const h = Math.round((b - a) / 36e5), lbl = h < 24 ? h + "h" : Math.floor(h / 24) + "d" + (h % 24 ? h % 24 + "h" : "");
    // The stretch after the newest activity, under ends: now, may be work the page was
    // generated too early to hold, so it isn't called idle.
    const tail = b === t1 && endsMode === "now";
    band.append(el("svg:title", {}, tail
      ? "no activity in this page for " + fmtDur(b - a) + ": " + fmtTime(a) + " → now (the page holds activity up to when it was generated)"
      : "idle " + fmtDur(b - a) + ": " + fmtTime(a) + " → " + fmtTime(b)),
      el("svg:rect", {x: xa, y: 16, width: GAP_PX, height: height - 16}));
    if (xa >= gapFree) { band.append(el("svg:text", {x: xa + GAP_PX / 2, y: 26}, lbl)); gapFree = xa + GAP_PX / 2 + lbl.length * 3.2 + 4; }
    g.append(band);
    if (new Date(a).toDateString() !== new Date(b).toDateString()) labels.push([xa + GAP_PX + 3, fmtDay(b)]);
  }
  if (endsMode === "now" && anyDated) {
    const xn = x(t1);
    g.append(el("svg:line", {x1: xn, x2: xn, y1: 14, y2: height, class: "nowline"}));
    labels.push([xn + 3, "now"]);
  }
  labels.sort((p, q) => p[0] - q[0]);
  let free = -Infinity;
  for (const [lx, text] of labels) {
    if (lx < free) continue;
    g.append(el("svg:text", {x: lx, y: 12}, text));
    free = lx + text.length * 6.2 + 6;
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
  // Ordered by first activity, not startMs: a /cleared session records its parent's
  // start time, so startMs ties within a pane. Every member but the one active last
  // (the frontier's pick) has been /cleared into a newer session.
  const superseded = new Set();
  const lastAt = s => s.vis[s.vis.length - 1][1];
  for (const members of chains.values()) {
    members.sort((a, b) => a.vis[0][0] - b.vis[0][0]);
    const newest = members.reduce((a, b) => (lastAt(b) > lastAt(a) ? b : a));
    for (const m of members) if (m !== newest) superseded.add(m.id);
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
  // A session the open frontier column lists already shows its id there, so the chart
  // marks it with a diamond instead of a second id pill. Which sessions those are
  // depends on the mode: each lane's latest in lanes mode, each chain's latest when
  // sorted.
  const marked = new Set();
  if (!frontierCollapsed && frontierMode !== "lanes") {
    for (const e of frontierEntries()) marked.add(e.session);
  }
  for (const ls of byLane.values()) {
    ls.sort((a, b) => a.vis[0][0] - b.vis[0][0]);
    ls.forEach((s, i) => {
      const next = ls[i + 1];
      labelRoom.set(s.id, !next || x(next.vis[0][0]) - x(s.vis[s.vis.length - 1][1]) > (chartOpen.has(s.id) ? 64 : 34));
    });
    if (!frontierCollapsed && frontierMode === "lanes") {
      const end = s => s.vis[s.vis.length - 1][1];
      marked.add(ls.reduce((a, b) => (end(b) > end(a) ? b : a)).id);
    }
  }

  // Pills are drawn last so no bar covers them; overlap is fine, their fill is 80%
  // opaque. A selected or opened pill is drawn even without room, so where one sits on
  // another session's bar, its click handler hands the click to that bar.
  // Ambient links go under the bars, so a click on a bar's edge where arcs end still
  // selects that bar. Filled below, once the bars are drawn.
  const ambient = el("svg:g");
  svg.append(ambient);
  const pillLayer = el("svg:g");
  for (const s of shown) {
    const y = laneY(s.lane) + LANE_H / 2;
    const off = !matches(s) || (focus && !focus.has(s.id));
    const grp = el("svg:g", {class: (off ? "dim" : "") + (s.id === selected ? " chosen" : ""), "data-sid": s.id});
    const first = s.vis[0][0], last = s.vis[s.vis.length - 1][1];
    grp.append(el("svg:line", {x1: x(first), x2: x(last), y1: y, y2: y, class: "span"}));
    for (const [a, b] of s.vis) {
      const r = el("svg:rect", {x: x(a), y: y - BAR_H / 2, width: Math.max(2, x(b) - x(a)), height: BAR_H, rx: 3, fill: color.get(s.project || "?"), class: "seg", "data-id": s.id});
      r.addEventListener("mousemove", ev => tip(ev, s));
      r.addEventListener("mouseleave", () => tip(null));
      r.addEventListener("click", () => select(s.id));
      grp.append(r);
    }
    if (wakesMode === "mark") {
      for (const [a, b] of s.auto) {
        if (b < first) continue;
        grp.append(el("svg:rect", {x: x(a), y: y - BAR_H / 2, width: Math.max(2, x(b) - x(a)), height: BAR_H, rx: 3, fill: "url(#autohatch)", class: "auto"}));
      }
    }
    // In a sorted frontier mode every session ends in a diamond: ◆ on the frontier,
    // ◇ superseded (its pane moved on), matching the CLI timeline's gutter marks.
    const hollow = !marked.has(s.id) && superseded.has(s.id) && !frontierCollapsed && frontierMode !== "lanes";
    if ((marked.has(s.id) || hollow) && !chartOpen.has(s.id)) {
      const cx = x(last) + 9, c = color.get(s.project || "?");
      const d = el("svg:path", {d: `M${cx},${y - 6} L${cx + 6},${y} L${cx},${y + 6} L${cx - 6},${y} Z`,
        fill: c, class: "fdiamond" + (hollow ? " hollow" : "") + (off ? " dim" : "")});
      if (hollow) d.style.stroke = c;
      d.append(el("svg:title", {}, s.id + (hollow ? " · superseded: its pane was /cleared into a newer session" : " · on the frontier") + " (click to show and copy the id)"));
      d.addEventListener("click", ev => pillClick(s.id, ev, chartOpen, drawChart));
      pillLayer.append(d);
    } else if (labelRoom.get(s.id) || s.id === selected || chartOpen.has(s.id)) {
      const txt = pillText(s.id, chartOpen.has(s.id));
      const pill = el("svg:g", {class: "pill" + (off ? " dim" : "")});
      pill.append(el("svg:title", {}, s.id + " (click to toggle and copy)"),
        el("svg:rect", {x: x(last) + 4, y: y - 7, width: txt.length * 6.1 + 10, height: 14, rx: 7}),
        el("svg:text", {x: x(last) + 9, y: y + 3.5}, txt));
      pill.addEventListener("click", ev => {
        const under = document.elementsFromPoint(ev.clientX, ev.clientY)
          .find(n => n.classList && n.classList.contains("seg") && n.dataset.id !== s.id);
        if (under) { ev.stopPropagation(); select(under.dataset.id); return; }
        pillClick(s.id, ev, chartOpen, drawChart);
      });
      pillLayer.append(pill);
    }
    svg.append(grp);
  }
  // Ambient links: every edge (or only those between projects), faint, so the shape of
  // shared work shows without selecting session by session. The selection's own arcs
  // are drawn at full strength below, so its edges are skipped here.
  if (linksMode === "cross" || linksMode === "all") {
    const layer = ambient;
    for (const e of doc.edges) {
      const a = byId.get(e.a), b = byId.get(e.b);
      if (!a || !b || !a.vis.length || !b.vis.length) continue;
      if (linksMode === "cross" && (a.project || "?") === (b.project || "?")) continue;
      if (selected && (e.a === selected || e.b === selected)) continue;
      // An arc between faded sessions would outshine them; it goes with them.
      if (!matches(a) || !matches(b) || (focus && !(focus.has(e.a) && focus.has(e.b)))) continue;
      const ax = x(a.vis[0][0]), ay = laneY(a.lane) + LANE_H / 2;
      const bx = x(b.vis[0][0]), by = laneY(b.lane) + LANE_H / 2;
      const lift = Math.min(60, 10 + Math.abs(bx - ax) / 8);
      const path = el("svg:path", {d: `M${ax},${ay} Q${(ax + bx) / 2},${Math.min(ay, by) - lift} ${bx},${by}`, class: "edge ambient", "data-a": e.a, "data-b": e.b});
      path.append(el("svg:title", {}, short(e.a) + " " + (a.project || "?") + " ↔ " + short(e.b) + " " + (b.project || "?") + "\n" +
        e.artifacts.map(([k, v]) => k + " " + (k === "file" ? v.split("/").pop() : v)).join(", ")));
      layer.append(path);
    }
    // One delegated pair of listeners rather than three per arc: a shared file can
    // yield hundreds of edges, and the chart redraws on every zoom step.
    const light = on => ev => {
      const t = ev.target;
      if (t.dataset && t.dataset.a) { lightLane(t.dataset.a, on); lightLane(t.dataset.b, on); }
    };
    layer.addEventListener("mouseover", light(true));
    layer.addEventListener("mouseout", light(false));
  }
  svg.append(pillLayer);

  // Edges of the selection: arcs from it to every session it shares an artifact with.
  if (selected && linksMode !== "none" && byId.get(selected).vis.length) {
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

// The frontier: each lane's most recent session, carried out of the scrolling chart
// into a fixed column so the edge of current work reads without scrolling to it.
// Rows sit at the same y as their lanes and dim/select like the chart does.
const frontier = document.getElementById("frontier");
function fmtAgo(ms) { return ms < 60000 ? "now" : fmtDur(ms) + " ago"; }
// Collapsed, the column keeps only each lane's color dot, so the chart gets the width
// back but the lanes still read as having a frontier. Remembered like the theme.
const FRONTIER_KEY = "claude-graph-frontier";
let frontierCollapsed = false;
try { frontierCollapsed = localStorage.getItem(FRONTIER_KEY) === "collapsed"; } catch (e) { /* storage blocked */ }
function toggleFrontier() {
  frontierCollapsed = !frontierCollapsed;
  try { localStorage.setItem(FRONTIER_KEY, frontierCollapsed ? "collapsed" : "open"); } catch (e) { /* storage blocked */ }
  // Collapsed, there are no rows to align with, so the chart packs again; and its
  // frontier diamonds give way to id pills, since the column no longer shows the ids.
  relayout(); drawChart(); drawFrontier();
}
// Sort modes. "lanes" keeps one row per lane, level with it. "recent" and "project"
// list doc.frontier, which holds each pane chain's latest session. It is computed in
// Python, so the CLI's `frontier` view lists the same set. The list scrolls on its own
// instead of lining up with the lanes, so hovering a row lights its session's bars.
const MODE_KEY = "claude-graph-frontier-mode";
const FRONTIER_MODES = ["lanes", "recent", "project"];
// Default "project": the team reads the frontier by project first.
let frontierMode = "project";
try {
  const m = localStorage.getItem(MODE_KEY);
  if (FRONTIER_MODES.includes(m)) frontierMode = m;
} catch (e) { /* storage blocked */ }
function setFrontierMode(m) {
  frontierMode = m;
  try { localStorage.setItem(MODE_KEY, m); } catch (e) { /* storage blocked */ }
  relayout(); drawChart(); drawFrontier();
}
// Aligned lanes: in a sorted mode, the chart gives each pane chain a lane of its own,
// in the frontier's order (a project header takes a lane too), so every frontier row
// sits level with its chain's bars. On by default, at the team's request: the packed
// layout shows overlap in less height, but rows that line up with their bars are
// what people read first. A browser that saved "off" keeps it.
const ALIGN_KEY = "claude-graph-frontier-align";
let alignLanes = true;
try { alignLanes = localStorage.getItem(ALIGN_KEY) !== "off"; } catch (e) { /* storage blocked */ }
for (const s of shown) s.lane0 = s.lane;
let slots = null;
function setAlign(on) {
  alignLanes = on;
  try { localStorage.setItem(ALIGN_KEY, on ? "on" : "off"); } catch (e) { /* storage blocked */ }
  relayout();
  redraw();
}
function frontierEntries() {
  return (doc.frontier || [])
    // Only sessions drawn in the chart, so every row has bars to light on hover.
    .filter(e => shownIds.has(e.session))
    .map(e => ({...e, s: byId.get(e.session), end: t(e.last)}));
}
// Entries arrive newest first, so insertion order already puts the most recently
// touched project first and keeps each group newest first.
function frontierGroups(entries) {
  const groups = new Map();
  for (const e of entries) {
    const p = e.s.project || "?";
    if (!groups.has(p)) groups.set(p, []);
    groups.get(p).push(e);
  }
  return groups;
}
function relayout() {
  slots = null;
  if (alignLanes && frontierMode !== "lanes" && !frontierCollapsed) {
    slots = [];
    const entries = frontierEntries();
    if (frontierMode === "recent") for (const e of entries) slots.push({e});
    else for (const [p, es] of frontierGroups(entries)) {
      slots.push({header: p, es});
      for (const e of es) slots.push({e});
    }
    const at = new Map();
    slots.forEach((sl, i) => { if (sl.e) at.set(sl.e.chain, i); });
    // A chain the frontier leaves out still gets a lane, below the rest.
    for (const s of shown) {
      const c = s.origin || s.id;
      if (!at.has(c)) { at.set(c, slots.length); slots.push({}); }
      s.lane = at.get(c);
    }
  } else {
    for (const s of shown) s.lane = s.lane0;
  }
  lanes = 1;
  for (const s of shown) lanes = Math.max(lanes, s.lane + 1);
}
function groupHead(p, es) {
  const h = el("div", {class: "fgh"});
  const c = el("span", {class: "fchip", title: p}, p);
  c.style.setProperty("--c", color.get(p));
  h.append(c, el("span", {class: "meta"}, es.length + " · " + fmtAgo(Date.now() - es[0].end)));
  return h;
}
function lightLane(id, on) {
  const g = svg.querySelector(`g[data-sid="${CSS.escape(id)}"]`);
  if (g) g.classList.toggle("lit", on);
}
function frontierRow(s, end, focus, {chip = true, chainLen = 1} = {}) {
  const open = s.id === selected;
  // The open row sits over its neighbours in lanes mode, so it never dims: at 30%
  // opacity the rows beneath would show through its prompt.
  const off = !open && (!matches(s) || (focus && !focus.has(s.id)));
  const row = el("div", {class: "fr" + (off ? " dim" : "") + (open ? " on" : "")});
  // A closed row is exactly one lane tall; the open one grows to fit its prompt.
  row.style[open ? "minHeight" : "height"] = (LANE_H - 4) + "px";
  const project = s.project || "?";
  if (chip) {
    const c = el("span", {class: "fchip", title: project}, project);
    c.style.setProperty("--c", color.get(project));
    row.append(c);
  }
  row.append(frontierPill(s.id), el("span", {class: "meta"}, fmtAgo(Date.now() - end)));
  if (chainLen > 1) row.append(el("span", {class: "meta", title: chainLen + " sessions in this pane chain (/clear)"}, "↺" + chainLen));
  if (open) row.append(el("div", {class: "fq"}, s.first_user || "(no prompt recorded)"));
  row.title = project + " · last " + fmtTime(end) + (open || frontierCollapsed ? "" : " · tap for the prompt");
  row.addEventListener("click", () => select(s.id));
  row.addEventListener("mouseenter", () => lightLane(s.id, true));
  row.addEventListener("mouseleave", () => lightLane(s.id, false));
  return row;
}
function drawFrontier() {
  frontier.classList.toggle("collapsed", frontierCollapsed);
  const flow = frontierMode !== "lanes" && !frontierCollapsed && !slots;
  frontier.classList.toggle("flow", flow);
  const tog = el("button", {class: "ftog", title: frontierCollapsed ? "expand the frontier" : "collapse the frontier", "aria-expanded": String(!frontierCollapsed)});
  if (frontierCollapsed) tog.textContent = "«";
  else tog.append(el("span", {class: "fword"}, "frontier "), document.createTextNode("»"));
  tog.addEventListener("click", toggleFrontier);
  const head = el("div", {class: "fh"});
  head.append(tog);
  if (!frontierCollapsed) {
    const seg = el("span", {class: "fmode"});
    const tips = {lanes: "one row per lane, level with it", recent: "each pane chain's latest session, newest first", project: "pane chains grouped by project, most recent project first"};
    for (const m of FRONTIER_MODES) {
      const b = el("button", {"aria-pressed": String(m === frontierMode), title: tips[m]}, m);
      b.addEventListener("click", () => setFrontierMode(m));
      seg.append(b);
    }
    head.append(seg);
    if (frontierMode !== "lanes") {
      const a = el("button", {class: "falign", "aria-label": "align", "aria-pressed": String(alignLanes), title: alignLanes ? "pack the chart's lanes again" : "give each row its own chart lane, in this order"});
      a.append(el("span", {class: "aword"}, "align"), el("span", {class: "aicon"}, "⇅"));
      a.addEventListener("click", () => setAlign(!alignLanes));
      head.append(a);
    }
  }
  frontier.replaceChildren(head);
  frontier.style.height = (laneY(lanes) + 8) + "px";
  const focus = selected ? new Set([selected, ...neighbors.get(selected).map(n => n.other)]) : null;

  if (slots && !frontierCollapsed) {
    slots.forEach((sl, i) => {
      let row;
      if (sl.header) {
        row = groupHead(sl.header, sl.es);
        row.classList.add("pinned");
        row.style.height = (LANE_H - 4) + "px";
      } else if (sl.e) {
        row = frontierRow(sl.e.s, sl.e.end, focus, {chip: frontierMode === "recent", chainLen: sl.e.sessions});
      } else return;
      row.style.top = (laneY(i) + 2) + "px";
      frontier.append(row);
      if (sl.e && sl.e.s.id === selected && row.offsetTop + row.offsetHeight > laneY(lanes) + 8) {
        row.style.top = Math.max(0, laneY(i) + LANE_H - 2 - row.offsetHeight) + "px";
      }
    });
    if (!slots.some(sl => sl.e)) {
      const none = el("div", {class: "meta fempty"}, "no active threads");
      none.style.cssText = "position:absolute; top:24px";
      frontier.append(none);
    }
    return;
  }

  if (!flow) {
    const latest = new Map();
    for (const s of shown) {
      const end = s.vis[s.vis.length - 1][1];
      const cur = latest.get(s.lane);
      if (!cur || end > cur.vis[cur.vis.length - 1][1]) latest.set(s.lane, s);
    }
    for (const [lane, s] of latest) {
      const row = frontierRow(s, s.vis[s.vis.length - 1][1], focus);
      row.style.top = (laneY(lane) + 2) + "px";
      frontier.append(row);
      // Near the bottom lanes the prompt would run past the column, which the chart
      // panel clips; open upward instead, keeping the row's bottom on its lane.
      if (s.id === selected && !frontierCollapsed) {
        const limit = laneY(lanes) + 8;
        if (row.offsetTop + row.offsetHeight > limit) {
          row.style.top = Math.max(0, laneY(lane) + LANE_H - 2 - row.offsetHeight) + "px";
        }
      }
    }
    return;
  }

  const list = el("div", {class: "flist"});
  const entries = frontierEntries();
  if (frontierMode === "recent") {
    for (const e of entries) list.append(frontierRow(e.s, e.end, focus, {chainLen: e.sessions}));
  } else {
    for (const [p, es] of frontierGroups(entries)) {
      list.append(groupHead(p, es));
      for (const e of es) list.append(frontierRow(e.s, e.end, focus, {chip: false, chainLen: e.sessions}));
    }
  }
  if (!entries.length) list.append(el("div", {class: "meta fempty"}, "no active threads"));
  frontier.append(list);
  // Chains outnumber lanes (that is why this list exists), so a column sized by the
  // lanes can show a row or two. Grow it to fit the rows, up to a cap; past that the
  // list scrolls.
  const fit = Math.min(24 + list.scrollHeight, 560);
  frontier.style.height = Math.max(laneY(lanes) + 8, fit) + "px";
}

const tipEl = document.getElementById("tip");
// Turn count, split when some were automated: "47t +270 auto". Documents from before
// human_turns existed carry only the total.
function turnsText(s) {
  const auto = s.human_turns == null ? 0 : s.turns - s.human_turns;
  return auto ? s.human_turns + "t +" + auto + " auto" : s.turns + "t";
}
const wakeCount = s => Object.values(s.wakes || {}).reduce((a, b) => a + b, 0);
const fmtTok = n => n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : Math.round(n / 1e3) + "k";
function wakeLine(s) {
  const parts = Object.entries(s.wakes || {}).sort((p, q) => q[1] - p[1]).map(([k, v]) => v + " " + k);
  return wakeCount(s) + " automated wake" + (wakeCount(s) === 1 ? "" : "s") + " (" + parts.join(", ") + ")" + (s.wake_tokens ? " · ~" + fmtTok(s.wake_tokens) + " context tokens read" : "");
}
function tip(ev, s) {
  if (!ev) { tipEl.style.display = "none"; return; }
  tipEl.replaceChildren(
    el("div", {class: "id"}, short(s.id) + " · " + (s.project || "?")),
    el("div", {class: "meta"}, fmtTime(s.startMs) + " · active " + fmtDur(s.active) + " · " + turnsText(s)),
    ...(wakesMode === "mark" && wakeCount(s) ? [el("div", {class: "meta"}, wakeLine(s))] : []),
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
      el("div", {class: "meta"}, [s.project || "?", isNaN(s.endMs) ? null : "last " + fmtTime(s.endMs), "active " + fmtDur(s.active), turnsText(s), links ? links + " linked" : null, s.origin ? "↺ from " + short(s.origin) : null].filter(Boolean).join(" · ")),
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
  add("turns", turnsText(s));
  // The packed lane, which the CLI and JSON report; aligned rows only reorder the page.
  add("lane", String(s.lane0 ?? s.lane));
  add("cleared from", s.origin ? short(s.origin) : null);
  add("PRs", (s.prs || []).join(", "));
  add("branches", (s.branches || []).join(", "));
  add("repos", (s.repos || []).join(", "));
  add("files", s.files && s.files.length ? s.files.length + " edited" : null);
  add("subagents", s.subagents && s.subagents.length ? String(s.subagents.length) : null);
  add("wakes", wakeCount(s) ? wakeLine(s) : null);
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
function redraw() { drawChart(); drawFrontier(); drawList(); drawDetail(); }

document.getElementById("q").addEventListener("input", redraw);
document.getElementById("clear").addEventListener("click", () => { selected = null; redraw(); });
// Zoom keeps one moment fixed on screen: the chart's centre for the buttons, the
// point under the cursor for scroll and pinch. `at` is that point's x in the wrap.
// Bumped by every zoom, so a drag in progress re-anchors instead of jumping.
let zoomGen = 0;
function zoom(f, at) {
  const wrap = document.getElementById("chartwrap");
  if (at === undefined) at = wrap.clientWidth / 2;
  // The svg sits right-aligned when narrower than the wrap, so measure from its edge.
  const edge = () => svg.getBoundingClientRect().left - wrap.getBoundingClientRect().left;
  const ms = msAt(at - edge());
  pxPerHour = Math.max(2, Math.min(400, pxPerHour * f));
  zoomed = true;
  zoomGen++;
  drawChart();
  wrap.scrollLeft += edge() + x(ms) - at;
}
document.getElementById("zin").addEventListener("click", () => zoom(1.5));
document.getElementById("help").addEventListener("click", () => document.getElementById("guide").showModal());
document.querySelector("#guide .gclose").addEventListener("click", () => document.getElementById("guide").close());
// A click on the backdrop lands on the dialog element itself, outside its content.
document.getElementById("guide").addEventListener("click", ev => { if (ev.target.id === "guide") ev.target.close(); });
function paintLinks() {
  for (const b of document.querySelectorAll("#links button")) b.setAttribute("aria-pressed", String(b.dataset.links === linksMode));
}
for (const b of document.querySelectorAll("#links button")) {
  b.addEventListener("click", () => {
    linksMode = b.dataset.links;
    try { localStorage.setItem(LINKS_KEY, linksMode); } catch (e) { /* storage blocked */ }
    paintLinks();
    drawChart();
  });
}
paintLinks();
function paintAxis() {
  for (const b of document.querySelectorAll("#idle button")) b.setAttribute("aria-pressed", String(b.dataset.idle === idleMode));
  for (const b of document.querySelectorAll("#ends button")) b.setAttribute("aria-pressed", String(b.dataset.ends === endsMode));
  for (const b of document.querySelectorAll("#wakes button")) b.setAttribute("aria-pressed", String(b.dataset.wakes === wakesMode));
}
function axisToggle(sel, key, apply) {
  for (const b of document.querySelectorAll(sel)) {
    b.addEventListener("click", () => {
      // Keep the moment at the middle of the view in place, as zoom does.
      const wrap = document.getElementById("chartwrap"), at = wrap.clientWidth / 2;
      const edge = () => svg.getBoundingClientRect().left - wrap.getBoundingClientRect().left;
      const ms = msAt(at - edge());
      const v = apply(b);
      try { localStorage.setItem(key, v); } catch (e) { /* storage blocked */ }
      setAxis(); paintAxis(); drawSummary(); drawChart();
      wrap.scrollLeft += edge() + x(Math.min(ms, t1)) - at;
    });
  }
}
axisToggle("#idle button", IDLE_KEY, b => (idleMode = b.dataset.idle));
axisToggle("#ends button", ENDS_KEY, b => (endsMode = b.dataset.ends));
axisToggle("#wakes button", WAKES_KEY, b => (wakesMode = b.dataset.wakes));
paintAxis();
document.getElementById("zout").addEventListener("click", () => zoom(1 / 1.5));
const ROWS_KEY = "claude-graph-rows";
function setRows(h) {
  LANE_H = h; BAR_H = h >= 24 ? 14 : 10;
  document.body.classList.toggle("compact", h < 24);
  for (const b of document.querySelectorAll("#rows button")) b.setAttribute("aria-pressed", String(+b.dataset.rows === h));
}
{
  let h = 24;
  try { if (localStorage.getItem(ROWS_KEY) === "18") h = 18; } catch (e) { /* storage blocked */ }
  setRows(h);
}
for (const b of document.querySelectorAll("#rows button")) {
  b.addEventListener("click", () => {
    try { localStorage.setItem(ROWS_KEY, b.dataset.rows); } catch (e) { /* storage blocked */ }
    setRows(+b.dataset.rows);
    redraw();
  });
}
// ⌘/Ctrl + wheel, and trackpad pinch (which Chrome and Firefox deliver as a wheel
// event with ctrlKey set). A plain wheel still scrolls: taking it would trap the
// page's own scrolling whenever the pointer crossed the chart. Deltas are batched
// per frame so a fast flick redraws once.
{
  const wrap = document.getElementById("chartwrap");
  let pending = 0, at = 0, queued = false;
  wrap.addEventListener("wheel", ev => {
    if (!ev.ctrlKey && !ev.metaKey) return;
    ev.preventDefault();
    pending += ev.deltaY * (ev.deltaMode === 1 ? 16 : ev.deltaMode === 2 ? wrap.clientHeight : 1);
    at = ev.clientX - wrap.getBoundingClientRect().left;
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      const f = Math.exp(-Math.max(-300, Math.min(300, pending)) * 0.005);
      pending = 0;
      zoom(f, at);
    });
  }, {passive: false});
  // Safari reports a pinch as gesture events with a running scale instead.
  let lastScale = 1;
  wrap.addEventListener("gesturestart", ev => { ev.preventDefault(); lastScale = 1; });
  wrap.addEventListener("gesturechange", ev => {
    ev.preventDefault();
    zoom(ev.scale / lastScale, ev.clientX - wrap.getBoundingClientRect().left);
    lastScale = ev.scale;
  });
}
// Drag to pan: a mouse drag on the chart scrolls it sideways (the wrap) and up and
// down (the page). A press that moves less than a few pixels stays a click, so bars,
// pills and diamonds keep working; touch keeps the browser's own panning.
{
  const wrap = document.getElementById("chartwrap");
  let drag = null;
  const swallow = e => { e.stopPropagation(); e.preventDefault(); };
  wrap.addEventListener("pointerdown", ev => {
    if (ev.pointerType !== "mouse" || ev.button !== 0) return;
    drag = {x: ev.clientX, y: ev.clientY, left: wrap.scrollLeft, top: window.scrollY, id: ev.pointerId, moved: false, gen: zoomGen};
  });
  wrap.addEventListener("pointermove", ev => {
    if (!drag || ev.pointerId !== drag.id) return;
    // Released somewhere this element never heard about: the drag is over.
    if ((ev.buttons & 1) === 0) { end(); return; }
    // A zoom mid-drag moved the scroll: carry on from here rather than jump back.
    if (drag.gen !== zoomGen) {
      Object.assign(drag, {x: ev.clientX, y: ev.clientY, left: wrap.scrollLeft, top: window.scrollY, gen: zoomGen});
    }
    const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
    if (!drag.moved) {
      if (Math.hypot(dx, dy) < 4) return;
      drag.moved = true;
      wrap.setPointerCapture(ev.pointerId);
      wrap.classList.add("panning");
      tip(null);
    }
    wrap.scrollLeft = drag.left - dx;
    window.scrollTo(window.scrollX, drag.top - dy);
  });
  function end() {
    if (drag && drag.moved) {
      wrap.classList.remove("panning");
      // The click that ends a drag isn't a selection. Not every browser fires one
      // after a captured drag, so the guard lapses on the next tick either way.
      wrap.addEventListener("click", swallow, {capture: true, once: true});
      setTimeout(() => wrap.removeEventListener("click", swallow, {capture: true}), 0);
    }
    drag = null;
  }
  // On window, not the wrap: before capture starts, the release can land anywhere.
  window.addEventListener("pointerup", end);
  window.addEventListener("pointercancel", end);
}
if (doc.seed && byId.has(doc.seed)) selected = doc.seed;
relayout();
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
