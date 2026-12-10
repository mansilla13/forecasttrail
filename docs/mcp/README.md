# forecasttrail-mcp: config snippets

Ready-to-copy config that lets an AI assistant ask the ForecastTrail graph questions, with no
API key. Open `mcp.json` for Claude Code or `claude_desktop_config.json` for Claude Desktop; any
other MCP client can start the same server.

`forecasttrail-mcp` is a stdio MCP server with the read-only planner tools (list_scope,
list_cycles, forecast_history, explain_change, fva_report, find_analogs, cold_start_forecast,
run_cypher). It needs no API key: the MCP client's own model does the talking. Any MCP client
works; these snippets are for Claude Code and Claude Desktop. Tested in
`tests/test_wp7b_cli.py` (the server starts from each snippet and lists its tools); a live
Claude Desktop session is not tested.

- Claude Code, from the repo root:
  `claude mcp add --scope user forecasttrail -- uv run --directory "$PWD" forecasttrail-mcp`.
  Then start `claude` from any other folder and ask, e.g., why SKU 22139's week-40 forecast
  changed between cycles 2011-W36 and 2011-W37; answers come from the read-only tools.
  (Or copy `mcp.json` to `.mcp.json` in the repo root for a project-scoped server.)
- Claude Desktop: merge `claude_desktop_config.json` into the app's config file and replace
  `/ABSOLUTE/PATH/TO/forecasttrail` with the clone's path.

Store: `--store PATH` (or env `FT_MCP_STORE`); default the committed `stores/forecasttrail.rl`,
else the working store. It is opened read-only, so it can run next to a writer.
