// timeline kit: the time axis shared by claude-graph's and workstream's timeline pages.
//
// The canonical copy lives in claude-graph/claude_graph/. workstream/workstream/ holds
// a byte-identical copy (`just sync-timeline-kit`), because the two packages install
// separately and each page has to be self-contained; a drift test fails when they
// differ. Edit this one, then sync.
//
// The kit owns how time maps to x and how the axis looks: idle-gap collapse, ticks,
// gap bands, the "now" line, and the settings behind them. Each page still owns its
// rows and marks and calls `TimelineKit.axisSvg` to draw the axis behind them.
"use strict";
const TimelineKit = (() => {
  const HOUR = 36e5;
  // A collapsed gap takes the same width at any zoom, so it stays visible as a break
  // rather than shrinking to nothing when zoomed out.
  const GAP_PX = 30;
  const THRESHOLDS = {"90m": 90 * 6e4, "3h": 3 * HOUR, "6h": 6 * HOUR};

  // ---------------------------------------------------------------- color
  // One hue per project, the same on both pages. A project's slot comes from a hash
  // of its name rather than its rank among the projects shown, so it keeps its color
  // whatever else a page happens to show. Two names hashing to one slot can't both
  // have it: the later name (in sort order) moves to the next free slot, so only a
  // colliding pair's colors depend on the company they keep.
  const PALETTE = ["#4e79a7", "#f28e2b", "#59a14f", "#e15759", "#76b7b2", "#edc948",
    "#b07aa1", "#ff9da7", "#9c755f", "#86bc86", "#d37295", "#8cd17d"];
  // A session with no known project stays out of the palette, so it never takes a
  // slot a real project wanted.
  const NO_PROJECT = "#9a978f";
  function hashSlot(name) {
    let h = 0x811c9dc5;  // FNV-1a, 32-bit
    for (let i = 0; i < name.length; i++) h = Math.imul(h ^ name.charCodeAt(i), 0x01000193);
    return (h >>> 0) % PALETTE.length;
  }
  function projectColors(names) {
    const out = new Map(), used = new Set();
    for (const name of [...new Set(names)].sort()) {
      if (!name || name === "?") { out.set(name, NO_PROJECT); continue; }
      let slot = hashSlot(name);
      // Past 12 projects every slot is taken, and sharing the hashed one beats probing forever.
      for (let n = 0; used.has(slot) && n < PALETTE.length; n++) slot = (slot + 1) % PALETTE.length;
      used.add(slot);
      out.set(name, PALETTE[slot]);
    }
    return out;
  }

  // ---------------------------------------------------------------- marks
  // The shape of every mark either page draws. A page draws only the marks that suit
  // it (the two tools show different things), but a mark drawn in both, or adopted by
  // the other page later, comes out the same. Each returns {tag, attrs}: claude-graph
  // builds DOM nodes from it, workstream writes markup with `markSvg`.
  const BAR_H = 14;
  // An active stretch. Hue is the project's; role, where a page has one, is the
  // outline: "solid" (canonical, or no role) or "outline" (anything else).
  function bar({x0, x1, cy, color, h = BAR_H, style = "solid"}) {
    const attrs = {x: x0, y: cy - h / 2, width: Math.max(2, x1 - x0), height: h, rx: 3};
    if (style === "outline") Object.assign(attrs, {fill: `color-mix(in srgb, ${color} 22%, var(--tk-panel))`, stroke: color, "stroke-width": 1.5});
    else attrs.fill = color;
    return {tag: "rect", attrs};
  }
  // A dashed hop from one session's end to the next one's start in the same pane (/clear).
  function lineage({xa, ya, xb, yb}) {
    const mid = (xa + xb) / 2;
    return {tag: "path", attrs: {d: `M${xa},${ya} C${mid},${ya} ${mid},${yb} ${xb},${yb}`, class: "tk-lineage"}};
  }
  // A session still running, at its bar's end.
  const liveDot = ({cx, cy}) => ({tag: "circle", attrs: {cx, cy, r: 4, class: "tk-live"}});
  // A prompt a person typed: a tick standing proud of the bar.
  const promptTick = ({x, cy, h = BAR_H}) => ({tag: "rect", attrs: {x: x - 1, y: cy - h / 2 - 3, width: 2, height: h + 6, class: "tk-prompt"}});
  // Compaction or resume: a chevron just over the bar, leaving the diamond to mean
  // frontier. It ends a pixel above the bar, low enough to stay off the row's top edge.
  const chevron = ({x, cy, h = BAR_H}) => ({tag: "path", attrs: {d: `M${x - 4},${cy - h / 2 - 6} l4,5 l4,-5`, class: "tk-chevron"}});
  // A PR: filled once settled (merged or closed), a ring while open, so state doesn't
  // rest on color alone.
  function prMark({cx, cy, color, settled}) {
    return {tag: "circle", attrs: {cx, cy, r: 5, fill: settled ? color : "var(--tk-panel)", stroke: color, "stroke-width": 2}};
  }
  // A subagent's run, under its parent's bar and in the parent's hue.
  const subStrip = ({x0, x1, y, color}) => ({tag: "rect", attrs: {x: x0, y, width: Math.max(2, x1 - x0), height: 4, rx: 1, fill: color, opacity: 0.55}});

  const escAttr = v => String(v).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
  // Markup for a mark, with `extra` attributes (a tooltip, say) escaped here.
  function markSvg(m, extra = {}) {
    const attrs = Object.entries({...m.attrs, ...extra}).map(([k, v]) => ` ${k}="${escAttr(v)}"`).join("");
    return `<${m.tag}${attrs}/>`;
  }

  // ---------------------------------------------------------------- settings
  // Shared keys, so a choice made on one page holds on the other. `legacy` names a
  // page's older key, read once so an existing choice survives the move.
  const PREFIX = "timeline-kit-";
  const CHOICES = {idle: ["collapse", "show"], threshold: Object.keys(THRESHOLDS), ends: ["last", "now"], prompts: ["on", "off"],
    theme: ["auto", "light", "dark"], weekends: ["show", "dim"]};
  const DEFAULTS = {idle: "collapse", threshold: "3h", ends: "last", prompts: "on", theme: "auto", weekends: "show"};
  function loadSettings(legacy = {}) {
    const out = {...DEFAULTS};
    for (const name of Object.keys(CHOICES)) {
      let v = null;
      try {
        v = localStorage.getItem(PREFIX + name);
        // An older page key's choice moves to the shared key, so the other page sees it too.
        if (v == null && legacy[name]) {
          v = localStorage.getItem(legacy[name]);
          if (CHOICES[name].includes(v)) localStorage.setItem(PREFIX + name, v);
        }
      } catch (e) { /* storage blocked: defaults for this visit */ }
      if (CHOICES[name].includes(v)) out[name] = v;
    }
    return out;
  }
  function saveSetting(name, value) {
    try { localStorage.setItem(PREFIX + name, value); } catch (e) { /* storage blocked */ }
  }

  // ---------------------------------------------------------------- gaps
  // Stretches of at least `minMs` in which none of `intervals` ([[a, b]] in ms) is
  // active, between t0 and t1: [[a, b]], sorted and disjoint. A point event is an
  // interval with a == b, and splits a gap like any other activity.
  function findGaps(intervals, t0, t1, minMs) {
    const all = intervals.filter(([a, b]) => !isNaN(a) && !isNaN(b)).sort((p, q) => p[0] - q[0]);
    const gaps = [];
    let end = t0;
    for (const [a, b] of all) {
      if (a - end >= minMs) gaps.push([end, a]);
      if (b > end) end = b;
    }
    if (t1 - end >= minMs) gaps.push([end, t1]);
    return gaps;
  }

  // ---------------------------------------------------------------- scale
  // Linear in time, except across a collapsed gap, which maps onto GAP_PX; a line
  // crossing one is interpolated through it. x() runs per mark per redraw, hence the
  // binary search.
  function scale({t0, t1, gaps = [], pxPerHour, left = 0}) {
    const cut = [];
    let acc = 0;
    for (const [a, b] of gaps) { cut.push(acc); acc += b - a; }
    const x = ms => {
      let lo = 0, hi = gaps.length;
      while (lo < hi) { const m = (lo + hi) >> 1; if (gaps[m][0] < ms) lo = m + 1; else hi = m; }
      if (lo === 0) return left + (ms - t0) / HOUR * pxPerHour;
      const i = lo - 1, [a, b] = gaps[i];
      const xa = left + (a - t0 - cut[i]) / HOUR * pxPerHour + i * GAP_PX;
      if (ms <= b) return xa + (ms - a) / (b - a) * GAP_PX;
      return xa + GAP_PX + (ms - b) / HOUR * pxPerHour;
    };
    // The inverse, for zoom to keep the moment under the cursor in place.
    const msAt = px => {
      let base = t0, from = left;
      for (const [a, b] of gaps) {
        const xa = x(a);
        if (px < xa) break;
        if (px <= xa + GAP_PX) return a + (px - xa) / GAP_PX * (b - a);
        base = b; from = xa + GAP_PX;
      }
      return base + (px - from) / pxPerHour * HOUR;
    };
    const inGap = ms => gaps.some(([a, b]) => ms > a && ms < b);
    return {x, msAt, inGap, t0, t1, gaps, pxPerHour, left, keptMs: t1 - t0 - acc};
  }

  // Pixels per hour that fit the time left after collapsing into `room` pixels.
  function fitPxPerHour({t0, t1, gaps = [], room, min = 2, max = 400}) {
    const kept = t1 - t0 - gaps.reduce((acc, [a, b]) => acc + b - a, 0);
    const usable = Math.max(200, room - gaps.length * GAP_PX);
    return Math.max(min, Math.min(max, usable / Math.max(HOUR / 4, kept) * HOUR));
  }

  // ---------------------------------------------------------------- axis
  const esc = s => String(s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const pad = n => String(n).padStart(2, "0");
  const fmtDay = ms => new Date(ms).toLocaleDateString([], {weekday: "short", month: "2-digit", day: "2-digit"});
  const fmtClock = ms => { const d = new Date(ms); return pad(d.getHours()) + ":" + pad(d.getMinutes()); };
  const fmtWhen = ms => new Date(ms).toLocaleString([], {month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit"});
  function fmtDur(ms) {
    const m = Math.round(ms / 6e4);
    if (m < 60) return m + "m";
    const h = Math.floor(m / 60);
    return h < 24 ? h + "h" + (m % 60 ? pad(m % 60) + "m" : "") : Math.floor(h / 24) + "d" + (h % 24 ? h % 24 + "h" : "");
  }
  // Band labels round to whole hours to fit GAP_PX; the tooltip has the exact span.
  function bandLabel(ms) {
    const h = Math.round(ms / HOUR);
    if (h < 1) return Math.round(ms / 6e4) + "m";
    return h < 24 ? h + "h" : Math.floor(h / 24) + "d" + (h % 24 ? h % 24 + "h" : "");
  }
  // Tick spacing in minutes: the smallest step that leaves room for a label.
  const STEPS = [15, 30, 60, 120, 180, 360, 720, 1440];

  // The axis as SVG markup, to sit behind the page's rows: gridlines from the axis
  // down to `height`, tick labels, a hatched band per gap, and the "now" line when the
  // axis runs to now. `axisH` is the height the page leaves above its first row.
  // ticks "one": one label row; a midnight shows the day, any other tick the time.
  // ticks "two": the day on top wherever it changes, the time beneath every tick.
  // tip "title" uses a native tooltip; "data-tip" leaves it to the page's own.
  // weekends: shade each Saturday and Sunday (local time), so work days stand out.
  function axisSvg(sc, {height, axisH = 28, ticks = "one", tip = "title", now = false, weekends = false}) {
    const {x, inGap, t0, t1, gaps, pxPerHour} = sc;
    const out = [];
    out.push(`<defs><pattern id="tk-gaphatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)" class="tk-gaphatch"><line x1="0" y1="0" x2="0" y2="6"/></pattern></defs>`);
    const tipAttr = text => (tip === "data-tip" ? ` data-tip="${esc(text)}"` : "");
    const tipTitle = text => (tip === "title" ? `<title>${esc(text)}</title>` : "");

    // Weekend shading goes under everything.
    if (weekends) out.push(weekendSvg(sc, {top: axisH - 14, height}));

    // Bands first, so gridlines and labels paint over them. Two gaps split by a brief
    // blip sit side by side, so a band label that would overprint the last is left off.
    const labels = [];  // [x, text, row]
    let bandFree = -Infinity;
    for (const [a, b] of gaps) {
      const xa = x(a), lbl = bandLabel(b - a);
      // The stretch after the newest activity, under ends: now, may be work the page
      // was generated too early to hold, so it isn't called idle.
      const tail = now && b === t1;
      const text = tail
        ? `no activity in this page for ${fmtDur(b - a)}: ${fmtWhen(a)} → now (the page holds activity up to when it was generated)`
        : `idle ${fmtDur(b - a)}: ${fmtWhen(a)} → ${fmtWhen(b)}`;
      out.push(`<g class="tk-gap"${tipAttr(text)}>${tipTitle(text)}<rect x="${xa}" y="${axisH - 12}" width="${GAP_PX}" height="${Math.max(0, height - axisH + 12)}"/>`);
      if (xa >= bandFree) {
        out.push(`<text x="${xa + GAP_PX / 2}" y="${axisH - 2}">${esc(lbl)}</text>`);
        bandFree = xa + GAP_PX / 2 + lbl.length * 3.2 + 4;
      }
      out.push("</g>");
      // A gap swallows midnights, so the day it ends on is labelled at its right edge.
      if (b < t1 && new Date(a).toDateString() !== new Date(b).toDateString()) labels.push([xa + GAP_PX + 3, fmtDay(b), "day"]);
    }

    // Ticks advance by calendar fields, not fixed milliseconds, so a DST change in the
    // window doesn't slide every later midnight to 23:00. Ticks inside a gap are
    // dropped; labels that would overprint an earlier one are skipped, but their
    // gridline still draws.
    const minLabelPx = ticks === "two" ? 52 : 48;
    const step = STEPS.find(m => m / 60 * pxPerHour >= minLabelPx) || 1440;
    const d = new Date(t0);
    d.setHours(0, 0, 0, 0);
    const advance = () => (step === 1440 ? d.setDate(d.getDate() + 1) : d.setMinutes(d.getMinutes() + step));
    let firstTick = true;
    for (; d.getTime() <= t1; advance()) {
      const ms = d.getTime();
      if (ms < t0 || inGap(ms)) continue;
      const isDay = d.getHours() === 0 && d.getMinutes() === 0;
      const xx = x(ms);
      out.push(`<line x1="${xx}" x2="${xx}" y1="${axisH - 14}" y2="${height}" class="tk-grid${isDay ? " tk-day" : ""}"/>`);
      if (ticks === "two") {
        if (isDay || firstTick) labels.push([xx + 3, fmtDay(ms), "day"]);
        labels.push([xx + 3, fmtClock(ms), "time"]);
      } else {
        labels.push([xx + 3, isDay ? fmtDay(ms) : fmtClock(ms), isDay ? "day" : "time"]);
      }
      firstTick = false;
    }
    if (now) {
      const xn = x(t1);
      out.push(`<line x1="${xn}" x2="${xn}" y1="${axisH - 14}" y2="${height}" class="tk-now"/>`);
      labels.push([xn + 3, "now", ticks === "two" ? "day" : "time"]);
    }

    // One label row, or two (day above time); each row skips what would overprint.
    labels.sort((p, q) => p[0] - q[0]);
    const rows = ticks === "two" ? {day: 12, time: 26} : {day: 12, time: 12};
    const free = {12: -Infinity, 26: -Infinity};
    for (const [lx, text, row] of labels) {
      const y = rows[row];
      if (lx < free[y]) continue;
      out.push(`<text x="${lx}" y="${y}" class="tk-label${row === "day" ? " tk-daylabel" : ""}">${esc(text)}</text>`);
      free[y] = lx + text.length * 6.2 + 6;
    }
    return out.join("");
  }

  // A translucent band over each Saturday and Sunday (local time), from `top` down to
  // `height`. axisSvg draws it under the rows; a page whose rows paint opaque
  // backgrounds draws it over them instead. A weekend inside a collapsed gap maps
  // onto the gap band, where the hatching already says nothing happened.
  function weekendSvg(sc, {top, height}) {
    const {x, t0, t1} = sc, out = [];
    const d = new Date(t0);
    d.setHours(0, 0, 0, 0);
    for (; d.getTime() <= t1; d.setDate(d.getDate() + 1)) {
      const day = d.getDay();
      if (day !== 0 && day !== 6) continue;
      const next = new Date(d);
      next.setDate(next.getDate() + 1);
      const xa = x(Math.max(d.getTime(), t0)), xb = x(Math.min(next.getTime(), t1));
      if (xb > xa) out.push(`<rect class="tk-weekend" x="${xa}" y="${top}" width="${xb - xa}" height="${Math.max(0, height - top)}"/>`);
    }
    return out.join("");
  }

  // ---------------------------------------------------------------- controls
  // A segmented toggle: one button per [value, label, title], the current one pressed.
  function segToggle(container, options, current, onPick) {
    container.classList.add("seg-toggle");
    container.replaceChildren();
    for (const [value, label, title] of options) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = label;
      if (title) b.title = title;
      b.dataset.value = value;
      b.setAttribute("aria-pressed", String(value === current));
      b.addEventListener("click", () => {
        for (const o of container.querySelectorAll("button")) o.setAttribute("aria-pressed", String(o === b));
        onPick(value);
      });
      container.append(b);
    }
  }

  // One labelled toggle for a kit setting, saved on pick; its buttons sit in #tk-<name>.
  function controlGroup(host, settings, onChange, label, name, options) {
    const wrap = document.createElement("span");
    wrap.className = "tk-control";
    const l = document.createElement("span");
    l.className = "tk-control-label";
    l.textContent = label + ":";
    const seg = document.createElement("span");
    seg.id = "tk-" + name;
    segToggle(seg, options, settings[name], value => {
      settings[name] = value;
      saveSetting(name, value);
      onChange(name, value);
    });
    wrap.append(l, seg);
    host.append(wrap);
  }

  // The axis settings as toggles, in `host` (any element): idle, threshold, ends, weekends.
  // `onChange(name, value)` runs after the setting is saved.
  function axisControls(host, settings, onChange) {
    const group = (label, name, options) => controlGroup(host, settings, onChange, label, name, options);
    group("idle", "idle", [
      ["show", "show", "draw idle hours at full width"],
      ["collapse", "collapse", "squeeze each stretch with no activity into a narrow band"],
    ]);
    group("over", "threshold", Object.keys(THRESHOLDS).map(k => [k, k, `collapse stretches of ${k} or more with no activity`]));
    group("ends", "ends", [
      ["last", "last activity", "the axis stops at the latest activity"],
      ["now", "now", "the axis runs to now, so a quiet spell since the last activity shows"],
    ]);
    group("weekends", "weekends", [
      ["show", "show", "draw Saturdays and Sundays like any other day"],
      ["dim", "dim", "shade Saturdays and Sundays, so work days stand out"],
    ]);
  }

  // Toggles for optional mark layers: prompt ticks, for now. Only workstream draws
  // prompt ticks, so only its page shows this; the setting is a kit one so a page that
  // adopts the ticks later shares the choice.
  function markControls(host, settings, onChange) {
    controlGroup(host, settings, onChange, "prompts", "prompts", [
      ["on", "on", "a tick at each prompt a person typed"],
      ["off", "off", "hide prompt ticks"],
    ]);
  }

  // ------------------------------------------------------------------ theme
  // "auto" leaves the OS preference in charge. Each page also applies the saved choice
  // in a <head> script, before first paint, so a dark choice doesn't flash light.
  function applyTheme(choice) {
    if (choice === "light" || choice === "dark") document.documentElement.dataset.theme = choice;
    else delete document.documentElement.dataset.theme;
  }
  function themeControl(host, settings) {
    applyTheme(settings.theme);
    const seg = document.createElement("span");
    seg.id = "tk-theme";
    seg.title = "theme";
    segToggle(seg, [["auto", "auto", "follow the system setting"], ["light", "light"], ["dark", "dark"]],
      settings.theme, value => { settings.theme = value; saveSetting("theme", value); applyTheme(value); });
    host.append(seg);
  }

  // ---------------------------------------------------------- project chips
  // A filter by project: with none chosen every project shows, and every chip is lit
  // to say so; "all" pressed beside unlit chips read as a broken selector. Clicking a
  // lit chip then narrows to that project alone, and after that each click toggles
  // its project. Choosing every project, or unchoosing the last, is the same as none. Chips rather than <select multiple>, which needs modifier keys on
  // desktop and a modal picker on a phone. `chosen` is the caller's Set; `onChange`
  // runs after each change. Returns a function that redraws the chips' state.
  function projectChips(host, projects, colors, chosen, onChange) {
    host.classList.add("tk-chips");
    const button = (label, title) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = label;
      if (title) b.title = title;
      host.append(b);
      return b;
    };
    const any = button("all", "show every project");
    any.className = "tk-any";
    any.addEventListener("click", () => { chosen.clear(); sync(); onChange(); });
    const chips = projects.map(p => {
      const b = button(p);
      b.dataset.p = p;
      b.style.setProperty("--c", colors.get(p));
      b.addEventListener("click", () => {
        chosen.has(p) ? chosen.delete(p) : chosen.add(p);
        if (chosen.size === projects.length) chosen.clear();
        sync(); onChange();
      });
      return b;
    });
    function sync() {
      any.setAttribute("aria-pressed", String(chosen.size === 0));
      for (const b of chips) b.setAttribute("aria-pressed", String(chosen.size === 0 || chosen.has(b.dataset.p)));
    }
    sync();
    return sync;
  }

  return {
    HOUR, GAP_PX, THRESHOLDS, DEFAULTS, PALETTE, NO_PROJECT,
    projectColors, hashSlot,
    BAR_H, bar, lineage, liveDot, promptTick, chevron, prMark, subStrip, markSvg,
    loadSettings, saveSetting, findGaps, scale, fitPxPerHour, axisSvg, weekendSvg, segToggle, axisControls, markControls,
    applyTheme, themeControl, projectChips,
    fmtDur, fmtDay, fmtClock,
  };
})();
