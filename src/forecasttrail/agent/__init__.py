"""The planner tools: the questions a demand planner can ask the graph, and every way to ask them.

Open `tools.py` first. `make demo`, the MCP server (lets AI assistants such as Claude call the
tools) and an optional chat assistant (needs an LLM, local by default) all call it.

WP7 - Planner tools, MCP server, optional LLM agents, demo and the two-writer demo.

Design: the reasoning lives in Cypher; tools are plain typed functions in agent/tools.py, so
every front end (MCP server, `ft` commands, `make demo`, the optional PydanticAI planner and
override agents) calls the same code. No front end needs an API key except a hosted LLM.

Read-only tools: list_scope, list_cycles, forecast_history, explain_change, fva_report,
find_analogs, cold_start_forecast, run_cypher (read-only connection, row cap, timeout).
Write tool (override agent / scripted override writer only): record_override.
"""
