# Same agent, three levels of context: one worked example

**A single example, not a measurement.** Same agent (Claude Code, one-shot `claude -p`), same two
questions, three levels of context. All changes involved are **simulated** and labeled as such in the
data. A proper evaluation of agents with and without the graph (E3b) is on the
[roadmap](roadmap.md).

| Level | What the agent had |
| --- | --- |
| **1. No data** | Only the question (run from an empty folder, ForecastTrail tools disconnected) |
| **2. Flat tables** | The same facts as three CSV tables pasted into the prompt: the SKU's weekly sales (as stored, revisions included), its forecast per cycle, and the change log (no lineage, no measured effects) |
| **3. The graph** | ForecastTrail's read-only MCP tools on the committed Relate store |

## Question 1: SKU 22139, week 2011-W40, cycles 2011-W36 → 2011-W37

| | What the agent concluded | Against the stored graph |
| --- | --- | --- |
| **1. No data** | Declined: it found no data and did not guess | – |
| **2. Flat tables** | The simulated +52% late order explains the whole rise (82.74 → 160.17). It also assumed the stored sales for W34–W36 were the *pre*-revision values and multiplied them by 1.52 again | Right cause, but **over-attributed**, and it **misread the data**: the stored weeks already include the revision, and nothing in a flat table says so |
| **3. Graph** | Forecast ×1.94; the order's **measured effect is ×1.37**; it reaches the forecast through `rolling_4`, which reads the revised weeks; `sku_age` (×1.33) is linked to the change but **does not read the revised weeks**, so its part should not be blamed on the order. The listed factors multiply to the total | Matches the stored path and the `MOVED` effect |

## Question 2: SKU 21913, week 2011-W35, cycles 2011-W33 → 2011-W34

| | What the agent concluded | Against the stored graph |
| --- | --- | --- |
| **1. No data** | Declined: it found no data and did not guess | – |
| **2. Flat tables** | The simulated −15% price cut is the "most likely" cause, but the tables "can't prove" it; recent sales "don't explain the rise" | Plausible cause, **no measurement**, and the claim about recent sales is wrong |
| **3. Graph** | Forecast ×1.66; the price cut's **measured effect is ×1.34**, through the `price` driver (×1.20); recent sales (`rolling_4`) **also added ×1.17**; the model itself barely changed (×1.006). The listed factors multiply to the total | Matches the stored path and the `MOVED` effect |

## What the graph adds

With flat tables, a capable agent can often find the *likely* cause. What it cannot do:

1. **Measure** how much of the move a change explains. The graph stores a counterfactual effect on
   every change that moved a forecast (`MOVED {effect}`).
2. **Tell which drivers actually read the changed data.** Lineage (`DRIVEN_BY → COMPUTED_FROM →
   Source ← IN_SOURCE`, plus `ALTERS` on the weeks) separates real paths from coincidences.
3. **Know what the data already contains.** The tables-only agent double-counted a revision it could
   not see; in the graph, the revision is a node linked to the weeks it altered.

These are exactly the parts of an explanation that make it auditable, and they come from the
connections, not from the raw numbers.

*Reproduce:* export the flat tables read-only from `stores/forecasttrail.rl`, ask with and without
the tables using `claude -p`, and ask with the tools connected (`docs/mcp/agents.md`). Answers vary
from run to run.
