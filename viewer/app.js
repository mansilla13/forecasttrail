// ForecastTrail static viewer: loads data/*.json (written by `ft export-json`) and draws the
// subgraphs with Cytoscape.js. No build step; serve this folder (`make viewer`).
"use strict";

const COLORS = {
  Forecast: "#3b6fd8", Driver: "#7a4fc4", Source: "#2c9a6b", Change: "#d8782b",
  Override: "#c43c5c", Planner: "#8c5a2b", Product: "#5b6770",
};
const PATH_COLOR = "#e0681a"; // edges of the explanation path

// Side-panel wording. FVA = |model - actual| - |final - actual| (units, from the JSON), rounded
// to 1 decimal: positive means the override helped, negative that it hurt, 0 that it had no effect.
const FVA_VERDICT = { helped: "override helped", hurt: "override hurt", none: "override had no effect" };
const MINUS = "−";
const PLAIN_DRIVER = { OTHER: "other drivers (combined)" };
// The export's last "Why it changed" row, "remaining stored drivers: lag_52, rolling_12
// (combined)": the stored drivers no other row lists, so the factors multiply to the forecast
// ratio (forecasttrail.explain.remaining_label). Not OTHER, the model's unlisted SHAP residual.
const isRemaining = (driver) => String(driver).startsWith("remaining stored drivers: ");

// One rounding rule for every number on screen, the same as forecasttrail.viewer_shots
// round_half_away (the page check): half away from zero, floor(|x| * 10^d + 0.5) / 10^d.
function roundHalfAway(x, digits) {
  const f = 10 ** digits;
  return Math.sign(x) * Math.floor(Math.abs(x) * f + 0.5) / f;
}
const fmtFixed = (x, digits) => roundHalfAway(Number(x), digits).toFixed(digits);
const fmtRatio = (r) => `×${fmtFixed(r, 2)}`;
const fmtFactor = (f) => (f == null ? "" : fmtRatio(f));
const plainDriver = (name) => PLAIN_DRIVER[name] || name;
const plainWeek = (w) => String(w).replace(/^\d{4}-/, "");

function fmtFva(fva) {
  const v = roundHalfAway(Number(fva), 1);
  const verdict = v > 0 ? FVA_VERDICT.helped : v < 0 ? FVA_VERDICT.hurt : FVA_VERDICT.none;
  const num = v < 0 ? `${MINUS}${fmtFixed(-v, 1)}` : `${v > 0 ? "+" : ""}${fmtFixed(v, 1)}`;
  return `${num} units: ${verdict}`;
}

// "22139:2011-W37:2011-W40" (or "Forecast:22139:...") -> "forecast made in W37 for W40"
function plainForecast(key) {
  const [cycle, target] = String(key).split(":").slice(-2);
  return `forecast made in ${plainWeek(cycle)} for ${plainWeek(target)}`;
}

function nodeLabel(n) {
  if (n.data("kind") === "Driver") return plainDriver(n.data("name"));
  if (n.data("kind") === "Planner") return plainPlanner(n.data("name"), n.data("simulated"));
  return n.data("name");
}

function edgeLabel(e) {
  if (e.data("rel") === "MOVED") return `measured effect ${fmtRatio(e.data("ratio"))}`;
  return e.data("other_cycle") ? "ADJUSTS (other cycle)" : e.data("rel");
}

const STYLE = [
  { selector: "node", style: {
      "background-color": (n) => COLORS[n.data("kind")] || "#999",
      label: nodeLabel, "font-size": 16, "text-wrap": "wrap", "text-max-width": 104,
      "text-valign": "bottom", "text-margin-y": 4, width: 22, height: 22,
      "text-background-color": "#fafbfc", "text-background-opacity": 0.85,
      "text-background-padding": 1 } },
  { selector: "node[?simulated]", style: { "border-width": 3, "border-style": "dashed",
      "border-color": "#8a4b00" } },
  { selector: "node[kind = 'Forecast']", style: { "text-wrap": "none" } },
  // change label above its node: the measured-effect curve leaves the node downwards
  { selector: "node[kind = 'Change']", style: { "text-valign": "top", "text-margin-y": -4 } },
  { selector: "node[?explained]", style: { width: 30, height: 30, "border-width": 3,
      "border-color": "#111" } },
  { selector: "edge", style: {
      width: 1.5, "line-color": "#aab", "target-arrow-color": "#aab",
      "target-arrow-shape": "triangle", "curve-style": "bezier",
      "font-size": 15, color: "#223", "text-rotation": "autorotate",
      "text-background-color": "#fafbfc", "text-background-opacity": 0.9 } },
  { selector: "edge[?other_cycle]", style: { "line-style": "dotted" } },
  { selector: "edge[rel = 'REVISES']", style: { width: 3, "line-color": "#3b6fd8",
      "target-arrow-color": "#3b6fd8" } },
  // the explanation path: thick, coloured, on top; everything else dimmed
  { selector: "edge.path", style: { width: 4, "line-color": PATH_COLOR,
      "target-arrow-color": PATH_COLOR, "z-index": 10 } },
  // the measured effect (MOVED): thin, dashed, always labelled, routed below the lineage path
  { selector: "edge[rel = 'MOVED']", style: { width: 2, "line-style": "dashed",
      "curve-style": "unbundled-bezier", label: edgeLabel, "font-weight": "bold", "font-size": 17,
      color: "#8a3b00", "text-rotation": "none", "text-margin-y": 14, "text-margin-x": -90 } },
  { selector: ".dim", style: { opacity: 0.3 } },
  { selector: ".side", style: { opacity: 0.45 } },
  { selector: "edge.side", style: { "line-style": "dashed" } },
  // edge labels only on hover or selection
  { selector: "edge.hover, edge:selected", style: { label: edgeLabel, opacity: 1, "z-index": 20 } },
  { selector: ":selected", style: { "overlay-opacity": 0.15, "overlay-color": "#000", opacity: 1 } },
];

const state = { data: {}, view: "path", cy: null, showAll: false, path: null };

async function loadJson(name) {
  const res = await fetch(`data/${name}`);
  if (!res.ok) throw new Error(`data/${name}: HTTP ${res.status} (run \`make export-json\`)`);
  return res.json();
}

function esc(value) {
  return String(value).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

// Raw `effect` (Change, MOVED) is a share of the forecast, not a percent change: 0.27 is not +27%.
const EFFECT_DEF = "effect = (value − value without the change) ÷ value";

function rawTable(d) {
  const shown = { ...d };
  if (d.effect != null) shown.effect = `${d.effect} (${EFFECT_DEF})`;
  return propsTable(shown, ["source", "target"]);
}

const pct = (x) => `${x < 0 ? MINUS : "+"}${fmtFixed(Math.abs(Number(x)) * 100, 0)}%`;
// planner id -> readable name: "christmas_booster" -> "Christmas booster (simulated)"
function plainPlanner(id, simulated) {
  const words = String(id).replace(/_/g, " ");
  return `${words.charAt(0).toUpperCase()}${words.slice(1)}${simulated ? " (simulated)" : ""}`;
}
const plainKind = (k) => String(k).replace(/_/g, " ");

// One plain sentence (or two) about the selected element, from its data and the path's JSON;
// numbers are ratios (×1.37), percents or units, never the raw effect share.
function plainSummary(el) {
  const d = el.data();
  const p = state.path;
  const sim = d.simulated ? "simulated " : "";
  if (el.isEdge()) {
    if (d.rel === "MOVED") return `The change moved the ${esc(plainForecast(d.target))} ${fmtRatio(d.ratio)}.`;
    return `${esc(d.rel)} edge from ${esc(el.source().data("name"))} to ${esc(el.target().data("name"))}.`;
  }
  switch (d.kind) {
    case "Change": {
      const ev = (p?.evidence || []).find((e) => `Change:${e.change}` === d.id) || {};
      const cycle = plainWeek(ev.effect_cycle ?? d.cycle);
      const what = `${sim}${plainKind(d.change_kind)}${d.magnitude != null ? `, ${pct(d.magnitude)}` : ""}`;
      const effect = d.ratio == null ? `Effect: none measurable on the ${esc(cycle)} forecast`
        : `Effect: ${fmtRatio(d.ratio)} on the ${esc(cycle)} forecast`;
      return `${effect} (${esc(what)}).<br>${esc(d.description ?? "")}`;
    }
    case "Forecast":
      return `${esc(plainForecast(d.id))}: ${esc(fmtFixed(d.value, 1))} units, nominal 80% ` +
        `prediction interval ${esc(fmtFixed(d.p10, 1))}–${esc(fmtFixed(d.p90, 1))}` +
        `${d.explained ? "; one of the two compared forecasts" : ""}.`;
    case "Driver": {
      const row = (p?.explanation || []).find((r) => `Driver:${r.driver}` === d.id);
      const from = el.outgoers("edge[rel = 'COMPUTED_FROM']").targets().map((n) => n.data("name"));
      return `Model input ${esc(plainDriver(d.name))}` +
        (row ? `, factor ${esc(fmtFactor(row.factor))} in this change` : "") +
        (from.length ? `; computed from ${esc(from.join(", "))}` : "") + ".";
    }
    case "Override":
      return `A ${sim}planner override of ${pct(d.delta_pct)} on the ${esc(plainForecast(d.forecast))}` +
        `${d.on_displayed_forecast ? "" : " (not the displayed forecast)"}. FVA ${esc(fmtFva(d.fva))}.` +
        `<br>${esc(d.reason ?? "")}`;
    case "Planner":
      return `${esc(plainPlanner(d.name, d.simulated))}: ${esc(String(d.persona ?? "").replace(/^simulated: /, ""))}.`;
    case "Source":
      return `Data source ${esc(d.name)}.`;
    case "Product":
      return `Product ${esc(d.name)}.`;
    default:
      return esc(d.name ?? d.kind ?? "");
  }
}

function propsTable(obj, skip = []) {
  const rows = Object.entries(obj)
    .filter(([k]) => !skip.includes(k))
    .map(([k, v]) => `<tr><th>${esc(k)}</th><td>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</td></tr>`);
  return `<table>${rows.join("")}</table>`;
}

// The explanation subgraph of a path, from the JSON only (no guessing):
// - keep: the compared forecasts (explained: true), the explanation's drivers and their
//   COMPUTED_FROM sources, the Change nodes and their IN_SOURCE sources, and each override with
//   its planner and the forecast it ADJUSTS;
// - path: Change -IN_SOURCE-> Source <-COMPUTED_FROM- Driver (explanation rows naming a change)
//   <-DRIVEN_BY- compared forecast, the MOVED edge and the REVISES edge between the compared pair;
// - side: the overrides' branch (override, planner, adjusted forecast unless it is compared).
function explainSubgraph(p) {
  const nodes = p.elements.nodes.map((n) => n.data);
  const edges = p.elements.edges.map((e) => e.data);
  const ids = new Set(nodes.map((n) => n.id));
  const compared = new Set(nodes.filter((n) => n.kind === "Forecast" && n.explained).map((n) => n.id));
  const drivers = new Set(p.explanation.map((r) => `Driver:${r.driver}`).filter((id) => ids.has(id)));
  const changed = new Set(p.explanation.filter((r) => r.changes.length).map((r) => `Driver:${r.driver}`));
  const changes = new Set(nodes.filter((n) => n.kind === "Change").map((n) => n.id));
  const side = new Set();
  edges.filter((e) => e.rel === "ADJUSTS").forEach((e) => { side.add(e.source); side.add(e.target); });
  edges.filter((e) => e.rel === "MADE" && side.has(e.target)).forEach((e) => side.add(e.source));
  compared.forEach((id) => side.delete(id));
  const pathSources = new Set(edges.filter((e) => e.rel === "IN_SOURCE" && changes.has(e.source)).map((e) => e.target));
  const sources = new Set([...pathSources,
    ...edges.filter((e) => e.rel === "COMPUTED_FROM" && drivers.has(e.source)).map((e) => e.target)]);
  const keep = new Set([...compared, ...drivers, ...sources, ...changes, ...side]);
  const onPath = (e) =>
    (e.rel === "IN_SOURCE" && changes.has(e.source)) || (e.rel === "MOVED" && changes.has(e.source)) ||
    (e.rel === "COMPUTED_FROM" && changed.has(e.source) && pathSources.has(e.target)) ||
    (e.rel === "DRIVEN_BY" && compared.has(e.source) && changed.has(e.target)) ||
    (e.rel === "REVISES" && compared.has(e.source) && compared.has(e.target));
  const path = new Set([...changes, ...compared]);
  edges.filter(onPath).forEach((e) => { path.add(e.id); path.add(e.source); path.add(e.target); });
  const keepEdge = (e) => keep.has(e.source) && keep.has(e.target) &&
    (e.rel !== "DRIVEN_BY" || compared.has(e.source));
  return { keep, path, side, keepEdge };
}

// Elements of the path view: the explanation subgraph (or everything with showAll), each tagged
// path / side / dim for the styles above.
function pathElements(p, showAll) {
  const sub = explainSubgraph(p);
  const cls = (id) => (sub.path.has(id) ? "path" : sub.side.has(id) ? "side" : "dim");
  const nodes = p.elements.nodes.filter((n) => showAll || sub.keep.has(n.data.id));
  const edges = p.elements.edges.filter((e) => showAll || sub.keepEdge(e.data));
  return {
    nodes: nodes.map((n) => ({ ...n, classes: cls(n.data.id) })),
    edges: edges.map((e) => ({ ...e, classes: cls(e.data.id) })),
  };
}

const LABEL_GAP = 8; // model px between two node label boxes after spreading
const COLUMN = { Change: 0, Planner: 1, Source: 1, Driver: 2, Override: 2, Forecast: 3, Product: 4 };
const COLUMN_GAP = 160; // model px between layer columns
const ROUTE_GAP = 40; // model px between the lowest node box and the measured-effect curve
const MAX_STRETCH = 3; // at most this vertical stretch to fill the pane
const RANK = { path: 0, dim: 1, side: 2 }; // order inside a column: path on top, side branch last

const box = (n) => n.boundingBox({ includeLabels: true });
const move = (n, dx, dy) => n.position({ x: n.position("x") + dx, y: n.position("y") + dy });

// Push the nodes of one group apart along `axis` until their node + label boxes clear, then
// centre the group on `centre` (default: where it was). Overlap-free by construction.
function spread(group, axis, centre) {
  const [lo, hi] = axis === "x" ? ["x1", "x2"] : ["y1", "y2"];
  const shift = (ns, d) => ns.forEach((n) => move(n, axis === "x" ? d : 0, axis === "x" ? 0 : d));
  group.sort((a, b) => a.position(axis) - b.position(axis));
  const mid = () => (box(group[0])[lo] + box(group[group.length - 1])[hi]) / 2;
  const before = centre ?? mid();
  for (let i = 1; i < group.length; i++) {
    const d = box(group[i - 1])[hi] + LABEL_GAP - box(group[i])[lo];
    if (d > 0) shift(group.slice(i), d);
  }
  shift(group, before - mid());
}

function groupBy(nodes, key) {
  const groups = new Map();
  nodes.forEach((n) => {
    const k = key(n);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(n);
  });
  return groups;
}

// Path view: layered left to right, Change -> Source -> Driver -> Forecast (preset positions),
// each column stacked without label overlap and centred on the same line.
function layoutLayers(cy) {
  const byColumn = groupBy(cy.nodes().toArray(), (n) => COLUMN[n.data("kind")] ?? 4);
  for (const [col, ns] of byColumn) {
    ns.sort((a, b) => RANK[a.classes()[0]] - RANK[b.classes()[0]] ||
      String(a.data("name")).localeCompare(String(b.data("name"))));
    ns.forEach((n, i) => n.position({ x: col * COLUMN_GAP, y: i }));
    spread(ns, "y", 0);
  }
  fillPane(cy);
  routeMoved(cy);
}

// Stretch the columns vertically (labels keep their size) until the graph's aspect matches the
// pane's, so the fitted graph fills the pane height instead of leaving a blank band.
function fillPane(cy) {
  const bb = cy.nodes().boundingBox({ includeLabels: true });
  const want = bb.w * (cy.height() - 40) / Math.max(cy.width() - 40, 1) - 2 * ROUTE_GAP;
  if (!(bb.h > 0) || bb.h >= want) return;
  const k = Math.min(want / bb.h, MAX_STRETCH);
  const mid = (bb.y1 + bb.y2) / 2;
  cy.nodes().forEach((n) => n.position({ x: n.position("x"), y: mid + (n.position("y") - mid) * k }));
}

// The MOVED edge runs from the change (first column) straight across the lineage path; route it
// around everything instead: down under the change, along ROUTE_GAP below the lowest node + label
// box, up just right of the target's own column (left of any later column, e.g. Product in the
// full view) and into the target from the right. Control points
// are absolute positions converted to cytoscape's (weight, distance) along source -> target.
function routeMoved(cy) {
  const bottom = Math.max(...cy.nodes().map((n) => box(n).y2)) + ROUTE_GAP;
  cy.edges("[rel = 'MOVED']").forEach((e) => {
    // cytoscape measures weights along the straight line between the two node borders
    const sc = e.source().position();
    const tc = e.target().position();
    const l = Math.hypot(tc.x - sc.x, tc.y - sc.y) || 1;
    const u = { x: (tc.x - sc.x) / l, y: (tc.y - sc.y) / l };
    const rs = e.source().outerWidth() / 2;
    const rt = e.target().outerWidth() / 2;
    const s = { x: sc.x + u.x * rs, y: sc.y + u.y * rs };
    const t = { x: tc.x - u.x * rt, y: tc.y - u.y * rt };
    const column = cy.nodes().filter((n) => Math.abs(n.position("x") - tc.x) < 1).map(box);
    const right = Math.max(...column.map((b) => b.x2)) + ROUTE_GAP / 2;
    const dx = t.x - s.x;
    const dy = t.y - s.y;
    const len2 = dx * dx + dy * dy || 1;
    // right-hand corners doubled: square turns, so the curve climbs straight up the gutter and
    // runs level into the target instead of cutting across the labels stacked under it
    const pts = [{ x: sc.x, y: bottom }, { x: right, y: bottom }, { x: right, y: bottom },
      { x: right, y: tc.y }, { x: right, y: tc.y }];
    e.style({
      "control-point-weights": pts.map((p) => ((p.x - s.x) * dx + (p.y - s.y) * dy) / len2),
      // distance along cytoscape's normal (-dy, dx) / len
      "control-point-distances": pts.map((p) => ((p.x - s.x) * -dy + (p.y - s.y) * dx) / Math.sqrt(len2)),
    });
  });
}

// Other views (breadthfirst): spaces nodes by node size, not label size, so wrapped labels of one
// rank collide. Spread each rank sideways, then push lower ranks below the ones above.
function spreadRanks(cy) {
  const ranks = groupBy(cy.nodes().toArray(), (n) => Math.round(n.position("y")));
  const ys = [...ranks.keys()].sort((a, b) => a - b);
  ys.forEach((y) => spread(ranks.get(y), "x"));
  for (let i = 1; i < ys.length; i++) {
    const above = Math.max(...ys.slice(0, i).flatMap((y) => ranks.get(y).map((n) => box(n).y2)));
    const dy = above + LABEL_GAP - Math.min(...ranks.get(ys[i]).map((n) => box(n).y1));
    if (dy > 0) ys.slice(i).forEach((y) => ranks.get(y).forEach((n) => move(n, 0, dy)));
  }
}

function draw(elements, layered = false) {
  if (state.cy) state.cy.destroy();
  state.cy = cytoscape({
    container: document.getElementById("cy"),
    elements,
    style: STYLE,
    layout: layered ? { name: "preset" }
      : { name: "breadthfirst", directed: true, spacingFactor: 1.1, padding: 20 },
  });
  (layered ? layoutLayers : spreadRanks)(state.cy);
  state.cy.fit(undefined, 20);
  // top-align what fillPane could not stretch (e.g. the cold-start view)
  state.cy.panBy({ x: 0, y: 20 - state.cy.elements().renderedBoundingBox().y1 });
  state.cy.on("mouseover", "edge", (evt) => evt.target.addClass("hover"));
  state.cy.on("mouseout", "edge", (evt) => evt.target.removeClass("hover"));
  state.cy.on("tap", "node, edge", (evt) => {
    const d = evt.target.data();
    const tag = d.simulated ? ' <span class="tag-sim">SIMULATED</span>' : "";
    document.getElementById("selection").innerHTML =
      `<h3>${esc(d.kind || d.rel)}${tag}</h3><p class="plain">${plainSummary(evt.target)}</p>
       <details class="raw"><summary>Raw fields</summary>${rawTable(d)}</details>`;
  });
  const kinds = [...new Set(elements.nodes.map((n) => n.data.kind))].sort();
  document.getElementById("legend").innerHTML = kinds
    .map((k) => `<span><i style="background:${COLORS[k] || "#999"}"></i>${esc(k)}</span>`)
    .join("") + '<span>dashed border = SIMULATED</span>';
}

// ADR-0023: the effect is on the forecast of the cycle where the change entered (effect_cycle);
// "this forecast" only when that is the displayed forecast's cycle.
function effectText(e) {
  const target = e.on_displayed_forecast
    ? "this forecast" : `the ${esc(e.effect_cycle)} forecast (where the change entered)`;
  if (e.ratio == null) return `no measurable effect on ${target}`;
  const joint = e.joint_with ? `, together with ${esc(e.joint_with)} other change(s) booked in that cycle` : "";
  return `moved ${target} ${esc(fmtRatio(e.ratio))}${joint}`;
}

// "Why it changed" rows: largest |log factor| first (×0.5 and ×2 weigh the same); base_value,
// the model's starting point rather than a driver, then the remaining stored drivers row, last.
function byImpact(rows) {
  const impact = (f) => (Number.isFinite(f) && f > 0 ? Math.abs(Math.log(f)) : 0);
  const key = (r) => (isRemaining(r.driver) ? -2 : r.driver === "base_value" ? -1 : impact(Number(r.factor)));
  return [...rows].sort((a, b) => key(b) - key(a));
}

// "Reached via" mark, true statements only: reads_changed_weeks from the export (ADR-0022).
const READS = { yes: "✓ reads changed weeks", no: "✗ doesn't", na: "n/a: model change" };
const READS_TITLE = { yes: "reads the changed weeks", no: "does not read the changed weeks", na: "model change" };

function readsMark(flag) {
  const k = flag == null ? "na" : flag ? "yes" : "no";
  return `<span class="reads" title="${READS_TITLE[k]}">${READS[k]}</span>`;
}

function showPath(sku) {
  const p = state.data.paths.paths.find((x) => x.sku === sku) || state.data.paths.paths[0];
  state.path = p;
  draw(pathElements(p, state.showAll), true);
  const expl = p.explanation.length
    ? `<table><tr><th>driver</th><th>factor</th><th>source</th></tr>${byImpact(p.explanation)
        .map((r) => `<tr><td>${esc(plainDriver(r.driver))}</td><td>${esc(fmtFactor(r.factor))}</td><td>${esc(r.source ?? "")}</td></tr>`)
        .join("")}</table>`
    : "<p class=\"hint\">explain/change returned no rows.</p>";
  // ADR-0023: each named change once, its stored counterfactual effect (MOVED), value / value_cf,
  // and the drivers that reach it, marked by whether they read the changed weeks (ADR-0022)
  const evidence = (p.evidence || []).length
    ? `<table><tr><th>logged change</th><th>counterfactual effect</th></tr>${p.evidence
        .map((e) => `<tr class="chg"><td>${esc(plainKind(e.kind))} (${esc(plainWeek(e.cycle))})${e.simulated ? ' <span class="tag-sim">SIMULATED</span>' : ""}</td>
          <td>${effectText(e)}</td></tr>
          <tr><td colspan="2"><span class="hint">reached via</span>${(e.drivers || []).map((d) => `<div class="via">${esc(plainDriver(d.driver))} ${esc(fmtFactor(d.factor))} ${readsMark(d.reads_changed_weeks)}</div>`).join("")}</td></tr>`)
        .join("")}</table>`
    : '<p class="hint">explain/change names no logged change.</p>';
  const actual = p.actuals.map((a) => `${esc(a.week)}: ${esc(a.qty)}`).join(", ") || "no sales";
  // Each override is labeled with its own cycle ("override from cycle 2011-W38") and drawn on its
  // own forecast; one from another cycle is never shown as an override of the displayed forecast.
  const ovr = p.overrides.length
    ? `<table><tr><th>override</th><th>planner</th><th>applies to</th></tr>${p.overrides
        .map((o) => `<tr class="ovr"><td>${esc(o.label)} <span class="tag-sim">SIMULATED</span></td>
          <td>${esc(plainPlanner(o.planner, o.simulated))}</td>
          <td>${o.on_displayed_forecast ? "the displayed forecast" : `${esc(plainWeek(o.cycle))} forecast (other cycle)`}</td></tr>
          <tr><td colspan="3" class="fva">FVA ${esc(fmtFva(o.fva))}</td></tr>`).join("")}</table>`
    : '<p class="hint">No planner override on this SKU and week.</p>';
  document.getElementById("summary").innerHTML =
    `<h2>${esc(p.sku)} ${esc(p.description)}</h2>
     <p>Target week <b>${esc(p.week)}</b>; change between cycles <b>${esc(p.c1)}</b> and
     <b>${esc(p.c2)}</b> (shown: ${esc(plainForecast(p.forecast))}). Actual: ${actual}.</p>
     <h3>Why it changed</h3>${expl}<h3>Logged changes named, with their effect</h3>${evidence}
     <h3>Overrides</h3>${ovr}
     <p class="hint">FVA = |model - actual| - |final - actual|; positive means the override helped.</p>`;
}

function showCold(sku) {
  state.path = null;
  const ex = state.data.cold.examples.find((x) => x.sku === sku) || state.data.cold.examples[0];
  draw(ex.elements);
  const actual = Object.fromEntries(ex.actuals.map((a) => [a.week, a.qty]));
  const rows = ex.curve.map((c) =>
    `<tr><td>${esc(c.horizon)}</td><td>${esc(c.target_week)}</td><td>${esc(c.value)}</td>
     <td>${esc(c.p10)}–${esc(c.p90)}</td><td>${esc(actual[c.target_week] ?? 0)}</td></tr>`).join("");
  document.getElementById("summary").innerHTML =
    `<h2>${esc(ex.sku)} ${esc(ex.description)}</h2><p>Launch week <b>${esc(ex.launch_week)}</b>
     (first sale ${esc(ex.first_sale)}). Forecast from BASED_ON analogs.</p>
     <table><tr><th>wk</th><th>week</th><th>forecast</th><th title="Nominal 80% prediction interval for actual sales (not a confidence interval)">nominal 80% prediction interval (p10–p90)</th><th>actual</th></tr>${rows}</table>`;
}

// FVA tab: explicit columns (text left, numbers right); MAE 1 decimal, FVA and its CI 2.
const fmtSigned = (x, digits) => {
  const v = roundHalfAway(Number(x), digits);
  return v < 0 ? `${MINUS}${fmtFixed(-v, digits)}` : fmtFixed(v, digits);
};
const FVA_COLUMNS = [
  { head: "Planner", num: false, cell: (r) => `${r.planner}${r.simulated ? " (simulated)" : ""}` },
  { head: "Reason", num: false, cell: (r) => r.reason },
  { head: "n", num: true, cell: (r) => String(r.n) },
  { head: "Error without override (MAE)", num: true, cell: (r) => fmtFixed(r.mae_model, 1) },
  { head: "Error with override (MAE)", num: true, cell: (r) => fmtFixed(r.mae_final, 1) },
  { head: "FVA [95% CI]", num: true,
    cell: (r) => `${fmtSigned(r.fva, 2)} [${fmtSigned(r.fva_lo, 2)}, ${fmtSigned(r.fva_hi, 2)}]` },
  { head: "Verdict", num: false, cell: (r) => r.verdict },
];

function showFva() {
  const rows = state.data.fva.rows;
  const cls = (c) => (c.num ? "num" : "text");
  const table = document.getElementById("fva");
  table.querySelector("thead").innerHTML =
    `<tr>${FVA_COLUMNS.map((c) => `<th class="${cls(c)}">${esc(c.head)}</th>`).join("")}</tr>`;
  table.querySelector("tbody").innerHTML = rows
    .map((r) => `<tr>${FVA_COLUMNS.map((c) => `<td class="${cls(c)}">${esc(c.cell(r) ?? "")}</td>`).join("")}</tr>`)
    .join("");
}

function setView(view) {
  state.view = view;
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  const graph = view !== "fva";
  document.getElementById("graph-pane").hidden = !graph;
  document.getElementById("details").hidden = !graph;
  document.getElementById("fva-pane").hidden = graph;
  document.getElementById("sku-picker").hidden = !graph;
  document.getElementById("show-all-picker").hidden = view !== "path";
  const select = document.getElementById("sku");
  const items = view === "cold" ? state.data.cold.examples : state.data.paths.paths;
  select.innerHTML = items.map((x) => `<option value="${esc(x.sku)}">${esc(x.sku)} ${esc(x.description)}</option>`).join("");
  document.getElementById("selection").innerHTML = '<p class="hint">Click a node or edge for its properties.</p>';
  if (view === "path" && state.data.paths.default_sku) select.value = state.data.paths.default_sku;
  if (view === "path") showPath(select.value);
  else if (view === "cold") showCold(select.value);
  else showFva();
}

async function main() {
  try {
    const [paths, fva, cold] = await Promise.all(
      ["paths.json", "fva.json", "cold_start.json"].map(loadJson));
    state.data = { paths, fva, cold };
    document.getElementById("simulated-note").textContent = paths.simulated_note;
    document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
    document.getElementById("show-all").addEventListener("change", (e) => {
      state.showAll = e.target.checked;
      showPath(document.getElementById("sku").value);
    });
    document.getElementById("sku").addEventListener("change", (e) =>
      (state.view === "cold" ? showCold : showPath)(e.target.value));
    setView("path");
  } catch (err) {
    const el = document.getElementById("error");
    el.hidden = false;
    el.textContent = String(err);
  }
}

main();
