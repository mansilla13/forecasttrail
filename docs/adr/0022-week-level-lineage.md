# ADR-0022: Week-level change lineage for explain/change (pre-registration)

- Status: accepted (owner, 2026-12-07, with two changes: a read-week diagnostic decoy and the
  ADR-0020 decoy rates moved to implementation checks); committed before any lineage code or
  rescoring
- Date: 2026-12-07

## Context
E3a (ADR-0017, amended by ADR-0020; eval/report.md) shows that explain/change matches changes to
drivers at source level: a Change IN_SOURCE `sales_history` is listed on any `sales_history`
driver whose input moved. Decoy revisions of a week no feature reads (offset 24, ADR-0020) are
named top-1 for 89% of decoys, and +0% price decoys for 21%. The owner approved week-level
lineage. This ADR fixes the design, the candidate rule, epsilon and the pass/fail criteria before
any code is written, so none of them can be tuned on E3a.

## Options
1. Keep source-level lineage and report the decoy rates as a known weakness.
2. Week-level lineage with materialized `(:Driver)-[:READS {cycle, horizon}]->(:Week)` edges.
3. Week-level lineage with the weeks each driver reads derived in Cypher from static offsets on
   the Driver node and the forecast's cycle and horizon.

## Decision
Option 3, with option 2 as a fallback in one case only (see 2 below).

### 1. ALTERS edges (what a change altered)
- `(:Change)-[:ALTERS {delta}]->(:Week)` for each week whose feature input the change altered.
  This is computed by a diff, not by reading the change's description. Take the sku x week input
  matrices that `build_features` reads (weekly qty with NaN before the first sale; price after
  forward fill), as known at the last cycle (weeks <= its last known week). Build them twice
  with `sim.apply_changes`: once with every booked change, once with the same set minus this
  change. `delta` = with - without (units for qty, currency for price). An edge is written iff
  delta != 0, exactly (no tolerance). The matrix builders are factored out of `build_features`
  and shared, so the lineage and the features cannot drift apart.
- No-op changes get no ALTERS edge: a +0% price change has a diff of exactly 0. `model_bump`
  alters no week; it stays on the `base_value` row through IN_SOURCE `model`, unchanged.
- Decoys (scratch store only, ADR-0020 guards unchanged). The same diff function is applied to
  the decoy's specification, against the same matrices. The +0% price decoy gets no edge, so
  rejecting it is true by construction, and the report says so. The revision decoy gets an edge
  to its week (last known week - 24) with delta = rint(qty x (1 + magnitude)) - qty. This is
  what its log entry claims, as a real revision would be recorded. A decoy whose week sold 0
  units gets no edge (delta 0); their number is reported. As in ADR-0020, decoys are never
  applied to the sales data, models or forecasts; only their Change node and ALTERS edges are
  written, both by the same query as real changes (`load/change_alters`).
- Read-week decoys (diagnostic, owner 2026-12-07). Separate from the ADR-0020 decoys, which stay
  unchanged. Each one is a `data_revision` Change claimed on a week that drivers do read: the
  last known week L of its cycle (read by lag_1, rolling_4 and rolling_12 at every horizon).
  It is never applied to the sales data, models or forecasts; it is linked by its claimed week
  exactly like the other decoys (ALTERS delta = rint(qty x (1 + magnitude)) - qty, magnitude
  drawn from the real revision range). Sampling, seeded: SKU x cycle pairs with no real change
  booked on that SKU in (c1, c2], whose forecast moved for other reasons (a read driver of the
  pair has |delta shap| > epsilon), and with qty > 0 at L (otherwise delta would be 0). Count
  and seed are new config keys `eval.e3a_readweek_decoys` and `eval.e3a_readweek_decoy_seed`.
  Same scratch-store rule and guards as ADR-0020.

### 2. Weeks each driver reads (derived, not materialized)
- `features.driver_reads(model)`, a pure function next to `driver_sources`, gives each Driver
  an anchor and an inclusive offset range in weeks. `origin` = the last known week
  L = target - (horizon + 1); `target` = the target week. The loader writes them as Driver
  properties (`read_anchor`, `read_from`, `read_to`) through `load/drivers`. With the current
  config: lag_1 origin 0..0; lag_2 -1..-1; lag_4 -3..-3; rolling_4 -3..0; rolling_12 -11..0;
  price origin 0..0 (forward-filled matrix); lag_52 target -52..-52 (L-50..L-47 for
  horizons 1-4).
- No reads (no properties, so the driver never carries a change): week_of_year,
  christmas_season and horizon (calendar and model); OTHER (no lineage, ADR-0007); sku_age
  (it reads only the first-sale week, which a change cannot move: revisions scale positive
  quantities by 1.3-1.6 and never create or remove a sale, and the `moved` filter already
  excludes it); theme_momentum (it reads the theme peers' graph SOLD edges, which no Change
  alters, ADR-0008).
- Why derived: (a) the reads are a pure function of config plus the cycle date, so
  materializing would copy config 48 times (12 cycles x 4 horizons) and add a second source of
  truth; (b) Driver nodes are global, so READS edges would need `cycle`/`horizon` properties,
  and every query would have to filter on them. A missing filter would silently match another
  cycle's window, which is a false attribution and a leak. A window derived from f2's own
  cycle and horizon cannot point at another cycle; (c) store size decides neither way:
  materializing would be about 12 x 4 x 21 = 1,008 edges (under 0.1 MB against the 43.8 MB
  lean export and the 47 MB trigger); (d) both options fit the rule of one parameterized query
  per file. The window bounds come from node properties, never from string building.
- Fallback, decided now: if `date - duration({weeks: n})` (or an equivalent date comparison)
  does not compile or does not return correct results on relate-db 1.5.0 in the phase B spike,
  READS is materialized as in option 2 with the same `driver_reads` output and filtered on
  `cycle = $c2` and `horizon = f2.horizon`. No other reason allows a switch.
- Exactness test (phase B gate): for sampled SKUs and cycles, perturb each week L-60..L of qty
  and of price, one at a time. The prediction-row features that change for horizon h must be
  exactly the drivers whose reads contain that week.

### 3. Candidate rule and epsilon
- A Change is a candidate on a driver row of the c1 -> c2 pair iff all of these hold:
  (i) all of the existing conditions: AFFECTS the SKU, c1 < cycle <= c2, IN_SOURCE the driver's
  source, and the driver's input moved (ADR-0016); (ii) it ALTERS a week inside the driver's
  read window for f2 (cycle c2, f2's horizon); (iii) the driver's |delta shap| > epsilon. The
  driver ranking is unchanged: the top 3 by |delta shap|, `horizon` excluded, plus the
  `base_value` row. So candidates are ranked by that |delta shap| (`rank_causes` unchanged). The
  base_value row is unchanged.
- epsilon = 0.012 on the log scale (factor outside [0.988, 1.012]), stored as `explain.lineage_epsilon`
  in settings.toml and passed as `$eps`. Derivation, from values fixed before this ADR:
  - A material change has |effect| > `e3a_effect_threshold` = 0.05, that is
    |log(v / v_cf)| > ln(1.05) = 0.0488.
  - With the current lags, windows and `revision_weeks` <= 3, at most 4 drivers read any week a
    single real change can alter: weeks L-2..L are read by lag_1, lag_2, rolling_4 and
    rolling_12; a price change's week by price only.
  - If the change's log effect were split across the drivers that read its weeks, at least one
    of them would carry more than ln(1.05) / 4 = 0.0122. Rounded down to 0.012.
  - This is a heuristic floor, not a guarantee: the cycle-to-cycle delta shap also contains the
    new week and the refit. No E3a delta-shap distribution was looked at to choose it.
- Expected and accepted: immaterial changes (|effect| <= 0.05) can fall under epsilon. That is
  why the retention criterion below covers only the material stratum.

### 4. Rescoring protocol and pre-committed criteria
- Protocol: ADR-0020 unchanged. The same seeds (`e3a_sample_seed` 2028, `bootstrap_seed` 2027,
  2,000 resamples), the same cases, decoys, counterfactual effects and strata. One E3a run
  scores two arms on the same pairs: source-level (`explain/change`, unchanged) and week-level
  (`explain/change_lineage`). The report shows the old and new tables side by side, with the
  paired difference (new - old) and a paired bootstrap CI (the same unit resamples for both
  arms).
- Gates before any rescoring (if one fails, it is a bug: fix the implementation, never the
  rule):
  - G0: the source-level arm reproduces the committed e3a.csv exactly, and e3a_decoys.csv is
    byte-identical.
  - G1: the exactness test of section 2 passes.
  - G2: every real data_revision and price_change has >= 1 ALTERS edge; no +0% price decoy and
    no model_bump has one; every ALTERS week is <= the last cycle's last known week and lies in
    the AFFECTS SKU's own data.
  - G3 (implementation check, 0 by construction; owner 2026-12-07): in the week-level arm the
    false attribution of both ADR-0020 decoy kinds is 0 at top-1 and top-3: unread-week
    revision decoys (was 0.89; reported over all decoys and over those with an ALTERS edge) and
    +0% price decoys (was 0.21; no edge). Labeled "by construction" in the report, like the
    organic check; a non-zero value is a bug.
- Success (all must hold, measured in the week-level arm):
  - S1: true positives kept on material changes (|effect| > 0.05): the top-1 drop
    (old - new, point estimate) is <= 0.10 for data_revision (0.965) and, separately, <= 0.10
    for price_change (0.422), with paired bootstrap CIs reported for both. A drop of 0.10 is
    about 2 of 19 material revisions. Correct week lineage should lose a material change only
    when the change is spread across several drivers below epsilon; a larger loss means the
    lineage drops causes that the counterfactual shows are real.
  - S2: model_bump rows and the organic check are identical in both arms (base_value path
    untouched).
- Diagnostic, no pass/fail threshold: read-week decoys (section 1). False attribution top-1 and
  top-3 in both arms, with bootstrap CIs. Interpretation fixed now: it measures robustness to a
  mislabeled change log. Lineage can only check that a logged change claims a week a moving
  driver reads, not that the data really changed, so a high rate is expected and is reported as
  the explainer's known limit: "explanations are only as reliable as the change log".
- Reported, not criteria: the immaterial stratum; the share named via the expected driver; the
  zero-effect price pairs that are still named (4 of 10 before); every material true positive
  that was lost, by reason. Reasons: carried only by a driver that does not read the altered
  weeks (lag_4, lag_52, theme_momentum: these were coincidental source matches); |delta shap|
  <= epsilon; reading driver not in the top 3.
- If S1 or S2 fails: no retuning of epsilon, the read windows or the rule. Any change would need
  a new ADR and would be labeled post hoc. The report shows both arms as they are and names the
  failed criterion. The agent tool, viewer and `forecasttrail.explain` keep `explain/change`;
  the README describes week-level lineage as a measured trade-off, not as the explainer. If all
  of them pass, those three callers switch to `explain/change_lineage` in a separate commit
  after review. Their columns are identical.

### 5. Interfaces, leakage, size
- Columns unchanged (plan section 3): `explain/change_lineage` returns driver, factor, source,
  changes, overrides; its params are sku, week, c1, c2, eps. `explain/change` stays byte-identical
  as the source-level reference. New rows in plan section 3: `explain/change_lineage`;
  `load/change_alters` (write; rows: id, week, delta); `load/drivers` rows gain read_anchor,
  read_from, read_to. design.md schema gains `(Change)-[:ALTERS]->(Week) | delta` and the
  three Driver properties. Each new query gets an EXPLAIN test and a golden output.
- Leakage: ALTERS and the Driver read properties are explanation-time facts. They are written
  by the simulation step after the cycles step, and no feature or forecast query reads them
  (test: no file under queries/features or queries/forecast mentions ALTERS or read_*). For a
  pair (c1, c2), the read windows end at or before c2's last known week, so an ALTERS edge on a
  later week (price changes persist) can never match. Test: adding an ALTERS edge after c2's
  last known week leaves the explain/change_lineage output of the pair unchanged.
- Size: ALTERS <= 24 x 3 (revisions) + 2 x (12 + 11 + ... + 1) = 156 (price changes, booking
  week to the last cycle) = 228 edges with one float each, plus 21 Driver properties. Expected
  effect on the lean export: under 0.1 MB (43.8 MB). The 47 MB PCA trigger and the 50 MB cap
  are unchanged; it gets measured at export.

### 6. Time box
This ADR plus the phase B result must be reviewed by Tue 8 Dec 12:00 Europe/Madrid. Otherwise
the branch is reverted: E3a is reported as is (ADR-0020), and week-level lineage is listed as
future work in eval/report.md and the README. This ADR's status then becomes "deferred".

## Consequences
- ADR-0020 decoy false attribution should drop to 0 by construction (G3). The informative
  numbers are how many real-change true positives are kept (S1) and why the rest are lost.
- The read-week decoys show what week-level lineage cannot catch: a change log that claims a
  read week the data never changed. Their rate is reported as a limit, not tuned against.
- The explainer ignores effects a change has only through the refit (training rows), as
  ADR-0016 already does for drivers whose input did not move.
- E3a gains one explain arm (about the same time as the existing explain pass) and one diff per
  change.

## Phase B result (2026-12-07; numbers only in eval/report.md, "E3a, week-level change lineage")
- Spike: `date +/- duration({weeks: n})` compiles and is exact on relate-db 1.5.0 (pinned in
  tests/test_lineage.py). Path taken: derived windows (option 3); the READS fallback was not used.
- Gates: G0 (e3a.csv and e3a_decoys.csv byte-identical to the files in eval/results before
  the run, which were the committed files at that run), G1 (exactness
  test), G2 and G3 all pass. epsilon, windows, rule and criteria unchanged.
- S1 **fails** for data_revision (top-1 drop on material changes above 0.10) and holds for
  price_change (no drop). S2 **fails** as worded: the organic check is identical in both arms,
  and the base_value row carries the bump on every model_bump pair in both arms, but one
  model_bump pair scores differently (SKU 21902, 2011-W34 -> 2011-W35, target 2011-W37): the old arm ranked
  that SKU's own data_revision (W35) above the bump through `sku_age`; the new arm does not list
  the revision, so the bump becomes top-1.
- Every lost material true positive is "carried only by a driver that does not read the altered
  weeks": mostly `sku_age`, once `lag_52`, once `theme_momentum`.
- **Erratum** (to section 2, `sku_age`): contrary to section 2, the `moved` filter does not
  exclude `sku_age`: `moved` is also true when the driver is in only one of the two forecasts'
  stored top-k (feature value unknown on one side), so the source-level arm attributed revisions
  to `sku_age` deltas. These are interpreted as coincidental source matches (tree-model
  interactions spread a change's SHAP effect into drivers that do not read the changed weeks);
  this interpretation is not itself measured.
- Read-week decoy decisions (section 1 diagnostic, made in implementation): one decoy per
  distinct SKU; the model_bump transition is excluded from the population; scored only on pairs
  of the decoy's transition with a read driver |delta shap| > epsilon; written into their own
  scratch copy of the store (separate from the ADR-0020 decoys); seed from config
  (`eval.e3a_readweek_decoy_seed`).
- Consequence (section 4): no retuning. `explain/change` stays the explainer for the agent tool,
  the viewer and `forecasttrail.explain`; week-level lineage is reported as a measured trade-off
  (decoy false attribution falls to 0 by construction, read-week decoys fall but stay high, and
  some material revisions lose their only attribution, interpreted as coincidental). Any change to the rule or
  criteria needs a new ADR and is post hoc.
