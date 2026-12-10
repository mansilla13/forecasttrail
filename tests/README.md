# tests/

The automated tests. They check the data cleaning, the forecasts, the Cypher queries, the
evaluation numbers quoted in the docs, the MCP server (lets AI assistants call the planner tools)
and the viewer. Run `make test` (no API key, no Relate CLI); open the `test_*.py` file named
after the part you are changing.

- `test_*.py`: the tests, one file per area (for example `test_ingest.py`, `test_forecast.py`,
  `test_readme_numbers.py`).
- `fixtures/`: a tiny test graph (`trail.py`) and pytest plugins for each area that build test
  stores.
- `params_*.py`, `query_params.py`: parameters used to check every query in `queries/`.
- `goldens_*.py`: the saved correct answers that queries must reproduce (in `queries/golden/`).
- `two_writer_workload.py`: the simulated workload for `test_two_writers.py`.

Markers (`pyproject.toml`): `slow` (`make test-full`), `browser` (`make test-browser`), `llm`
(needs an API key) and `cli` (needs the `relate` command installed) are excluded from `make test`.
