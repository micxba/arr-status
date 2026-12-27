"use strict";
// Titles and messages come from indexers, so everything is added as text, never as HTML.

const $ = (id) => document.getElementById(id);
const KINDS = { movie: "Movie", tv: "TV", book: "Audio" };
const ui = { data: null, filter: "flying", search: "", open: new Set(), all: new Set(), route: null, lines: "cables", failed: false };

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (key === "onclick") node.onclick = value;
    else if (key === "p") node.style.setProperty("--p", `${Math.max(0, Math.min(100, value))}%`);
    else node.setAttribute(key, value);
  }
  node.append(...children.flat().filter((c) => c != null && c !== ""));
  return node;
}
function svg(tag, attrs) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}
function age(time) {
  if (!time) return "";
  const minutes = Math.max(0, (Date.now() - new Date(time)) / 60000);
  if (minutes < 1) return "just now";
  const [n, unit] = minutes < 60 ? [minutes, "min"] : minutes < 1440 ? [minutes / 60, "hour"] : [minutes / 1440, "day"];
  const whole = Math.floor(n);
  return `${whole} ${unit}${whole === 1 || unit === "min" ? "" : "s"}`;
}
function day(time) {
  if (!time) return "";
  const date = new Date(time);
  const old = date.getFullYear() !== new Date().getFullYear();
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric", ...(old && { year: "numeric" }) });
}
function size(bytes) {
  let unit = 0;
  while (bytes >= 1024 && unit < 4) { bytes /= 1024; unit++; }
  return `${bytes.toFixed(unit > 3 ? 1 : 0)} ${["B", "KiB", "MiB", "GiB", "TiB"][unit]}`;
}
const items = () => ui.data.groups.flatMap((g) => g.items);
const link = ({ label, url }) => el("a", { class: "button", href: url, target: "_blank", rel: "noopener" }, `${label} ↗`);

/* ---- Header and tiles ---- */

function drawStatus() {
  const { data } = ui;
  const node = $("status");
  if (!data) return;
  const used = data.apps.filter((a) => a.configured);
  const down = used.filter((a) => a.error);
  const read = age(data.time);
  node.className = ui.failed || down.length ? "bad" : "";
  node.textContent = ui.failed
    ? `Lost contact with the dashboard server. Showing data from ${read === "just now" ? read : read + " ago"}.`
    : !used.length ? "No apps set up yet. Use “Set up apps” to start."
    : `${used.length} apps · ${down.length ? down.map((a) => a.name).join(", ") + " not answering" : "all answering"} · read ${read === "just now" ? read : read + " ago"}`;
  $("demo").hidden = !data.demo;
}

function drawTiles() {
  const { counts: c, cards } = ui.data;
  const tile = (label, value, tone, sub, filter) =>
    el("button", { class: "tile", "aria-pressed": String(ui.filter === filter), onclick: () => setFilter(filter) },
      el("span", {}, label), el("div", {}, el("b", { class: tone }, String(value)), sub));
  const card = (label, key) => {
    const { value, tone, url } = cards[key];
    const [, n, rest] = value.match(/^([\d,]+) (.*)$/) || [null, tone === "good" || tone === "muted" ? "0" : "–", value];
    return el(url ? "a" : "div", { class: "tile", href: url, target: url && "_blank", rel: "noopener" },
      el("span", {}, label), el("div", {}, el("b", { class: tone }, n), rest));
  };
  const split = [[c.movies, "movies"], [c.tv, "TV"], [c.books, "audio"]].filter(([n]) => n).map(([n, t]) => `${n} ${t}`).join(" · ");
  $("tiles").replaceChildren(
    tile("In flight", c.flying, "", split, "flying"),
    tile("Stuck", c.stuck, c.stuck ? "bad" : "good", c.oldest ? `oldest ${age(c.oldest)}` : "nothing to fix", "stuck"),
    tile("Ready", c.ready, "good", "in the last 30 days", "ready"),
    card("Subtitles (Bazarr)", "bazarr"),
    card("Jellyfin", "jellyfin"));
}

/* ---- Flow diagram ---- */

const TOP = 75, MID = 133, LOW = 191, BOOKS = 304;
const SPOTS = {
  seerr: [75, MID, "Se"], radarr: [230, TOP, "R"], sonarr: [230, LOW, "S"], indexer: [410, MID, "Gk"],
  sabnzbd: [590, MID, "SB"], downloads: [770, MID, "DL"], movies: [935, TOP, "MV"], tv: [935, LOW, "TV"],
  bazarr: [1070, MID, "Bz"], jellyfin: [1217, MID, "Jf"], shelfmark: [230, BOOKS, "Sm"], audiobookshelf: [1217, BOOKS, "Ab"],
};
const curve = (x1, y1, x2, y2) => { const m = (x1 + x2) / 2; return `M${x1} ${y1}C${m} ${y1} ${m} ${y2} ${x2} ${y2}`; };
// Each stop is [stage a title is at once it has passed this stretch, path]
function stretches(kind, d = 0) {
  if (kind === "book") return [["audiobookshelf", `M299 ${BOOKS + d}H1148`]];
  const y = (kind === "movie" ? TOP : LOW) + d, mid = MID + (kind === "movie" ? -5 : 5) + d;
  return [
    [kind === "movie" ? "radarr" : "sonarr", curve(144, mid, 161, y)],
    ["indexer", curve(299, y, 341, mid)],
    ["sabnzbd", `M479 ${mid}H521`],
    ["downloads", `M659 ${mid}H701`],
    ["library", curve(839, mid, 866, y)],
    ["jellyfin", `M1004 ${y}H1118C1143 ${y} 1128 ${mid} 1148 ${mid}`],
  ];
}

function drawFlow() {
  const { cards } = ui.data;
  const all = items();
  const picked = all.find((i) => i.id === ui.route);
  if (!picked) ui.route = null;
  const canvas = svg("svg", { width: 1290, height: 350, "aria-hidden": "true" });
  canvas.append(svg("path", { class: "subs", d: `M1070 ${TOP}V${LOW}` }));
  for (const kind of ["movie", "tv", "book"]) {
    const list = all.filter((i) => i.type === kind && i.group !== "ready");
    const order = kind === "book" ? ["shelfmark", "audiobookshelf"] : ["seerr", ...stretches(kind).map(([s]) => s)];
    const goal = picked?.type === kind ? order.indexOf(picked.stage) : 0;
    stretches(kind).forEach(([, path], n) => {
      const on = goal > n ? " on" : "";
      if (ui.lines === "cables" || on) {
        canvas.append(svg("path", { class: `cable ${kind}${on}`, d: path }), svg("path", { class: "pulse", d: path }));
        return;
      }
      const through = Math.min(12, list.filter((i) => order.indexOf(i.stage) > n).length);
      for (let k = 0; k < through; k++) {
        canvas.append(svg("path", { class: `cable thin ${kind}`, d: stretches(kind, (k - (through - 1) / 2) * 1.8)[n][1] }));
      }
    });
  }
  const nodes = Object.entries(SPOTS).map(([key, [x, y, logo]]) => {
    const c = cards[key];
    return el(c.url ? "a" : "div", { class: `app${x > 1000 ? " late" : ""}${key === "bazarr" ? " slim" : ""}`, style: `left:${x}px;top:${y}px`, href: c.url, target: c.url && "_blank", rel: "noopener", tabindex: 0 },
      el("i", { class: "logo", style: "font-style:normal", "aria-hidden": "true" }, logo),
      el("b", {}, c.name), el("span", { class: "role" }, c.role), el("span", { class: c.tone }, c.value),
      c.badge && el("span", { class: "badge" }, c.badge),
      c.about.length ? el("span", { class: "about" }, c.about.map((line) => el("span", {}, line))) : null);
  });
  const chips = [];
  for (const [stage, x] of [["indexer", 410], ["sabnzbd", 590], ["downloads", 770]]) {
    for (const kind of ["movie", "tv"]) {
      chips.push(chipStack(all.filter((i) => i.stage === stage && i.type === kind), x, kind === "movie" ? MID - 47 : MID + 40, kind === "movie"));
    }
  }
  chips.push(chipStack(all.filter((i) => i.stage === "shelfmark"), 410, BOOKS - 9, false, 1));
  $("flow").replaceChildren(canvas, ...nodes, ...chips.filter(Boolean));
  $("flow").classList.toggle("routed", Boolean(ui.route));
}

function chipStack(list, x, y, above, max = 2) {
  if (!list.length) return null;
  list = [...list].sort((a, b) => b.stuck - a.stuck);
  const shown = list.slice(0, max);
  if (ui.route && !shown.some((i) => i.id === ui.route)) {
    const picked = list.find((i) => i.id === ui.route);
    if (picked) shown[shown.length - 1] = picked;
  }
  const chips = shown.map((i) => el("button", { class: `chip${i.stuck ? " stuck" : ""}`, title: i.title, "aria-pressed": String(ui.route === i.id), onclick: () => pick(i) },
    el("span", {}, i.title), el("em", {}, i.stuck ? "stuck" : i.progress != null ? `${Math.round(i.progress)}%` : "waiting")));
  const more = list.length - shown.length;
  return el("div", { class: `chips${above ? " above" : ""}`, style: `left:${x}px;top:${y}px` }, chips, more ? `+${more} more` : null);
}

function pick(item) {
  const off = ui.route === item.id;
  ui.route = off ? null : item.id;
  if (!off) {
    ui.open.add(item.id);
    ui.all.add(item.group);
    ui.search = $("search").value = "";
    if (ui.filter === "stuck" && !item.stuck) ui.filter = "flying";
    if (ui.filter === "ready" && item.group !== "ready") ui.filter = "flying";
  }
  draw();
}

/* ---- Request list ---- */

const FILTERS = {
  flying: ["In flight", (g) => g.key !== "ready"], stuck: ["Stuck", (g) => g.stuck],
  ready: ["Ready", (g) => g.key === "ready"], all: ["All", () => true],
};
function setFilter(filter) { ui.filter = filter; draw(); }

function drawList() {
  const { groups } = ui.data;
  $("filters").replaceChildren(...Object.entries(FILTERS).map(([key, [label, test]]) =>
    el("button", { "aria-pressed": String(ui.filter === key), onclick: () => setFilter(key) }, label,
      el("small", {}, String(groups.filter(test).reduce((n, g) => n + g.items.length, 0))))));
  const wanted = ui.search.trim().toLowerCase();
  const shown = groups.filter(FILTERS[ui.filter][1])
    .map((g) => ({ ...g, items: g.items.filter((i) => i.title.toLowerCase().includes(wanted)) }))
    .filter((g) => g.items.length);
  $("groups").replaceChildren(...(shown.length ? shown.map(drawGroup)
    : [el("p", { class: "empty" }, wanted ? "No title matches your search here." : ui.filter === "stuck" ? "Nothing is stuck." : "Nothing here right now.")]));
}

function drawGroup(group) {
  const whole = ui.all.has(group.key) || ui.search || group.items.length <= 7;
  const rows = whole ? group.items : group.items.slice(0, 6);
  return el("section", { class: "group" },
    el("div", { class: "group-head" },
      el("i", { class: `dot${group.stuck ? " stuck" : group.key === "ready" ? " ready" : ""}` }), el("h3", {}, group.title),
      el("span", { class: `pill${group.stuck ? " bad" : ""}` }, String(group.items.length)),
      el("div", { class: "links" }, group.links.map(link))),
    el("p", { class: "note" }, group.note),
    rows.map(drawRow),
    whole ? null : el("button", { class: "quiet show-all", onclick: () => { ui.all.add(group.key); drawList(); } }, `Show all ${group.items.length}`));
}

function drawRow(item) {
  const open = ui.open.has(item.id);
  const reason = item.reasons[0];
  const toggle = () => { open ? ui.open.delete(item.id) : ui.open.add(item.id); drawList(); };
  return el("div", { class: "row" },
    el("button", { id: `row-${item.id}`, "aria-expanded": String(open), onclick: toggle },
      el("span", { class: `kind ${item.type}` }, KINDS[item.type]),
      el("span", {}, el("b", {}, item.title, item.year ? el("span", { class: "year" }, ` (${item.year})`) : null),
        el("small", {}, `${item.sub} ${day(item.sub_date)}`)),
      el("span", { class: "state" },
        item.progress == null ? null : el("span", { class: `bar${item.stuck ? " stuck" : ""}` }, el("i", { p: item.progress }), `${Math.round(item.progress)}%`),
        el("span", { class: "reason" }, item.detail), reason ? el("small", { class: "reason" }, reason) : null),
      el("span", { class: "age" }, age(item.since)), el("span", { class: "arrow", "aria-hidden": "true" }, "▼")),
    open ? el("div", { class: "more" },
      item.reasons.length ? el("ul", {}, item.reasons.map((r) => el("li", {}, r))) : null,
      item.facts.length ? el("dl", {}, item.facts.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)])) : null,
      el("div", { class: "links" }, item.links.map(link))) : null);
}

/* ---- Library & storage ---- */

function drawLibrary() {
  const s = ui.data.storage;
  const meter = (label, note, percent, kind = "") =>
    el("div", { class: `meter ${kind}` }, el("div", {}, el("b", {}, label), el("span", {}, note)), el("i", { p: percent }));
  const most = Math.max(1, ...s.sizes.map((x) => x.size));
  const top = Math.max(1, ...s.largest.map((x) => x.size));
  const none = (text) => el("p", { class: "note" }, text);
  const j = s.jellyfin;
  $("page-library").replaceChildren(
    el("div", { class: "panel" }, el("h2", {}, "Disks"),
      s.disks.length ? s.disks.map((d) => {
        const used = 100 * (1 - d.free / d.total);
        return meter(d.paths.join(", "), `${size(d.free)} free of ${size(d.total)} · ${Math.round(used)}% used`, used, used > 90 ? "full" : "");
      }) : none("Radarr and Sonarr haven't reported any disks yet.")),
    el("div", { class: "panel" }, el("h2", {}, "Space by library"),
      s.sizes.map((x) => meter(x.label, size(x.size), (100 * x.size) / most, x.type)),
      j.movies == null ? null : el("p", { class: "note", style: "margin-top:16px" },
        `Jellyfin lists ${j.movies.toLocaleString()} movies, ${(j.shows || 0).toLocaleString()} shows and ${(j.episodes || 0).toLocaleString()} episodes.`)),
    el("div", { class: "panel", style: "grid-column:1/-1" }, el("h2", {}, "Largest titles"),
      s.largest.length ? s.largest.map((x) => meter(x.title, `${KINDS[x.type]} · ${size(x.size)}`, (100 * x.size) / top, x.type))
        : none("Nothing in the library yet.")));
}

function drawSetup() {
  $("setup-apps").replaceChildren(...ui.data.apps.map((a) => el("div", { class: "setup-row" }, el("b", {}, a.name),
    a.configured ? el("span", { class: a.error ? "bad" : "good" }, a.error || "Connected")
      : el("span", { class: "muted" }, "Not set up. Add ", el("code", {}, `${a.key.toUpperCase()}_URL`)))));
}

/* ---- Page ---- */

function draw() {
  if (!ui.data) return;
  // Redrawing replaces the buttons, so put keyboard focus back where it was
  const focused = document.activeElement?.id;
  drawStatus(); drawTiles(); drawFlow(); drawList(); drawLibrary(); drawSetup();
  if (focused) $(focused)?.focus({ preventScroll: true });
}

async function load() {
  let wait = 15000;
  try {
    const response = await fetch("api/state");
    if (!response.ok) throw new Error(String(response.status));
    const data = await response.json();
    ui.failed = false;
    if (data.loading) wait = 1000;
    else if (data.time !== ui.data?.time) { ui.data = data; draw(); }
  } catch { ui.failed = true; if (!ui.data) { $("status").textContent = "Can't reach the dashboard server."; $("status").className = "bad"; } }
  drawStatus();
  setTimeout(load, wait);
}

for (const button of document.querySelectorAll("[data-page]")) button.onclick = () => {
  for (const other of document.querySelectorAll("[data-page]")) {
    other.setAttribute("aria-pressed", String(other === button));
    $(`page-${other.dataset.page}`).hidden = other !== button;
  }
};
for (const button of document.querySelectorAll("[data-lines]")) button.onclick = () => {
  ui.lines = button.dataset.lines;
  for (const other of document.querySelectorAll("[data-lines]")) other.setAttribute("aria-pressed", String(other === button));
  if (ui.data) drawFlow();
};
$("motion").onclick = () => { $("motion").textContent = $("flow").classList.toggle("paused") ? "Resume motion" : "Pause motion"; };
$("search").oninput = (event) => { ui.search = event.target.value; if (ui.data) drawList(); };
$("setup-open").onclick = () => $("setup").showModal();
load();
