// ForecastTrail static viewer: loads data/*.json (written by `ft export-json`) and draws the
// subgraphs with Cytoscape.js. No build step; serve this folder (`make viewer`).
"use strict";

const COLORS = {
  Forecast: "#3b6fd8", Driver: "#7a4fc4", Source: "#2c9a6b", Change: "#d8782b",
  Override: "#c43c5c", Planner: "#8c5a2b", Product: "#5b6770",
};

const STYLE = [
  { selector: "node", style: {
      "background-color": (n) => COLORS[n.data("kind")] || "#999",
      label: "data(name)", "font-size": 10, "text-wrap": "wrap", "text-max-width": 140,
      "text-valign": "bottom", "text-margin-y": 4, width: 22, height: 22 } },
  { selector: "node[?simulated]", style: { "border-width": 3, "border-style": "dashed",
      "border-color": "#8a4b00" } },
  { selector: "node[?explained]", style: { width: 30, height: 30, "border-width": 3,
      "border-color": "#111" } },
  { selector: "edge", style: {
      width: 1.5, "line-color": "#aab", "target-arrow-color": "#aab",
      "target-arrow-shape": "triangle", "curve-style": "bezier",
      label: "data(rel)", "font-size": 8, color: "#667", "text-rotation": "autorotate" } },
  { selector: "edge[?other_cycle]", style: { "line-style": "dotted", label: "ADJUSTS (other cycle)" } },
  { selector: "edge[rel = 'REVISES']", style: { width: 3, "line-color": "#3b6fd8",
      "target-arrow-color": "#3b6fd8" } },
  { selector: "edge[rel = 'MOVED']", style: { width: 3, "line-color": "#d8782b",
      "target-arrow-color": "#d8782b",
      label: (e) => `MOVED ×${Number(e.data("ratio")).toFixed(2)}` } },
  { selector: ":selected", style: { "overlay-opacity": 0.15, "overlay-color": "#000" } },
];

const state = { data: {}, view: "path", cy: null };

async function loadJson(name) {
  const res = await fetch(`data/${name}`);
  if (!res.ok) throw new Error(`data/${name}: HTTP ${res.status} (run \`make export-json\`)`);
  return res.json();
}

function esc(value) {
  return String(value).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

function propsTable(obj, skip = []) {
  const rows = Object.entries(obj)
    .filter(([k]) => !skip.includes(k))
    .map(([k, v]) => `<tr><th>${esc(k)}</th><td>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</td></tr>`);
  return `<table>${rows.join("")}</table>`;
}

function draw(elements) {
  if (state.cy) state.cy.destroy();
  state.cy = cytoscape({
    container: document.getElementById("cy"),
    elements,
    style: STYLE,
    layout: { name: "breadthfirst", directed: true, spacingFactor: 1.1, padding: 20 },
  });
  state.cy.on("tap", "node, edge", (evt) => {
    const d = evt.target.data();
    const tag = d.simulated ? ' <span class="tag-sim">SIMULATED</span>' : "";
    document.getElementById("selection").innerHTML =
      `<h3>${esc(d.kind || d.rel)}${tag}</h3>${propsTable(d, ["source", "target"])}`;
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
  return `moved ${target} ×${esc(e.ratio.toFixed(2))}${joint}`;
}

function showPath(sku) {
  const p = state.data.paths.paths.find((x) => x.sku === sku) || state.data.paths.paths[0];
  draw(p.elements);
  const expl = p.explanation.length
    ? `<table><tr><th>driver</th><th>factor</th><th>source</th></tr>${p.explanation
        .map((r) => `<tr><td>${esc(r.driver)}</td><td>${esc(r.factor)}</td><td>${esc(r.source ?? "")}</td></tr>`)
        .join("")}</table>`
    : "<p class=\"hint\">explain/change returned no rows.</p>";
  // ADR-0023: each named change once, its stored counterfactual effect (MOVED), value / value_cf,
  // and the drivers that reach it, marked by whether they read the changed weeks (ADR-0022)
  const evidence = (p.evidence || []).length
    ? `<table><tr><th>logged change</th><th>reached via</th><th>counterfactual effect</th></tr>${p.evidence
        .map((e) => `<tr><td>${esc(e.kind)} (${esc(e.cycle)})${e.simulated ? ' <span class="tag-sim">SIMULATED</span>' : ""}</td>
          <td>${(e.drivers || []).map((d) => `${esc(d.driver)} (${d.reads_changed_weeks == null
            ? "n/a: model change" : d.reads_changed_weeks ? "reads the changed weeks" : "does not read the changed weeks"})`).join(", ")}</td>
          <td>${effectText(e)}</td></tr>`)
        .join("")}</table>`
    : '<p class="hint">explain/change names no logged change.</p>';
  const actual = p.actuals.map((a) => `${esc(a.week)}: ${esc(a.qty)}`).join(", ") || "no sales";
  // Each override is labeled with its own cycle ("override from cycle 2011-W38") and drawn on its
  // own forecast; one from another cycle is never shown as an override of the displayed forecast.
  const ovr = p.overrides.length
    ? `<table><tr><th>override</th><th>planner</th><th>applies to</th><th>FVA (units)</th></tr>${p.overrides
        .map((o) => `<tr><td>${esc(o.label)} <span class="tag-sim">SIMULATED</span></td>
          <td>${esc(o.planner)}</td>
          <td>${o.on_displayed_forecast ? "the displayed forecast" : `forecast of cycle ${esc(o.cycle)} (not the displayed forecast)`}</td>
          <td>${esc(o.fva)}</td></tr>`).join("")}</table>`
    : '<p class="hint">No planner override on this SKU and week.</p>';
  document.getElementById("summary").innerHTML =
    `<h2>${esc(p.sku)} ${esc(p.description)}</h2>
     <p>Target week <b>${esc(p.week)}</b>; change between cycles <b>${esc(p.c1)}</b> and
     <b>${esc(p.c2)}</b> (displayed forecast ${esc(p.forecast)}). Actual: ${actual}.</p>
     <h3>explain/change</h3>${expl}<h3>Logged changes named, with their effect</h3>${evidence}
     <h3>Overrides</h3>${ovr}
     <p class="hint">FVA = |model - actual| - |final - actual|; positive means the override helped.</p>`;
}

function showCold(sku) {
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

function showFva() {
  const rows = state.data.fva.rows;
  const cols = rows.length ? Object.keys(rows[0]) : [];
  const table = document.getElementById("fva");
  table.querySelector("thead").innerHTML = `<tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>`;
  table.querySelector("tbody").innerHTML = rows
    .map((r) => `<tr>${cols.map((c) => `<td>${esc(r[c] ?? "")}</td>`).join("")}</tr>`).join("");
}

function setView(view) {
  state.view = view;
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  const graph = view !== "fva";
  document.getElementById("graph-pane").hidden = !graph;
  document.getElementById("details").hidden = !graph;
  document.getElementById("fva-pane").hidden = graph;
  document.getElementById("sku-picker").hidden = !graph;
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
