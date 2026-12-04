"""WP7 - Planner agent, override agent, MCP server and replay.

Design: the LLM picks a tool and writes the answer; the reasoning lives in Cypher.
Tools are plain typed functions in agent/tools.py, so the framework (PydanticAI by default)
can be swapped without touching graph code.

Read-only tools: list_cycles, forecast_history, explain_change, fva_report,
find_analogs, cold_start_forecast, run_cypher (row cap + statement timeout).
Write tool (override agent only): record_override.
"""
