# ForecastTrail + Analog — Design & Build Plan

> **As built.** This document is the design as planned. In the final code, LightGBM is used directly (no `mlforecast`), SHAP values come from LightGBM's built-in TreeSHAP (`pred_contrib=True`, no `shap` library), and the dataset is downloaded with the standard library (no `ucimlrepo`).

Dec 3, 2026 · @Jorge

## Summary

We build one entry: **ForecastTrail**, a planning graph where every forecast explains itself. Each number traces back to its drivers, data sources, planner overrides and analog products, and new products get a forecast from a hybrid vector + graph analog search.

- **User:** demand planners and planning managers at retailers and wholesalers. They spend each cycle explaining why numbers moved, and they forecast new products with almost no history.
- **Questions it answers:** "Why did this forecast change since last week?", "Which overrides actually helped?", "What will this new product sell in its first 8 weeks, and based on which products?"
- **Data:** Online Retail II (UCI, CC BY 4.0): real transactions from a UK gift-ware wholesaler, Dec 2009 to Dec 2011, with product descriptions and anonymized customers.
- **Scope:** one submission (the rules allow one entry per person). The Beer Game and SupplyGraph benchmark are out of scope; SupplyGraph can stay as an optional, uncommitted benchmark.
- **Deadline:** Fri 11 Dec, 6 PM PST = Sat 12 Dec, 03:00 Madrid. Target submission: Thu 10 Dec.
- **What a judge experiences:** `git clone` → `make demo` → in under 5 minutes they see an explained forecast change, an FVA table and a cold-start forecast, with no API key and no LLM (the demo calls the planner tools directly; owner decision 2026-12-07). The committed `stores/forecasttrail.rl` can be opened directly or in the browser viewer.

**Build split:** this doc is the design. Implementation is done in Claude Code, one work package at a time (see the plan section); each package has acceptance criteria Claude Code can test against.

## Architecture

Five Python components write to and read from one Relate graph; the graph is the only shared state.

```mermaid
flowchart LR
  subgraph Inputs
    A1["Online Retail II<br/>UCI xlsx, CC BY 4.0"] --> A2["Ingest<br/>weekly parquet"]
    A3["Seeded simulator<br/>changes, personas"]
  end
  subgraph Writers
    B1["Base graph builder<br/>products, embeddings"]
    B2["Cycle runner<br/>LightGBM + SHAP"]
    B3["Analog module<br/>cold-start curves"]
    B4["Override agent<br/>second writer"]
  end
  S[("Relate store<br/>stores/planning/<br/>directory + WAL<br/>served over Bolt + MCP")]
  subgraph Readers
    D1["Planner agent<br/>Cypher tools"]
    D2["MCP clients<br/>Claude Desktop / Code"]
    D3["forecasttrail.rl<br/>committed to git"]
    D4["Browser viewer<br/>WASM or JSON"]
  end
  A2 --> B1
  A2 --> B2
  A3 --> B2
  A3 --> B4
  B1 --> S
  B2 --> S
  B3 --> S
  B4 -- Bolt --> S
  S --> D1
  S --> D2
  S -- clone --> D3
  D3 --> D4
```

One Relate store is the only shared state: writers on the left, readers on the right. The override agent is the second writer and reaches the store through `relate serve` over Bolt.

1. **Ingest** — reads the UCI xlsx, cleans it and writes `data/processed/*.parquet` (weekly sales, prices, customer–product purchases).
2. **Base graph builder** — loads products, themes, customers, weeks and sales into the store; computes description embeddings and creates the vector index.
3. **Cycle runner** — for each weekly planning cycle: computes graph features in Cypher, trains LightGBM on data as known at that date, forecasts 1–4 weeks ahead, computes SHAP, applies the injected changes and writes forecasts, drivers and revisions to the graph.
4. **Analog module** — for each new product: hybrid vector + graph search for analogs, builds the cold-start curve and writes it as a forecast linked to its analogs.
5. **Planner agent** — an LLM agent whose tools are Cypher queries (explain a change, FVA, analogs). A second "override agent" writes planner overrides into the same graph while the cycle runner works.

**How Relate runs in each mode**

| Mode | Where | Why |
| --- | --- | --- |
| Directory (`stores/planning/`) | Build, cycles, live demo | Write-ahead log, crash-safe, can be followed live (`--read-only=live`) and served |
| `relate serve` (Bolt + MCP) on the directory | Concurrent-writer demo, Claude Desktop/Code access | A store allows one writer process; the server lets two agents write in transactions |
| Single file (`stores/forecasttrail.rl`) | Committed to git | One portable file judges inspect or open in the browser viewer |
| In memory | Unit tests only | Fast, disposable |

The README's "Mode" answer: *directory while working, single file as the shipped artifact, served when several agents share it.*

## Graph schema

The schema has three layers in one graph: the **business layer** (products, customers, sales), the **forecast layer** (cycles, forecasts, drivers, revisions) and the **cause layer** (sources, changes, overrides, analogs). Explanations are paths that cross the layers.

**Nodes**

| Label | Key | Main properties | Est. count |
| --- | --- | --- | --- |
| `Product` | `sku` | `description`, `price_band` (1–5, from `launch_price`; display only, not used in ranking or filters), `launch_price` (qty-weighted median unit price over the first 2 selling weeks, known at launch), `first_sale` (date), `curve_complete` (date = `first_sale` + 8 weeks; analog eligibility), `is_launch` (bool), `desc_emb` (VECTOR 384, FLOAT32) | \~3,500 |
| `Theme` | `name` | e.g. CHRISTMAS, HEART, BAG, CANDLE, VINTAGE (curated keyword list, \~40) | \~40 |
| `Customer` | `id` | `country` (anonymized numeric IDs from the source; working store only, not in the committed `.rl`, ADR-0019) | \~5,000 |
| `Week` | `iso` (`2011-W30`) | `start` (date) | \~105 |
| `Cycle` | `id` (`2011-W30`) | `as_of` (date), `model_version`, `base_value` (SHAP base, log scale) | 12 |
| `Forecast` | `id` (`sku:cycle:target_week`, colon-separated) | `sku`, `cycle`, `target_week`, `horizon` (1–4 for statistical forecasts; weeks since launch, 1–8, for cold-start), `kind` (`statistical` \| `cold_start`), `value` (units, not log scale), `p10`, `p90` (nominal 80% prediction interval for actual sales). Cold-start: `cycle` = the launch week's ISO id. SHAP on `DRIVEN_BY` stays on the log scale; the SHAP base value is on `Cycle` | \~15k |
| `Driver` | `name` | `lag_1`, `rolling_4`, `price`, `week_of_year`, `theme_momentum`, … plus `OTHER`; `read_anchor` (`origin` \| `target`), `read_from`, `read_to` (inclusive week offsets of the input weeks the driver reads; absent for drivers that read no week a Change can alter, ADR-0022) | \~20 |
| `Source` | `name` | `sales_history`, `price_list`, `product_graph`, `calendar`, `model` | 5 |
| `Change` | `id` | `kind` (`data_revision`\|`price_change`\|`model_bump`), `cycle`, `description`, `injected` (bool) | \~60 |
| `Override` | `id` | `delta_pct`, `reason`, `cycle` | \~150 |
| `Planner` | `name` | `persona` (synthetic) | 3 |

**Relationships**

| Pattern | Properties | Meaning |
| --- | --- | --- |
| `(Product)-[:HAS_THEME]->(Theme)` | — | Description keywords |
| `(Customer)-[:BOUGHT]->(Product)` | `first_week`, `qty`, `n_orders` | Aggregated purchases (not per invoice); `qty`, `n_orders` working store only (ADR-0019) |
| `(Product)-[:SOLD]->(Week)` | `qty`, `revenue`, `price` | Actuals, the ground truth for errors and FVA; `revenue`, `price` working store only (ADR-0019) |
| `(Forecast)-[:FOR]->(Product)`, `-[:IN_CYCLE]->(Cycle)`, `-[:TARGETS]->(Week)` | — | Forecast identity. `IN_CYCLE` only for `kind:'statistical'` (exactly one); cold-start forecasts have none, their identity is `FOR` + `TARGETS` + `BASED_ON` (4 Dec, pending owner confirmation) |
| `(Forecast)-[:REVISES]->(Forecast)` | `delta` | Same SKU and target week, previous cycle |
| `(Forecast)-[:DRIVEN_BY]->(Driver)` | `shap`, `feature_value`, `rank` | Top 5 SHAP contributions + `OTHER` residual |
| `(Driver)-[:COMPUTED_FROM]->(Source)` | — | Static lineage of each feature |
| `(Change)-[:IN_SOURCE]->(Source)`, `-[:AFFECTS]->(Product)` | — | What changed, where, for whom |
| `(Change)-[:ALTERS]->(Week)` | `delta` | The input weeks the change altered (diff of the feature input matrices with and without it; units for qty, currency for price). Explanation-time only, never read by features (ADR-0022) |
| `(Change)-[:MOVED]->(Forecast)` | `effect` | The change's counterfactual effect on a forecast of its booking cycle, `(value - value_cf) / value` as in E3a (ADR-0020); written only where nonzero. Explanation-time only, never read by features (ADR-0023) |
| `(Planner)-[:MADE]->(Override)-[:ADJUSTS]->(Forecast)` | — | Manual adjustments |
| `(Forecast {kind:'cold_start'})-[:BASED_ON]->(Product)` | `weight`, `method`, `rank` | A launch forecast and its analogs |

**Constraints and indexes:** unique `Product.sku`, `Forecast.id`, `Cycle.id`, `Week.iso`; vector index `product_desc` on `Product.desc_emb` (384 dims, cosine, filterable on `first_sale`, `launch_price`, `curve_complete`); range indexes on `Forecast.sku`, `Forecast.cycle`, `Product.first_sale`.

**Size budget:** \~25k non-sale nodes; relationships dominated by `SOLD` (\~3,500 products × their active weeks, up to \~200k) and `BOUGHT` (customer–product pairs, possibly 300k+). Measure both on day 1. The committed `.rl` must stay under 50 MB (GitHub's hard limit is 100 MB per file). If it doesn't fit, keep `BOUGHT` only for launch products and their candidate analogs, and `SOLD` only for in-scope products.

## Key Cypher queries

Five queries carry the product; each ships as `queries/*.cypher` with a golden expected output that CI checks against the committed store. The `SEARCH` and quantified-path syntax below was confirmed on Relate 1.5.0; the rest is a sketch to verify with `EXPLAIN`.

**1. Explain a change (ForecastTrail).** Compare the SHAP contributions of the same forecast in two cycles, then follow the biggest-moving driver to its data source and to the changes logged there.

```cypher
MATCH (f2:Forecast {sku:$sku, target_week:$week, cycle:$c2})-[:REVISES]->+(f1:Forecast {cycle:$c1})
MATCH (f2)-[d2:DRIVEN_BY]->(drv:Driver)
OPTIONAL MATCH (f1)-[d1:DRIVEN_BY]->(drv)
WITH f1, f2, drv, d2.shap - coalesce(d1.shap, 0.0) AS delta
ORDER BY abs(delta) DESC LIMIT 3
OPTIONAL MATCH (drv)-[:COMPUTED_FROM]->(src:Source)<-[:IN_SOURCE]-(ch:Change)-[:AFFECTS]->(:Product {sku:$sku})
  WHERE ch.cycle > $c1 AND ch.cycle <= $c2
OPTIONAL MATCH (pl:Planner)-[:MADE]->(o:Override)-[:ADJUSTS]->(f2)
RETURN drv.name AS driver, exp(delta) AS factor, src.name AS source,
       collect(DISTINCT ch.description) AS changes, collect(DISTINCT pl.name + ': ' + o.reason) AS overrides
```

Because each forecast stores its top 5 drivers plus an `OTHER` residual, the deltas add up exactly to the change in the forecast (on the log scale; `exp(delta)` turns each into a multiplicative factor, e.g. ×0.82).

**2. Forecast value added (FVA) by planner and reason.**

```cypher
MATCH (pl:Planner)-[:MADE]->(o:Override)-[:ADJUSTS]->(f:Forecast)-[:FOR]->(p:Product)-[s:SOLD]->(w:Week)
WHERE w.iso = f.target_week
WITH pl.name AS planner, o.reason AS reason,
     abs(f.value - s.qty) AS err_model, abs(f.value * (1 + o.delta_pct) - s.qty) AS err_final
RETURN planner, reason, count(*) AS n, avg(err_model) AS mae_model, avg(err_final) AS mae_final,
       avg(err_model) - avg(err_final) AS fva
ORDER BY fva
```

**3. Analog search, day 0 (hybrid vector + graph).** Vector search over descriptions, restricted to products whose whole 8-week curve was known at launch, then re-ranked by shared themes and log launch-price distance (ADR-0005).

```cypher
MATCH (n:Product {sku:$new})
MATCH (p:Product)
SEARCH p IN (VECTOR INDEX product_desc FOR n.desc_emb WHERE p.curve_complete <= $launch LIMIT 50) SCORE AS sim
OPTIONAL MATCH (p)-[:HAS_THEME]->(t:Theme)<-[:HAS_THEME]-(n)
WITH p, n, sim, count(t) AS shared_themes
RETURN p.sku, sim, shared_themes,
       sim + $w_theme * shared_themes - $w_price * abs(log(p.launch_price / n.launch_price)) AS score
ORDER BY score DESC LIMIT $k
```

The vector filter only accepts equality or range predicates (confirmed), so "whole curve known at launch" is a range on `curve_complete` (= `first_sale` + 8 weeks, declared in the index `WITH [p.first_sale, p.launch_price, p.curve_complete]`), which also excludes the new product itself. Price similarity is `|log(launch price ratio)|`, a continuous distance with no band-edge effects; `price_band` is display-only and is not used in ranking or filters (ADR-0005).

**4. Analog search, week 1 (customer graph).** *Explored option, not a demo feature (owner decision 2026-12-07): in E4 the tuned customer-overlap weight `mix` is 0, so early-customer overlap added nothing once the week-1 level is rescaled (ADR-0005, "What the day-0 gain comes from").* After the first week, products bought by the same early customers are the strongest analogs. Week 1 is the ISO week of the new product's first sale; only its buyers in that week count (amended 2026-12-05: the original `first_week <= $launch_week_plus_1` read week-2 buyers, which are inside the scored weeks 2–8). Leakage rules L-a and L-b apply on the analog side; ranking uses a customer cosine so one-customer analogs don't rank at 1.0 (ADR-0010).

```cypher
MATCH (n:Product {sku: $new})<-[b:BOUGHT]-(c:Customer)
WHERE b.first_week = $launch_week
WITH n, collect(c) AS early
WITH n, early, size(early) AS n_early
UNWIND early AS c
MATCH (c)-[b2:BOUGHT]->(p:Product)
WHERE b2.first_week < $launch_week AND p.curve_complete <= $launch AND p <> n
WITH p, n_early, count(DISTINCT c) AS shared_customers
MATCH (p)<-[b3:BOUGHT]-(:Customer)
WHERE b3.first_week < $launch_week
WITH p, n_early, shared_customers, count(b3) AS p_customers
RETURN p.sku AS sku, p.description AS description, shared_customers, p_customers,
       toFloat(shared_customers) / p_customers AS overlap,
       toFloat(shared_customers) / sqrt(toFloat(p_customers) * n_early) AS cosine
ORDER BY cosine DESC, sku
LIMIT $k
```

**5. Graph feature for the model (`theme_momentum`).** Recent sales of sibling products sharing a theme, computed in Cypher and exported with `execute_arrow()` into the training frame. This is how the graph feeds the model, not only explains it.

```cypher
MATCH (p:Product)-[:HAS_THEME]->(:Theme)<-[:HAS_THEME]-(q:Product)-[s:SOLD]->(w:Week)
WHERE w.start >= $from AND w.start < $as_of AND q <> p
RETURN p.sku AS sku, sum(s.qty) / 4.0 AS theme_momentum
```

## Data

One real dataset carries both modules; only the planning events (data revisions, price changes, overrides) are synthetic, so we can measure whether explanations are right.

**Source:** [Online Retail II, UCI ML Repository](https://archive.ics.uci.edu/dataset/502/online+retail+ii) — 1,067,371 transaction lines from a UK online gift-ware retailer, 01/12/2009 to 09/12/2011; many customers are wholesalers. License CC BY 4.0, so cleaned derivatives can be committed with attribution. Download with `ucimlrepo` (`fetch_ucirepo(id=502)`) or the xlsx (43.5 MB); pin its SHA-256 in `data/README.md`.

**Cleaning rules** (each a tested function in `ingest/clean.py`)

1. Drop cancellations: `Invoice` starting with `C`.
2. Keep only real products: `StockCode` matching `^\d{5}[A-Z]*$` (drops POST, DOT, M, BANK CHARGES, AMAZONFEE, ADJUST, TEST…).
3. Drop rows with `Quantity <= 0` or `Price <= 0`.
4. One description per SKU: the most frequent, upper-cased and trimmed.
5. Rows with no `Customer ID` count toward sales but not toward the customer graph.
6. Aggregate to ISO weeks (Monday start); weekly price = quantity-weighted median unit price, forward-filled in weeks without sales.
7. Drop exact duplicate rows (all source columns equal; 34,335 double-recorded lines). Runs first, on the raw rows. See ADR-0004.

**Scopes**

| Scope | Rule | Used by |
| --- | --- | --- |
| Forecast set | Top 300 SKUs by revenue with ≥ 80 weeks of sales history, both counted only on weeks before the first planning cycle (2011-W30, Mon 2011-07-25) to avoid selection leakage | ForecastTrail cycles |
| Launch set | First sale ≥ 16 weeks after data start (avoids treating old products as new) and ≥ 8 weeks of data after launch | Analog backtest |
| Validation launches | First sale Apr–Dec 2010 | Tuning analog weights |
| Test launches | First sale Jan–Sep 2011 | Reported results |
| Planning cycles | 12 weekly cycles, 2011-W30 to 2011-W41 (the run-up to Christmas) | ForecastTrail |

**Injected changes (ground truth for explanations).** A seeded generator (`sim/inject.py`, seed in config) writes `data/ground_truth/changes.csv`, one row per change: cycle, SKU, kind, magnitude, expected driver.

| Kind | What it does | Expected top driver | Per cycle |
| --- | --- | --- | --- |
| `data_revision` | Late-booked wholesale order: +30–60% on the last 1–3 weeks of history | `lag_1` / `rolling_4` | 2 SKUs |
| `price_change` | List price −15% or +10% from this cycle on | `price` | 2 SKUs |
| `model_bump` | New hyperparameters or feature set in one cycle (all SKUs) | `OTHER` / many small moves | 1 cycle in 12 |
| Organic | No injection: just one more week of real data | none — the agent must not invent a cause | all other SKUs |

**Synthetic planners (for FVA).** Four personas with known behavior (amended 2026-12-05, owner): one adds +20% to Christmas-themed lines (hurts accuracy); one corrects SKUs with a recent stockout-like drop (designed to help, but measured to hurt on this data, reported honestly in ADR-0011); one makes random ±10% tweaks (neutral); and an "informed planner" with simulated private information that overrides only SKU-weeks where actual sales exceeded the forecast by a configured margin, moving the forecast part of the way toward the actual with seeded noise (positive FVA by construction). All are clearly labeled as simulated in the graph (`Planner.persona`), the CSVs and the README; the informed planner is labeled "simulated, informed by future outcomes; positive FVA by construction". Personas draw from one seeded stream in a fixed order and new personas are appended last, so existing overrides never change. Overrides never enter model training or features (tested); FVA counts a missing SOLD row for the target week as 0 units.

**Licenses to state in `data/LICENSE` and the README:** Online Retail II CC BY 4.0 (Chen, D., 2019, UCI, with the DOI shown on the UCI page); embedding model license (see Tooling); all synthetic data MIT with the code.

## Modeling and evaluation

Every claim in the README is backed by one of four experiments, each with a baseline and a confidence interval; this is what turns the demo into evidence.

**Forecast model (ForecastTrail)**

- One global LightGBM model over all 300 SKUs via `mlforecast`, retrained each cycle on data *as known at that cycle* (injected revisions included). Weekly target, horizons 1–4 (direct strategy: one model per horizon, or horizon as a feature — pick one on day 2 and record it).
- Objective `tweedie` (non-negative, intermittent demand). Features: lags 1, 2, 4, 52; rolling means 4 and 12; week of year; Christmas-season flag; weekly price; SKU age; `theme_momentum` from the graph.
- p10/p90: a nominal 80% prediction interval for actual sales (not a confidence interval), from two extra quantile models or conformal residuals (decided: split conformal, ADR-0007).
- SHAP with `TreeExplainer` on the raw (log) scale. Store the top 5 by absolute value + `OTHER` = sum of the rest, so contributions add up exactly. Store the base value on the `Cycle` node.

**Experiments**

| # | Question | Method | Baselines | Metric | Reported as |
| --- | --- | --- | --- | --- | --- |
| E1 | Is the model sound? | Rolling-origin backtest over the 12 cycles | Seasonal naive, ETS / Croston (`statsforecast`) | WAPE, MASE, bias per horizon | Table |
| E2 | Does the graph improve the forecast? | Ablation: with vs without `theme_momentum` | Same model without it | ΔWAPE with block-bootstrap 95% CI | One number + CI |
| E3 | Are explanations right? | For each injected change, is it the top-1 / top-3 cause? For organic changes, does the explainer stay silent? | (a) Cypher-only explainer, (b) LLM + graph tools (local model, only if time allows after the must-haves), (c) dropped (owner 2026-12-07) | Top-1, top-3 accuracy; false-attribution rate | Table, (a) runs with no key |
| E4 | Do analogs beat simpler cold-start methods? | Pseudo-launch backtest on test launches, first 8 weeks | Theme-average curve; vector-only kNN | WAPE on weekly curve, error on 8-week total, bootstrap CI over launches | Table: day-0 vs week-1 |
| — | Do overrides help? | FVA per planner and reason | Model forecast without override | ΔMAE | Table (simulated personas, known by design) |

**Analog forecast construction (E4)**

1. Normalize each analog's first 8 weeks into a shape (share of the 8-week total) and a level (8-week total).
2. Day 0: shape and level = similarity-weighted means over the top-k analogs (k tuned on validation launches, start with 10).
3. Week 1: same shape; rescale the level so the curve matches the observed week-1 sales.
4. Tune the weights (`w_theme`, `w_price`, the vector/customer mix) on 2010 launches only; report on 2011 launches only. No tuning on the test set.

**Statistical care**

- Bootstrap over SKUs/launches (resample units, not weeks) for CIs; with \~12 cycles, report the CI, not just a point estimate.
- If E3b runs, the local model answers each case once at temperature 0, on a fixed sample of ≤ 100 cases; prompts and outputs are stored in `runs/`.
- Leakage checks as unit tests: no feature uses data after `as_of`; analog candidates all have `first_sale` before the launch date.

## Agent design

The agent is thin on purpose: the reasoning lives in the graph queries, and the LLM chooses which query to run and writes the planner-facing answer. That keeps answers checkable and lets E3 compare the agent with a no-LLM Cypher explainer.

**Planner agent tools** (typed Python functions, each wrapping one query file; read-only)

| Tool | Arguments | Returns |
| --- | --- | --- |
| `list_scope` | optional page offsets | Valid inputs: forecast SKUs with descriptions, cycles, horizons, launch products (validation/test), planners (simulated); paged, flags truncation |
| `list_cycles` | — | Cycle ids, dates, model versions |
| `forecast_history` | `sku`, `target_week` | The `REVISES` chain: one row per cycle that forecast the week (`made_in_cycle`, `horizon_weeks`, value, p10/p90 = nominal 80% prediction interval) under `for_target_week`, plus a one-line `meaning` |
| `explain_change` | `sku`, `target_week`, `cycle_from`, `cycle_to`, `version` (`v1` default, `v2` week-level lineage, ADR-0022) | `drivers`: top drivers with factors, sources, overrides; `changes`: each logged change once, grouped by change (presentation only, the explainer's selection is unchanged), with `effect_ratio` first (= value ÷ value without the change; ×1.37 means the forecast is 37.1% higher than without the change), `vs_without_change` (that ratio as text, e.g. "+37.1% vs. without the change"), `description`, `effect_cycle`, `joint_with` and `reached_via` (the drivers that name it: `driver`, `factor`, `reads_changed_weeks` = the change ALTERS a week inside the driver's ADR-0022 read window for the later forecast (`explain/change_alters` + `explain/driver_reads`, `DriverReads.contains`; the week test of v2 without its `explain.lineage_epsilon` materiality floor); false for drivers with no read window; null for `base_value`, a model change has no weeks; drivers that read the changed weeks are listed first, each group by \|log factor\|). The stored `MOVED.effect` ((value − value_cf) ÷ value) is not returned by the tool: 0.27 would read as +27% while it is ×1.37 (owner rule). Output names the cycles `from_cycle` / `to_cycle` and the week `for_target_week`, plus a one-line `meaning` that describes this grouping. `make demo`, `ft explain` and the viewer's evidence table show the same grouping |
| `fva_report` | `group_by` (`planner`\|`reason`) | FVA table |
| `find_analogs` | `sku` or free-text `description`, `mode` (`day0`\|`week1`) | Ranked analogs with similarity, shared themes or customers |
| `cold_start_forecast` | `sku` | 8-week curve + the analogs and weights behind it |
| `run_cypher` | `query` | Escape hatch: read-only, 100-row cap, 5 s statement timeout |

**Override agent** (the second writer): reads the latest cycle, applies its persona's rule and calls one write tool, `record_override(sku, target_week, delta_pct, reason, planner)`, inside a transaction. It applies to the current forecast of a week after the latest cycle (`target_week > max(Cycle.id)`), so an old cycle's forecast cannot be edited in hindsight (ADR-0013 amendment). Out-of-scope inputs to any tool return a message naming the valid scope and pointing to `list_scope`, never an empty result. The same tools are `ft` CLI commands (`ft scope`, `ft history`, `ft explain`, `ft fva`, `ft analogs`, `ft cold-start`, `ft cypher`).

**Concurrent writers (covers "transactions let multiple agents share a graph").** A store allows only one writer process (spike: the second `connect()` fails with *storage locked*). So the demo runs `relate serve --database stores/planning --bolt 7687 --mcp 7475`, and both the cycle runner and the override agent connect through the official `neo4j` Python driver over Bolt. Writes run in explicit transactions; on an error with `retryable = true`, retry with jittered exponential backoff (attempts, backoff and a total-wait cap in `settings.toml`, default 10 attempts; the 4 Dec spike showed that 3 attempts drop transactions under contention), and report the number of retried conflicts. A test checks the invariants after both finish: every override has exactly one `ADJUSTS` edge, no duplicate `Forecast.id`, every statistical forecast has exactly one `IN_CYCLE` (cold-start forecasts have none). A third terminal follows the store with `--read-only=live` to show the graph growing.

**MCP.** Two servers, both documented in the README with a Claude Desktop / Claude Code config snippet: `relate serve --mcp` (Relate's built-in schema and query tools) and `forecasttrail-mcp` (a small FastMCP server exposing the planner tools above, including `list_scope`; run as `uv run forecasttrail-mcp`; works with any MCP client; snippets in `docs/mcp/`). The domain server is what a planner would actually use; the raw one shows Relate's native agent support.

**LLM provider and keys (rules §4).**

Owner decision 2026-12-07: the project uses no paid API key.
- Primary AI-agent path: the `forecasttrail-mcp` server with Claude Code as the MCP client (`claude mcp add forecasttrail -- uv run forecasttrail-mcp`), plus a Claude Desktop config snippet in the README. The demo video uses Claude Code.
- Planner agent (PydanticAI): default provider is an OpenAI-compatible local endpoint (Ollama at `http://localhost:11434/v1`), model `qwen3:8b` with `qwen3.5:latest` as the documented fallback, thinking disabled for agent calls (and `<think>` blocks stripped); base URL and model live in `config/settings.toml`; `make agent-smoke` (not in `make check`) checks the endpoint and that the model returns a tool call. Anthropic and OpenAI are optional providers for judges who have keys: they choose the provider and enter their key in `.env` (template in the committed `.env.example`); no keys in the repo.
- `make demo` needs no key and no LLM: it runs the Cypher-only explainer, FVA and the cold-start forecast through the planner tools and prints the answers. There are no recorded agent sessions. Tests use a stubbed model; nothing in `make check` needs a model or the network.
- If you already work in LangGraph, it is a fine substitute: the tool layer is plain functions, so the framework choice doesn't touch the graph code.

**Thread affinity.** Relate connections only work on the thread that opened them. The MCP server and the agent each own one connection on one worker thread; no connection pool.

## Tooling and repo layout

Python 3.12 with `uv`, every dependency pinned in `uv.lock`; Relate pinned to the version the spikes ran on.

**Stack**

| Need | Tool | Note |
| --- | --- | --- |
| Graph store | `relate-db[arrow,pandas]==1.5.0` + Relate CLI (same release) | CLI is not in the pip package: install from relatedb.ai or GitHub releases; needed for `serve` and `clone` |
| Bolt client | `neo4j` (official driver) | For the two-writer demo through `relate serve` |
| Data | `pandas`, `pyarrow`, `openpyxl`, `ucimlrepo` | Parquet for processed data |
| Forecasting | `mlforecast`, `lightgbm`, `statsforecast` | Baselines from `statsforecast` |
| Explanations | `shap` | `TreeExplainer` |
| Embeddings | `fastembed` with `BAAI/bge-small-en-v1.5` (384-d) | ONNX, no PyTorch (\~10× smaller install); check the model license (MIT at last check) and record it |
| Agent | `pydantic-ai`, `anthropic` | Provider-agnostic |
| MCP | `mcp` (FastMCP) | Domain tool server |
| CLI | `typer`, `rich` | `ft build`, `ft explain`, `ft analogs` |
| Quality | `ruff`, `pyright`, `pytest`, `hypothesis`, `pre-commit` | CI runs all of them |
| Viewer | `@relate/relate-wasm` + Cytoscape.js | Static page on GitHub Pages; fallback = JSON export + Cytoscape |

**Repo layout**

```text
forecasttrail/
├── README.md                 # exact hackathon template first, then details
├── Makefile
├── pyproject.toml / uv.lock
├── .env.example
├── config/settings.toml      # seeds, scopes, cycles, model params
├── data/
│   ├── README.md, LICENSE    # source, SHA-256, CC BY 4.0 attribution
│   ├── raw/                  # git-ignored
│   ├── processed/            # committed parquet (small)
│   └── ground_truth/         # injected changes, personas
├── stores/
│   ├── forecasttrail.rl      # committed single-file store
│   └── planning/             # git-ignored working directory store
├── queries/                  # *.cypher + golden/*.json expected outputs
├── src/forecasttrail/
│   ├── graph/                # connection, schema DDL, writers, exporter
│   ├── ingest/               # download, clean, aggregate
│   ├── forecast/             # features, cycles, shap
│   ├── sim/                  # injected changes, planner personas
│   ├── analog/               # embeddings, search, curves
│   ├── agent/                # tools, planner agent, override agent, MCP server
│   ├── mcp_server.py
│   └── cli.py
├── eval/                     # E1–E4 scripts, results/*.csv, report.md
├── runs/                     # optional E3b prompts/outputs (local model)
├── viewer/                   # static WASM viewer
├── docs/adr/                 # one file per decision
└── tests/
```

**Makefile targets**

| Target | Does | Needs key? |
| --- | --- | --- |
| `make setup` | `uv sync`, installs pre-commit, checks the Relate CLI is on PATH | No |
| `make demo` | Opens the committed `.rl`, runs the explain / FVA / cold-start tools and prints the answers (no LLM) | No |
| `make data` | Downloads and cleans the dataset (skipped if processed files exist) | No |
| `make build` | Base graph + 12 cycles + analogs into `stores/planning/` | No |
| `make export` | `relate clone` directory → `stores/forecasttrail.rl` (Python exporter as fallback) | No |
| `make eval` | E1, E2, E4 and the Cypher-only part of E3; writes `eval/report.md` | No |
| `make eval-llm` | E3b with the local model (optional, if time allows) | Local model (Ollama), no key |
| `make agent` | Interactive planner agent | Local model (Ollama) by default; optional key for Anthropic/OpenAI |
| `make agent-smoke` | Checks the local endpoint is reachable and the model returns a tool call (not in `make check`) | Local model (Ollama), no key |
| `make serve` / `make writers` | `relate serve`; then cycle runner + override writer concurrently | No (the override writer is the simulated persona, labelled simulated) |
| `make viewer` | Serves `viewer/` locally | No |
| `make check` | ruff, pyright, pytest, golden Cypher tests | No |

**CI (GitHub Actions):** `make check` on every push, against the committed `.rl` and a tiny fixture store built in memory. A badge in the README shows the golden queries pass.

## Trade-offs and decisions

Each row becomes a short ADR in `docs/adr/` (context, options, decision, consequences); judges read the first three most closely.

| # | Decision | Options considered | Choice | Why | Cost we accept |
| --- | --- | --- | --- | --- | --- |
| 1 | Storage mode | In memory; directory; single file | Directory while working, `.rl` committed, `serve` for shared writes | Directory gives WAL, live follow and serving; the file is the portable artifact judges inspect | An export step; two copies to keep in sync |
| 2 | One graph for all cycles vs one file per cycle | Per-cycle `.rl`; one graph | One graph, cycles as `Cycle` nodes | "What changed between cycles" is one `MATCH` across `REVISES`; per-cycle files would need joins in Python | No physical isolation between cycles (an optional per-cycle `.rl` snapshot can still be exported) |
| 3 | How much SHAP to store | All \~20 features; top-k; top-k + residual | Top 5 + `OTHER` | 4× fewer edges and still exactly additive, so deltas reconcile | Small drivers merge into `OTHER` |
| 4 | Explanation scale | Units; log scale | Log scale, shown as × factors | Tweedie SHAP is additive on the log scale; factors are what planners understand ("price change: ×0.85") | Factors don't add up in units; the README explains it once |
| 5 | Feature values | `FeatureValue` nodes; properties on `DRIVEN_BY` | Edge properties | Nodes would add \~300×4×12×20 ≈ 290k nodes for little gain | Can't attach other facts to a single feature value |
| 6 | Dataset | M5; SupplyGraph; Online Retail II | Online Retail II | CC BY 4.0, real text descriptions (for analogs), real customers (for the graph) | Gift-ware, noisy and intermittent; no promotions |
| 7 | Ground truth for explanations | Real changes only; injected changes | Injected, seeded, logged | Without known causes, "explanations are correct" can't be measured | Must be labeled synthetic; risk of looking staged — keep organic changes in the evaluation |
| 8 | Customer purchases | Per invoice line; aggregated per customer–product | Aggregated `BOUGHT` | \~10× fewer edges; analog queries only need who bought what and when first | No basket-level analysis |
| 9 | Embeddings | API model; local model | Local `fastembed` (bge-small) | Runs offline with no key; embeddings are precomputed in the store | Lower quality than a large API model |
| 10 | Concurrent writes | One process with interleaved transactions; `relate serve` + Bolt | `relate serve` + Bolt | Real multi-agent writes, the feature the judges list | Depends on the CLI; fallback is the single-process version, stated honestly |
| 11 | Agent framework | PydanticAI; LangGraph; raw SDK | PydanticAI | Typed tools, provider switch for judges' own keys | Swap to LangGraph if you prefer; tools are framework-free |
| 12 | Viewer | WASM loading the `.rl`; JSON export + Cytoscape | Try WASM first, JSON fallback | WASM is a listed Relate feature and needs no install | WASM durable storage is OPFS in a worker; loading a committed file needs a day-1 spike |

## Spike findings and open risks

The core features the design depends on already work on Relate 1.5.0 (`pip install relate-db`, tested 3 Dec); the open risks are all CLI and browser pieces.

**Confirmed working**

| Feature | Syntax that worked |
| --- | --- |
| Directory store, single-file store | `relate.connect("./dir")`, `relate.connect("./x.rl")` |
| Vector values | `vector($list, 384, FLOAT32)` (no Python constructor) |
| Vector index | `CREATE VECTOR INDEX name IF NOT EXISTS FOR (p:Product) ON (p.emb) OPTIONS {indexConfig: {\`vector.dimensions\`: 384, \`vector.similarity\_function\`: 'cosine'}}\` |
| Top-k search | `MATCH (p:Product) SEARCH p IN (VECTOR INDEX name FOR <vector> LIMIT k) SCORE AS s` — the query vector can be another node's property |
| Similarity function | `vector.similarity.cosine(a.emb, b.emb)` |
| Quantified paths | `-[:R]->{1,3}`, `-[:R]->+`, `((x)-[r:R]->(y)){2,3}`, `reduce()` over `nodes(p)` |
| Arrow | `relate.Database(path).execute_arrow(q)` → IPC bytes → `pyarrow` |
| Agent-ready errors | Exceptions carry `kind`, `gql_status`, `retryable` |

**Constraints found**

- A vector `SEARCH` filter takes only equality or range predicates joined by `AND` (`<>` is refused).
- One writer per store: a second `connect()` to the same directory fails with `storage locked`. Readers can use `read_only=True`.
- Connections are thread-affine: use each only on the thread that opened it.
- `serve`, `clone` and live follow are CLI features, not in the Python package.

**Update 3 Dec (WP0 scaffold, tests in `tests/test_relate_capabilities.py`):**

- Date-range filters in vector search **work**, but only on properties declared in the index: `CREATE VECTOR INDEX product_desc ... ON (p.desc_emb) WITH [p.first_sale, p.price_band] OPTIONS {...}` (superseded 4 Dec by `WITH [p.first_sale, p.launch_price, p.curve_complete]`, ADR-0005). Without `WITH [...]` Relate raises `WrongPropertyForVectorSearchFilter`. The "date range inside SEARCH" risk below is resolved.
- Uniqueness constraints, composite range indexes (`ON (f.sku, f.cycle)`) and the single-writer lock behave as expected.
- `all` is a reserved word and can't be a variable name; the week-1 analog query now uses `buyer`.

**Open risks — check on day 1, in this order**

| Risk | Check | Fallback | Result |
| --- | --- | --- | --- |
| CLI install on your machine | `relate --version`, `relate serve` on a test dir | Single-process writers; Python exporter instead of `clone` | **Done 4 Dec:** Relate v1.5.0 on PATH; `serve` runs (Bolt + MCP, basic auth) |
| Two Bolt writers through `relate serve` | Two scripts writing 1,000 transactions each; invariants hold | Interleaved transactions in one process | **Pass 4 Dec:** no lost or duplicate commits; conflicts are retryable `Transaction.Outdated`; with a shared hot node, 3 retries dropped 26/2,000, 10 jittered retries dropped 0 |
| Date range inside a `SEARCH` filter | `WHERE p.first_sale < date($d)` | Store `first_sale` as an integer week index | **Resolved 3 Dec:** works when the property is declared in the index `WITH [...]` (see update above) |
| WASM opening a committed `.rl` from a URL | Minimal page with `@relate/relate-wasm` | Export JSON subgraph + Cytoscape | open |
| Store size | Build the full graph, check the `.rl` size | Trim `BOUGHT`/`SOLD` scopes (schema section) | open |
| Explain query speed | `PROFILE` the explain query on the full graph | Add range indexes; precompute `REVISES` deltas | open |
| Relate changes during judging (rules §3: experimental product) | Pin versions; CI runs against the pinned version | Note the exact version in the README | open |

## Build plan and Claude Code work packages

Ten work packages over seven days, must-haves done by Tue 8 Dec, so Wed–Thu go to evidence, docs and the video; give Claude Code one package per session, with this doc as context.

**Work packages**

| WP | Day | Scope | Done when (acceptance criteria) |
| --- | --- | --- | --- |
| WP0 | Thu 3 | Repo skeleton, `uv`, ruff/pyright/pytest, Makefile stubs, CI; install Relate CLI; run the day-1 risk checks | `make check` green in CI; risk table updated with results |
| WP1 | Fri 4 | Ingest: download, clean, weekly aggregation, scopes | Cleaning rules each have a unit test; processed parquet committed; row counts logged in `data/README.md` |
| WP2 | Fri 4 | Base graph: schema DDL, products, themes, customers, weeks, `SOLD`, `BOUGHT`; embeddings + vector index | Store builds from scratch in < 10 min; node/rel counts match the parquet; `SEARCH` returns sensible analogs for 5 hand-picked SKUs |
| WP3 | Sat 5 | Cycle runner: features (incl. `theme_momentum` via Cypher), LightGBM, quantiles, SHAP top-5 + `OTHER`, `REVISES` | 12 cycles written; for every forecast, base + Σ SHAP equals the prediction within 1e-6 (test); leakage test passes |
| WP4 | Sat 5 | Injection + personas: `changes.csv`, `Change`/`Source` nodes, overrides | Every injected change is in the graph and in `changes.csv`; seeded rerun gives identical output |
| WP5 | Sun 6 | Queries 1, 2, 5 as `.cypher` files + golden outputs; Cypher-only explainer; E1, E2, E3(a) | Golden tests in CI; `eval/report.md` has E1, E2, E3(a) with CIs |
| WP6 | Mon 7 | Analog: queries 3–4, curve construction, cold-start `Forecast` + `BASED_ON`, E4 | E4 table for day 0 and week 1 vs both baselines; tuning used 2010 launches only (test) |
| WP7 | Tue 8 | Agent: tools, PydanticAI planner (local model default), no-LLM `make demo`, `forecasttrail-mcp`, override agent, `relate serve` two-writer run | `make demo` works with no key; two-writer invariant test passes; MCP config snippet tested in Claude Desktop or Claude Code |
| WP8 | Wed 9 | Viewer, `make export` to `.rl`, E3(b,c) LLM runs | Viewer opens the committed store (or JSON fallback); E3 table complete |
| WP9 | Wed 9 – Thu 10 | README (template first), ADRs, schema diagram, Devpost text, video, fresh-clone test | A fresh clone on a clean machine reaches `make demo` output in < 10 min following only the README |

**Must-have vs stretch.** Must-have: WP0–WP7 and the README. Stretch, dropped in this order if late: E3(c) log baseline, WASM viewer (keep JSON fallback), quantile models (keep point forecasts), the live-follow terminal in the video.

**Project conventions for Claude Code sessions**

- Project purpose in three lines, and a link to this design doc.
- Commands: `make setup`, `make check`, `make build`, `make demo`.
- Conventions: typed functions, no notebook-only logic, one Cypher query per `.cypher` file with parameters (never string-formatted Cypher), every new query gets a golden test.
- Relate rules: one writer per store; connection per thread; vector filter predicates are equality/range only; build vectors with `vector($list, 384, FLOAT32)`.
- Never commit `data/raw/`, `.env` or `stores/planning/`; always commit `stores/forecasttrail.rl` after `make export`.
- Definition of done for any task: tests added, `make check` green, README or ADR updated if behavior changed.

**Per-session prompt pattern for Claude Code:** "Implement WP\<n> from the design doc. Stop when the acceptance criteria pass, show me the test output, and list anything you had to decide that the doc didn't cover."

## Submission checklist

Every item below maps to a rule or a scoring criterion; tick them off on Thu 10 Dec before submitting.

**Required by the rules**

- [ ] Public GitHub repo, tagged `relate` and `relate-neo4j-hackathon`, public until 17 Dec (§3)
- [ ] MIT license for code; `data/LICENSE` with CC BY 4.0 attribution (§3, §8)
- [ ] Project started after 11 Nov; any reused code disclosed (§3)
- [ ] README answers "how are you using Relate, and why" in the exact template: one-line pitch, use case, mode + why, what the graph models, setup and run, where the data lives (overview page)
- [ ] Persistent store committed: `stores/forecasttrail.rl` (overview page)
- [ ] Setup instructions name the LLM provider and model, and where the judge enters their key; `.env.example`, no real keys (§4)
- [ ] Statement of Relate capabilities, third-party tools and AI tools used, including how Claude Code was used to build it (§3, §4)
- [ ] Demo video ≤ 2 minutes, own work, no unlicensed music, viewable without login; shows the key-dependent agent features working (§4)
- [ ] Relate logo unmodified, used only to name the product; no implied endorsement (§8)
- [ ] Submitted on Devpost before Fri 11 Dec 6 PM PST (Sat 03:00 Madrid) (§1)

**Scoring — where each point comes from**

| Criterion (points) | What earns it here | Evidence a judge sees |
| --- | --- | --- |
| Relate and connected context (30) | Explanations are multi-hop paths across layers; graph feature improves the model; hybrid vector + graph analogs; directory, file, serve, MCP, Arrow, WASM each have a job | Query files, E2 and E4 results, mode table in README, `make demo` |
| Functionality (25) | Explain, FVA, cold start and two-writer run all work end to end on real data | `make demo` output, video, CI badge |
| Usefulness (20) | A named user (demand planner) with three daily questions, answered with measured accuracy | README use case, E3 and E4 tables |
| Documentation (15) | Template README, `make demo` with no key, ADRs, schema diagram, fresh-clone tested | README, `docs/adr/` |
| Creativity (10) | Forecast provenance as a graph, a forecast that explains itself, rarely demoed | Pitch line, video opening |

**Video outline (2:00)**

1. 0:00–0:15 — The problem: a planner sees a forecast jump 40% and can't say why.
2. 0:15–0:50 — Ask the agent; it returns drivers, the data revision behind it and an override; show the path in the viewer.
3. 0:50–1:15 — FVA table: which planner's overrides helped.
4. 1:15–1:40 — New product: analogs found by description, then by first-week customers; the curve vs actuals.
5. 1:40–2:00 — Two agents writing at once through `relate serve`; then `git clone && make demo`.
