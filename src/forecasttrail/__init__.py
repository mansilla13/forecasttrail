"""ForecastTrail: a planning graph where every forecast explains itself.

Package map (one work package each, see docs/plan.md):
    graph/     Relate connection, schema, query runner, exporter       (WP0, WP2, WP8)
    ingest/    download, clean, aggregate Online Retail II              (WP1)
    forecast/  features, planning cycles, SHAP                          (WP3)
    sim/       injected changes and planner personas                    (WP4)
    analog/    embeddings, analog search, cold-start curves             (WP6)
    agent/     planner tools, MCP, agents, demo                         (WP7)
"""

__version__ = "0.1.0"
