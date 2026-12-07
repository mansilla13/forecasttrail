# WP5.3 phase B progress (ADR-0022 week-level lineage)

Worktree ft-wp5-lineage, branch wp5-lineage (HEAD 93ec749 = ADR-0022). Working store:
stores/tmp/lineage. No commits by the agent.

## Milestones
- [x] M0 (2026-12-07) Baseline full build of stores/tmp/lineage started (pre-lineage code), for G0
  and the spike. Log: scratchpad build1.log.
- [x] M1 Spike (relate-db 1.5.0, in-memory store): `date - duration({weeks: n})`,
  `date + duration({weeks: -52})`, `$n` and expression arguments, year boundary (2010-W52 ->
  2011-W01) and range filters on Week.start all compile and are correct: 13,310 (week, n) pairs,
  n in -60..60, 0 mismatches vs Python. Path taken: **derived windows (option 3)**; the
  materialized READS fallback is not used. Pinned by tests/test_lineage.py.
- [x] M2 Section 1: `features.input_matrices` / `matrix_features` factored out of build_features
  (shared); `sim.change_specs`/`apply_specs` (apply_changes unchanged in behaviour);
  `sim/lineage.py` change_alters (diff with-all minus without-one; decoys diffed against with-all);
  `load/change_alters` written by the simulation step; `sim/change_alters` read-back query.
  Real plan: 210 ALTERS edges (54 qty, 156 price), every real change has >= 1, bump none.
- [x] M3 Section 2: `features.driver_reads` + `DriverReads.contains`; load/drivers sets
  read_anchor/read_from/read_to (cycles.driver_rows); `explain/driver_reads` query.
- [x] M4 Section 3: `queries/explain/change_lineage.cypher` (params sku, week, c1, c2, eps);
  explain/change untouched; `explain.explain_pair_lineage` (not wired into any caller).
- [x] M5 tests/test_lineage.py (spike pin, driver_reads, G1 exactness, ALTERS diff, fixture
  lineage + leakage, no features/forecast query reads ALTERS/read_*, built-store G2 + goldens);
  tests/params_lineage.py, tests/goldens_lineage.py. Review notes fixed in
  tests/test_counterfactual.py and report wording. G1 test passes (3 cycles x 4 SKUs x 61 weeks).
- [x] M5b E3a: second arm in experiments/e3a.py + experiments/e3a_lineage.py; outputs
  e3a_lineage.csv, e3a_lineage_cases.csv, e3a_readweek_decoys.csv; e3a.csv/e3a_cases.csv/
  e3a_decoys.csv/e3a_refit.csv unchanged in content (G0 checked in-run against the previous
  files). Report renderer `_e3a_lineage`. New eval query `eval/pair_driver_deltas`.
- [x] M6 Rebuild of stores/tmp/lineage with lineage code: 9 m 39 s, clean build record written.
  Goldens queries/golden/lineage_*.json written (tests/goldens_lineage.py).
- [x] M7 `FT_STORE=stores/tmp/lineage uv run ft eval e3a` (~2 m 05 s): G0, G2, G3 pass (G1 is the
  test). S1 fails for data_revision, holds for price_change; S2 fails on 1 model_bump pair
  (organic identical). All lost material TPs: carried only by a non-reading driver (sku_age 8,
  lag_52 1, theme_momentum 1). ADR-0022 phase-B note appended. Callers NOT switched.
- [x] M8 tests/test_eval_fingerprint.py: passed, 533 s (8 m 53 s) for the full non-LLM eval
  (e1, e2, e3a, fva, e4) on stores/tmp/lineage; build record still valid. > 2 min, so it is
  `@pytest.mark.slow` (marker registered in pyproject.toml), `make test`/`make check` exclude
  slow, new `make test-full`/`make check-full` include it (still not llm/cli). CI
  (.github/workflows/ci.yml, `-m "not llm and not cli"`) left unchanged: the test skips there
  (no built store). `FT_STORE=stores/tmp/lineage make check`: ruff/format/pyright clean,
  508 passed, 4 skipped (export .rl), 3 deselected, 2 m 22 s.
- [x] M9 `FT_STORE=stores/tmp/lineage make check-full`: lint/format/pyright clean, 509 passed,
  4 skipped, 2 deselected (llm, cli), 11 m 33 s. Final report sent. Nothing committed.

## Owner additions (2026-12-07)
1. E3a must open its source store read-only. Finding: every source-store open in experiments
   already goes through `ctx.read_store()` (read_only=True). The writable `open_store(path)` in
   `e3a._write_decoys` opens the **scratch copy** (`scratch_store`, a fresh temp dir; the
   coordinator allowed it to stay writable). No other writable open in an experiment path.
2. tests/test_eval_fingerprint.py: full non-LLM eval into tmp_path, then
   `clean_build_problems(store, BUILD_STEPS.names) == []`. Store: working store, else
   stores/tmp/lineage, only with a valid record; skips otherwise. Runtime -> decides slow marker
   (> 2 min: `@pytest.mark.slow`, excluded from make check, new `make check-full`).

## Decisions not in the ADR (flag to reviewer)
- Read-week decoys: distinct SKUs (as ADR-0020); scored on the transition's pairs with a read
  driver |delta shap| > eps; the bump transition counts as "a real change booked on the SKU"
  (model_bump AFFECTS every SKU), so it is excluded. Scored in their own scratch copy so they
  cannot touch the ADR-0020 decoy scoring (G0).
- Lost-TP reasons are computed per pair (material, old top-1 hit, new top-1 miss) from the new
  arm's rows: no top-3 driver reads an altered week / a reader is there but |delta| <= eps /
  still named but ranked below another cause.
- Goldens for write query load/change_alters are via its read-back `sim/change_alters`.
