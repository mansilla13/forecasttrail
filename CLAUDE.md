# CLAUDE.md - ForecastTrail

ForecastTrail is a Relate by Neo4j hackathon entry (deadline: Fri 11 Dec 2026, 6 PM PST).
A planning graph where every forecast explains itself: forecasts link to SHAP drivers, data
sources, logged changes and planner overrides; new products get forecasts from analogs found by
vector + graph search. Data: Online Retail II (UCI, CC BY 4.0).

Design doc (source of truth for scope, schema, queries, experiments, decisions):
[docs/design.md](docs/design.md) (exported from the Claude Doc on 2026-12-04; the repo copy is authoritative).

## Commands

```bash
make setup      # uv sync + pre-commit + ft doctor
make check      # ruff + pyright + pytest  (must be green before you stop)
make test       # pytest only
make doctor     # environment report
make init-store # working store + schema
make build      # ft build: all registered steps (STEP=base|cycles|simulation|analogs, FORCE=1)
make eval       # ft eval: all registered experiments -> eval/results/*.csv + eval/report.md
```

`ft build --step NAME` / `ft eval NAME` run one step/experiment. Steps and experiments register
in `src/forecasttrail/steps.py` (module per slot, decorator; see its docstring). Worktrees set
`FT_STORE` (working store) and `FT_RAW_DIR` (raw data dir) instead of editing settings (ADR-0006).
`ft build --step <name>` is the incremental path (adds one step to an existing store);
`ft build` with no step includes base, so on an existing store it needs `--force` (`FORCE=1`).

## Adding to the seams (add files, don't edit shared ones)

- Build step / experiment: create the slot's module and decorate one function
  (`@build_step("cycles")`, `@experiment("e4")`); slots and modules are declared in
  `src/forecasttrail/steps.py`.
- EXPLAIN parameters for new queries: add `tests/params_<track>.py` exporting `PARAMS: dict`
  (merged by `tests/query_params.py`; a key with a different value in two modules fails; `rows`
  keys merge into one row). Don't edit `tests/params_base.py` or `tests/test_scaffold.py`.
- pytest fixtures: add `tests/fixtures/plugin_<track>.py` (loaded as a plugin by
  `tests/conftest.py`); don't edit `conftest.py`.
- Date properties: append `(label, key)` to `graph/checks.DATE_PROPERTIES` (checked only where
  the label has nodes).

## How to work here

- Implement **one work package (WP) per session**. The WP table with acceptance criteria is in
  the design doc ("Build plan and Claude Code work packages"). Stop when its acceptance criteria
  pass; show the test output; list any decision the doc did not cover.
- Stubs in `src/forecasttrail/*/__init__.py` define the intended functions and their contracts.
  Keep the signatures unless there is a reason; if you change one, update callers and tests.
- Config lives in `config/settings.toml` (typed in `config.py`). Never hard-code paths, seeds,
  scopes or model parameters.
- Definition of done: tests added for new behavior, `make check` green, README or an ADR in
  `docs/adr/` updated if behavior or a decision changed.

## Code conventions

- Python 3.12, typed functions, pure functions for data transforms, no notebook-only logic.
- ruff (line length 100) and pyright "standard" must pass.
- Every number shown in the README comes from `make eval` output, never typed by hand.
- Synthetic data (injected changes, planner personas) is labeled as simulated everywhere.

## Relate rules (verified on relate-db 1.5.0, pinned)

- All Relate access goes through `forecasttrail.graph` (`open_store`, `transaction`,
  `with_retry`, `run_query`, `apply_schema`).
- **One writer process per store.** A second writable `connect()` fails with "storage locked".
  Readers use `read_only=True`. Concurrent writers go through `relate serve` (Bolt).
- **Connections are thread-affine**: use a connection only on the thread that opened it.
- **One Cypher query per `.cypher` file** in `queries/`, loaded by name, always parameterized
  (`$param`). Never build Cypher by string formatting, especially from LLM output.
- Every new query gets: an `EXPLAIN` compile test (automatic, see tests/test_scaffold.py) and,
  once the store exists, a golden output in `queries/golden/`.
- Vectors are built in Cypher: `vector($list, 384, FLOAT32)` (no Python constructor).
- Vector `SEARCH ... WHERE` filters only work on properties declared in the index
  `WITH [...]` (see `queries/schema/schema.cypher`), and only equality or ranges joined by
  `AND` (no `<>`).
- Reserved words cannot be variable names (e.g. `all` fails to parse).
- Retry a transaction only when the error's `retryable` is true (`with_retry` does this).
- `serve`, `clone` and live follow (`--read-only=live`) need the Relate CLI, not the pip package.

## Downloads and installs need the owner's OK

Ask the owner (through the orchestrator) before any download or install of tools, browsers,
models or system packages: apt, `playwright install`, `ollama pull`, model weights, new CLIs.
If a step needs one, stop and report what is needed. Adding a Python dependency to
pyproject.toml is not exempt when it pulls a large binary or model.

## Never commit

`.env`, `data/raw/`, `stores/planning/`. Always commit `stores/forecasttrail.rl` after
`make export` (keep it under 50 MB).

## Repo map

```text
config/settings.toml      all tunables
queries/                  Cypher, one query per file (+ schema/, golden/)
src/forecasttrail/
  config.py               typed settings + secrets
  cli.py                  `ft` commands (doctor, init-store, ...)
  graph/                  Relate connection, schema, query runner     WP0/WP2/WP8
  ingest/                 Online Retail II download + cleaning        WP1
  forecast/               cycles, LightGBM, SHAP                       WP3
  sim/                    injected changes, planner personas           WP4
  analog/                 embeddings, analog search, curves            WP6
  agent/                  tools, MCP server, agents, demo, writers     WP7
data/                     raw (ignored), processed, ground_truth
stores/                   planning/ (ignored), forecasttrail.rl (committed)
eval/                     experiment scripts + results + report.md
runs/                     optional E3b prompts/outputs (local model)
viewer/                   static browser viewer (WASM)
docs/adr/                 architecture decision records
tests/                    pytest
```
