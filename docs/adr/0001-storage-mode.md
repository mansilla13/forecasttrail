# ADR-0001: Storage mode — directory while working, single file shipped, served for shared writes

- Status: accepted
- Date: 2026-12-03

## Context
Judges must be able to inspect a persistent store without running anything. The demo needs two
agents writing to the same graph. Relate allows one writer process per store (verified on
relate-db 1.5.0: a second writable connect fails with "storage locked").

## Options
1. In memory — nothing persists; fails the submission requirement. Tests only.
2. Directory (WAL + checkpoints) — crash-safe, can be followed live and served; many files.
3. Single `.rl` file — one portable artifact; not the target for live following.

## Decision
Build into a directory store (`stores/planning/`). Ship `stores/forecasttrail.rl` produced by
`relate clone` (Python exporter as fallback). Run `relate serve` on the directory when several
agents write at once.

## Consequences
An export step and two copies to keep in sync (`make export`, checked in CI once the store exists).
The README's "Mode" answer is precise and matches the code.
