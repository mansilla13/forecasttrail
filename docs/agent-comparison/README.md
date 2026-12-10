# Agent comparison: raw material

Unedited agent answers (except the visibly redacted part of `l1_*.txt`) and the flat tables used
for [the worked example](../agent-comparison.md). Agent: Claude Code, one-shot `claude -p`.

| File | Level |
| --- | --- |
| `l1_<sku>.txt` | 1. No data: ForecastTrail tools disconnected, run from an empty folder |
| `l2_<sku>.txt` | 2. Flat tables: the three CSVs below pasted into the prompt |
| `l3_<sku>.txt` | 3. The graph: ForecastTrail's read-only MCP tools connected |
| `sales_<sku>.csv`, `forecasts_<sku>_<week>.csv`, `changes_<sku>.csv` | The flat tables (exported read-only from `stores/forecasttrail.rl`; no lineage, no measured effects) |

## Reproduce

```bash
Q="Why did the forecast for SKU 22139, target week 2011-W40, change between cycles 2011-W36 and 2011-W37? Give the numbers."
T=docs/agent-comparison
mkdir -p ~/mcp-demo && cd ~/mcp-demo            # empty folder: no repo files

# Levels 1 and 2: tools disconnected
claude mcp remove forecasttrail --scope user
claude -p "$Q"
claude -p "Using ONLY the tables below, answer: $Q
$(for f in sales_22139.csv forecasts_22139_w40.csv changes_22139.csv; do echo "### $f"; cat /path/to/forecasttrail/$T/$f; done)"

# Level 3: tools connected (run the add command from the repo folder)
claude mcp add --scope user forecasttrail -- uv run --directory /path/to/forecasttrail forecasttrail-mcp
claude -p "$Q" --allowedTools "mcp__forecasttrail"
```

For SKU 21913 use target week 2011-W35, cycles 2011-W33 → 2011-W34, and the `*_21913*.csv` files.
Answers vary from run to run.
