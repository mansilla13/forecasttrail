# ADR-0002: One graph holds all planning cycles

- Status: accepted
- Date: 2026-12-03

## Context
The core question is "what changed between cycle A and cycle B?".

## Options
1. One `.rl` per cycle, compared in Python.
2. One graph, cycles as `Cycle` nodes, forecasts linked by `REVISES`.

## Decision
Option 2. A cross-cycle explanation is a single Cypher `MATCH` along `REVISES`.

## Consequences
No physical isolation between cycles; per-cycle snapshots can still be exported if needed.
