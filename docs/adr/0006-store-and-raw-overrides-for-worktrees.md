# ADR-0006: FT_STORE / FT_RAW_DIR overrides for parallel worktrees; one writer per store

- Status: accepted
- Date: 2026-12-04

## Context
After the SEAM step three tracks (A: WP3-WP5, B: WP6, C: WP7a) run concurrently, each in its own
git worktree (docs/plan.md §4). Relate allows one writer process per store, so the tracks must
never write the same store, and none may write `stores/planning/` on main before WP7b. Each
worktree has its own `stores/` (git-ignored), but `data/raw/` is git-ignored too, so a fresh
worktree has no raw xlsx. `settings.toml` is committed and shared; editing it per worktree would
conflict at merge.

## Options
1. Edit `settings.toml` in each worktree: conflicts at merge, easy to commit by mistake.
2. `--store` / `--raw-dir` options on every command: every command and test fixture needs them;
   pytest's `built_store` fixture would not see them.
3. Environment overrides read by `config.get_config()`, so every command and test sees the same
   paths; the CLI `--store` option keeps the last word for one-off runs.

## Decision
Option 3. `FT_STORE` overrides `paths.working_store`, `FT_RAW_DIR` overrides `paths.raw_dir`
(`config.PATH_OVERRIDES`, `config.apply_path_overrides`). Absolute values are used as given;
relative values are resolved against the repo root (the worktree's root), not the cwd. Empty
values are ignored. Precedence: `ft build --store` / `ft eval --store` > `FT_STORE` >
`settings.toml`. Typical track setup:

```bash
export FT_STORE=stores/tmp/track-a/planning
export FT_RAW_DIR=/home/jorge/relate_project/forecasttrail/data/raw   # main checkout, read-only
```

Safety: because `FT_STORE` can now point anywhere, `ft build --force` (`graph.build.wipe_allowed`)
also requires the target to be inside the repo root and never the repo root itself, the folder
of `committed_store` (`stores/`) or an ancestor of `committed_store`, on top of the WP2 rule
(working store or a store inside `paths.tmp_stores`).

## Consequences
- One writer per store holds by construction: each track writes only its own `FT_STORE`; readers
  (tests, eval) open read-only. Two shells in the same worktree must not run `ft build` at once.
- `get_config()` is cached: tests that change the environment call `get_config.cache_clear()`.
- Worktrees never write `data/raw/`; `ft data` with `FT_RAW_DIR` set reads the shared file
  (and would download into it if missing: run `make data` on main first).
