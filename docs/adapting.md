# Adapting ForecastTrail to your data

ForecastTrail ships with Online Retail II (UCI, CC BY 4.0), a set of **simulated** changes and
**simulated** planner overrides, a LightGBM model and a PydanticAI/MCP agent layer. This page
explains how to replace each of these. Each section names the files, settings and ADRs that
define the contract. Paths are relative to the repo root.

The pipeline is `ft data` (ingest, writes parquet), then `ft build` (steps `base`, `cycles`,
`simulation`, `analogs`, registered in `src/forecasttrail/steps.py`), then `ft eval`. Everything
after ingest reads only the canonical tables below, `config/settings.toml` and
`config/themes.toml`. The known exceptions are listed under "Known coupling" at the end.

## 1. A new dataset

### The adapter contract

`ft data` (`src/forecasttrail/ingest/pipeline.py`, `run_ingest`) must leave these files in
`paths.processed_dir` (`data/processed/`). `outputs_exist` checks for all six files; the build
steps read the first five.

| File | Read by |
|---|---|
| `weekly_sales.parquet` | base (Week, SOLD), cycles, simulation, writers, backtest (`forecast.cycles.split_weekly`) |
| `products.parquet` | base (Product, HAS_THEME, embeddings) |
| `customer_product.parquet` | base (Customer, BOUGHT; week-1 analogs) |
| `forecast_set.parquet` | cycles, simulation, writers, backtest (only `sku` is read) |
| `launch_set.parquet` | base (`Product.is_launch`), analogs, E4 (`analog.method.read_launches`) |
| `provenance.json` | `ft data` / `data/README.md` only (free-form record) |

Types are pandas dtypes as `ingest/clean.py` and `ingest/scopes.py` write them. Dates are
naive `datetime64[ns]`. A week is identified by its Monday (`week_start`) and by its
zero-padded ISO id (`week_iso`, `"2011-W05"`). `settings.data.week_anchor` must anchor on
Monday (`clean.week_start` raises otherwise).

**weekly_sales**: one row per (sku, week). Key: (`sku`, `week_start`), unique.

| Column | dtype | Meaning |
|---|---|---|
| `sku` | string | product key |
| `week_iso` | string | ISO week id of `week_start` |
| `week_start` | datetime64 | Monday of the week |
| `qty` | int64 | units sold (>= 0) |
| `revenue` | float64 | sum of qty x price, in the dataset's currency (any currency) |
| `price` | float64 | qty-weighted median unit price of the week, forward-filled |

Missing weeks: each SKU has a dense grid from its **first selling week** to the **last week of
the whole dataset**. Weeks without sales have `qty = 0`, `revenue = 0.0` and the last known
`price` (forward fill). There are no rows before a SKU's first sale, so `price` is never null.
The features treat weeks before the first sale as unknown (`forecast/features.py`,
`input_matrices`). Only rows with `qty > 0` become `SOLD` edges (`graph/build.sold_rows`). An
absent `SOLD` edge therefore means zero sales.

**products**: one row per SKU. Key: `sku`, unique.

| Column | dtype | Meaning |
|---|---|---|
| `sku` | string | product key |
| `description` | string | one text per SKU (upper-cased in the reference adapter); used for themes and embeddings |
| `price_band` | int64 | 1..`data.price_bands`, quantile band of `launch_price` |
| `first_sale` | datetime64 | first sale date (normalized to midnight) |
| `launch_price` | float64 | qty-weighted median price over the first `data.price_band_weeks` selling weeks (leakage rule L-c) |
| `curve_complete` | datetime64 | `first_sale` + `analog.curve_weeks` weeks (L-b) |
| `is_launch` | bool | `sku` is in `launch_set` |

**customer_product**: one row per (customer, sku) with at least one sale. Key:
(`customer_id`, `sku`), unique. Rows without a customer are left out (they still count in
`weekly_sales`).

| Column | dtype | Meaning |
|---|---|---|
| `customer_id` | string | customer key |
| `country` | string | the customer's most frequent country (dropped from the exported store) |
| `sku` | string | product key |
| `first_week` | string | ISO week id of the customer's first purchase of the SKU (week-1 analogs, L-a) |
| `qty` | int64 | total units |
| `n_orders` | int64 | distinct orders |

The table is optional in spirit. Without customers, write it with zero rows of these dtypes:
the week-1 analog mode then finds no customer-graph candidates.

**forecast_set**: the SKUs that get statistical forecasts. Key: `sku`. Columns: `sku`
(string), `revenue` (float64), `weeks_with_sales` (int64), `rank` (int64). Selection (reference
rule): top `scope.forecast_top_n` SKUs by revenue among those with >= `scope.forecast_min_weeks`
selling weeks, counting only weeks before `cycles.first`.

**launch_set**: products launched inside the data window, with their split. Key: `sku`.
Columns: `sku` (string), `first_sale` (datetime64), `launch_week` (datetime64, Monday),
`weeks_after_start`, `weeks_after_launch` (int64), `split` (string: `"validation"`, `"test"` or
`"none"`, `ingest/scopes.py` constants). The analog step tunes on `validation` only and writes
cold-start forecasts for `analog.graph_split`.

### Writing the adapter

The dataset-specific code is `ingest/raw.py` (download, SHA-256, xlsx reader) and the first
half of `ingest/clean.py`: `RAW_COLUMNS` maps the source headers, and cleaning rules 1-5 and 7
encode Online Retail II conventions (cancellations start with "C", the SKU regex, the
customer id format). Replace these to fit your source. Reuse the pure aggregations
`weekly_sales`, `customer_product`, `products`, `forecast_set`, `launch_set` and
`mark_launches`: they take the standardized columns `invoice, sku, description, qty,
invoice_date, price, customer_id, country` (`clean.CLEAN_COLUMNS`). Then keep
`pipeline.build_tables` / `run_ingest` as they are. A source that is already weekly can write
the five tables directly, as long as it keeps the dense-grid and forward-fill rules above.

### Settings to change (`config/settings.toml`)

- `[data]`: `raw_file`, `download_url`, `raw_sha256`, `uci_id` (reference adapter only),
  `stockcode_pattern`, `price_bands`, `price_band_weeks`, `attribution` (dataset credit shown
  in the viewer).
- `[scope]`: the forecast set size and the launch validation/test windows (dates).
- `[cycles]`: `first` (ISO week) and `count`. Each cycle's targets (cycle week + 1..4) need
  actuals for evaluation, so they must lie inside the data (see "Known coupling").
- `[model]`: `lags` (keep `season_length` only if you have more than a year of history),
  `christmas_weeks` (the peak-season ISO weeks; `forecast.features.elevated_season` derives them
  from pre-cycle data, ADR-0008), `quantiles`, `conformal_weeks`.
- `[analog]`, `[eval]`: grids and windows. The defaults assume about two years of weekly data.
- `[demo]`, `[viewer.shots]`, `[agent] analog_text_launch`: SKU and week picks for the demo, the
  viewer GIF and text analogs. They must exist in the new data.
- `[embeddings]`: the description encoder (English, 384 dimensions). A different dimension also
  needs `queries/schema/schema.cypher` and the `vector($list, 384, FLOAT32)` calls changed.

### Themes

`config/themes.toml` holds curated whole-word keywords per theme (gift-ware motifs and
occasions for this dataset). A product `HAS_THEME` when a keyword is a whole word of its
upper-cased description (`graph/build.theme_matches`, ASCII `[A-Z0-9]+` words). Themes feed the
`theme_momentum` feature (`queries/features/theme_momentum.cypher`), the analog score (`w_theme`)
and the simulated Christmas booster (`simulation.christmas_theme`). Write a themes file for your
catalogue, or replace it with categories. An empty theme set works: `theme_momentum` is then 0,
and E2 (its ablation) becomes uninformative.

### Rebuild and re-evaluate

```bash
make data                 # ft data: your adapter -> data/processed/
make init-store
make build FORCE=1        # base, cycles, simulation, analogs
make eval                 # E1, E2, E3a, E4, FVA -> eval/report.md
make export export-json   # committed store + viewer JSON
```

Then regenerate the query goldens (`queries/golden/`) and the README numbers. Goldens and many
tests pin Online Retail II values and are expected to change.

## 2. A real change log -> Change nodes and ALTERS edges

**Simulated today.** `sim.plan_changes` (`src/forecasttrail/sim/__init__.py`) generates
`data_revision`, `price_change` and `model_bump` changes. `forecast/step.py` applies them
before fitting each cycle, and `sim/step.py` writes them to the graph. Every one has
`Change.injected = true` (ADR-0008).

A real log needs, per change:

| Field | Graph | Notes |
|---|---|---|
| `id` | `Change.id` | unique |
| `cycle` | `Change.cycle` | ISO id of the first cycle that saw the change (booking cycle); compared as strings |
| `sku` | `(Change)-[:AFFECTS]->(Product)` | empty for model-wide changes, which AFFECT every forecast-set SKU (`sim/step.affects_rows`) |
| `kind` | `Change.kind` | `data_revision`, `price_change`, `model_bump`, or a new kind |
| `source` | `(Change)-[:IN_SOURCE]->(Source)` | a Source the drivers are `COMPUTED_FROM` (`forecast/cycles.SOURCES`); `sim.SOURCE` maps kind -> source |
| `magnitude`, `description` | properties | free text is shown by the agent and viewer |

Write them with `queries/load/changes.cypher` and `queries/load/change_affects.cypher`.
`explain/change` (ADR-0016) then finds them: a Change `IN_SOURCE` of a moved driver's source,
`AFFECTS` the SKU, with `c1 < cycle <= c2`.

**ALTERS by diff (ADR-0022).** `(Change)-[:ALTERS {delta}]->(Week)` records the input cells a
change altered. `sim/lineage.change_alters` builds the sku x week `qty` and `price` matrices
(`features.input_matrices`) as known at the last cycle, twice: once with every booked change,
once with all but one. Every cell that differs becomes an ALTERS row (`id, sku, week, input,
delta`; delta in units or currency), loaded by `queries/load/change_alters.cypher`. For a real
log you need **both versions of the inputs**: the data before and after each change (data
vintages or snapshots). Diff them the same way. Do not trust a "weeks affected" field in the
log. A change that alters no input (a model change) has no ALTERS edge.
`explain.week_readers` joins ALTERS with each Driver's read window to set `reads_changed_weeks`.

**MOVED effects (ADR-0023, definition from ADR-0020).** `(Change)-[:MOVED {effect}]->(Forecast)`
stores `effect = (value - value_cf) / value` for each forecast of the change's booking cycle. It
is computed by `sim/moved.write_moved` via `forecast/counterfactual.change_effects`:

1. Refit the cycle's model exactly as the cycles step did, and check that it reproduces the
   stored forecasts (`eval.e3a_refit_tolerance`, otherwise `RefitError`).
2. Data changes: predict with the same booster on features rebuilt from the inputs with the
   changes booked at that cycle removed. Changes of one SKU in one cycle are removed together,
   so the effect is joint (`joint_with` in `explain/change`).
3. Model changes: fit a model with the previous settings on the same rows and predict.

Only nonzero effects are written. With a real log, step 2 needs the same before/after inputs as
ALTERS. `sim.change_specs` / `apply_specs` is the hook that turns a change row into an input
edit (`Revision`, `PriceShift`). Add a spec for a new kind, or feed the "before" vintage
directly.

**What has to change in code** (see "Known coupling"): the cycles step calls `plan_changes`
directly, so a real log needs a loader in its place. `load/changes.cypher` takes `injected`
from the row: pass `false` for real changes (`sim/clear_changes` deletes only
`injected = true` ones).

## 3. Real overrides

**Simulated today.** `sim.persona_overrides` creates overrides for four personas
(`christmas_booster`, `stockout_fixer`, `random_tweaker`, `informed_planner`; ADR-0008,
ADR-0011). They are labelled `Planner.simulated` / `Override.simulated = true`.

Graph contract:

- `(:Planner {name, persona, simulated})`, loaded by `queries/load/planners.cypher` (rows:
  `name, persona, simulated`; pass `simulated = false` for real planners).
- `(:Planner)-[:MADE]->(:Override {id, delta_pct, reason, cycle, simulated})-[:ADJUSTS]->(:Forecast)`,
  loaded by `queries/load/overrides.cypher` (rows: `id, planner, forecast_id, delta_pct, reason,
  cycle, simulated`). `delta_pct` is a fraction: the final number is `value x (1 + delta_pct)`. The forecast
  id is `sku:cycle:target_week`.
- Live writes: the agent tool `record_override` (`queries/agent/record_override.cypher`, bounds
  `agent.override_delta_min/max`) adjusts the latest statistical forecast of a future target
  week. It does not set `simulated`. `make writers` shows it running through `relate serve`
  alongside a cycle writer.

An absolute override (a planner typing a number) converts to `delta_pct = final / value - 1`.

**FVA** (`queries/fva/by_planner.cypher`, `sim.override_fva`): per planner and reason,
`mae_model = mean |value - actual|`, `mae_final = mean |value x (1 + delta_pct) - actual|`, and
`fva = mae_model - mae_final` (positive = the override helped). The actual is `SOLD.qty` of the
target week, and a missing SOLD edge counts as 0. Restrict FVA to target weeks that already have
actuals (see "Known coupling"). The E-FVA bootstrap is in `experiments/fva.py` (ADR-0018).

## 4. A different forecasting model

The reference model is `forecast/model.py`: one global LightGBM Tweedie model per cycle, horizon
as a feature, exact TreeSHAP, split-conformal p10/p90 (ADR-0007). A replacement must provide
four things.

1. **Per-forecast additive attribution (ADR-0003).** Contributions `phi_j` with `base_value +
   sum(phi_j) = log(value)`, i.e. additive on the log scale. Downstream code relies on this:
   `forecast/cycles.check_graph` and `queries/forecast/additivity.cypher` check additivity;
   `explain/change` reports `factor = exp(delta)`; the agent prompt reads factors as
   multiplicative. Store the top `model.shap_top_k` drivers by |phi| as `DRIVEN_BY {shap,
   rank, feature_value}` plus one `OTHER` row (rank k+1, the sum of the rest, no
   feature_value) (`model.top_drivers`), and `Cycle.base_value` per cycle. A model with a
   different link (e.g. identity) must either attribute on log scale, or change these three
   places to additive deltas.
2. **Feature -> source declarations.** `features.feature_names` (the Driver names) and
   `features.driver_sources` (Driver -> Sources, written as `COMPUTED_FROM` by
   `forecast/cycles.driver_rows`). `OTHER` has no source. The Sources a change can be
   `IN_SOURCE` are `forecast/cycles.SOURCES`.
3. **Feature -> week read windows (ADR-0022).** `features.driver_reads` returns a
   `DriverReads(read_anchor, read_from, read_to)` per driver that reads input weeks. The anchor
   is `"origin"` (the last known week L) or `"target"` (L + horizon + 1), and the offsets are
   inclusive. These are stored on `Driver` and read by `explain/driver_reads`. Drivers that read
   no changeable week (calendar, horizon, OTHER) have no entry. Declare these from the model's
   real feature code, not by hand-waving: E3a and the lineage checks rely on them.
4. **Counterfactual recompute for MOVED (ADR-0017, ADR-0020, ADR-0023).** The model must be
   refittable deterministically from settings (seeded; `forecast.model.fit`) so that
   `forecast/counterfactual.change_effects` can refit a cycle, match the stored forecasts and
   predict with the change reset. If the model is not reproducible, persist the per-cycle model
   and predict from it instead of refitting. In both cases, predicting with the change reset is
   the contract.

Also provide **intervals**: `Forecast.p10` / `p90` (`model.quantiles`), with `p10 <= value <=
p90`. Keep `Forecast.kind = 'statistical'` (cold-start forecasts are `'cold_start'`). Set
`[model] version_format` (default `lgbm-{objective}-v{version}`, used by
`calendar.model_version`) so `Cycle.model_version` names the new model. Re-run `make eval`: E1 compares against the baselines in `experiments/e1.py`, and E3a
re-scores the attribution against the counterfactuals (ADR-0017).

## 5. A different agent or LLM

- **MCP is client-agnostic.** `forecasttrail-mcp` (`src/forecasttrail/mcp_server.py`, stdio)
  exposes the read-only planner tools. Any MCP client uses its own model; no key is needed on
  our side. Config snippets are in `docs/mcp/`.
- **The tools are the contract.** `src/forecasttrail/agent/tools.py`: `list_scope`,
  `list_cycles`, `forecast_history`, `explain_change`, `fva_report`, `find_analogs`,
  `cold_start_forecast`, `run_cypher` (guarded read-only, `agent/cypher_guard.py`), and
  `record_override` for the override agent. Each tool runs fixed, parameterized queries from
  `queries/agent/` and `queries/explain/` (ADR-0013). A new agent framework wraps these
  functions; it should not generate Cypher.
- **The built-in PydanticAI agents** (`agent/agents.py`: the planner agent and the override
  agent) use settings `[llm]`: `provider` (`ollama` | `anthropic` | `openai`), `base_url`,
  `models`, `request_timeout_s`. `.env` can override them with `FT_LLM_PROVIDER` /
  `FT_LLM_MODEL` plus the provider key (`agent/llm.py`). Any OpenAI-compatible endpoint works
  through `provider = "ollama"` with its `base_url`. `make agent-smoke` checks one question end
  to end.
- `explain_change` defaults to v1 (`[agent] explain_default_version`; v2 = week-level lineage,
  ADR-0022). The planner instructions in `agent/agents.py` describe the tool outputs (factors,
  `effect_ratio`, simulated labels). Keep them in step if you change the outputs.

## Known coupling outside `ingest/` and `config/`

These items still tie the code to Online Retail II or to the simulation. They are listed here
so adapters know about them. Items marked **Fixed** were moved to rows or settings with no
change to this dataset's outputs.

- Driver name `christmas_season` (`forecast/features.py`). The weeks come from settings, but
  the name is gift-ware specific. It is a Driver name stored in the graph and goldens.
- Simulated persona `christmas_booster`, its text, and the year it reads (`first cycle year -
  1`) are fixed in `sim/__init__.py` (`planners`, `christmas_lines`) and `sim/step.py`.
- The text of simulated changes ("late-booked wholesale order") appears in `sim/__init__.py`,
  `experiments/e3a.py` and `experiments/e3a_lineage.py`.
- `sim.EXPECTED_DRIVER["data_revision"] = "lag_1|rolling_4"` assumes the default lags and
  windows.
- **Fixed:** E3a decoys (`experiments/e3a.py`, `e3a_lineage.py`) take source names from
  `sim.SOURCE` instead of literals.
- **Fixed:** `load/changes.cypher`, `load/planners.cypher` and `load/overrides.cypher` take
  `injected` / `simulated` from the row (the simulation step passes `true`).
- The cycles step generates changes itself (`forecast/step.py`, `plan_changes`); there is no
  path for reading a change log from a file.
- `Week` nodes exist only for weeks in `weekly_sales`. A forecast whose target week is beyond
  the data has no `Week` to `TARGETS`, so `load/forecasts` drops it and the cycles check fails.
  Forecasting into the real future needs Week nodes created ahead of time.
- FVA counts a missing `SOLD` edge as 0 sales, so it assumes every target week already has
  actuals (true in this backtest setting).
- **Fixed:** the viewer's simulated-data note takes the dataset credit from
  `[data] attribution` (`graph/viewer_json.SIMULATED_NOTE`).
- **Fixed:** `Cycle.model_version` comes from `[model] version_format` (it was hard-wired to
  `lgbm-...` in `forecast/calendar.py`).
- Example ids such as `2011-W37` appear in agent prompts, MCP and CLI help.
- The calendar is weekly with Monday-start ISO weeks throughout (`forecast/calendar.py`,
  `agent/tools.WEEK_ID`, Week ids). Daily or monthly data needs aggregating to weeks.
- Theme matching splits descriptions into ASCII `[A-Z0-9]+` words (`graph/build._WORD`), and
  the default embedding model is English.
