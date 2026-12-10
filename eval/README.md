# eval/

The evaluation results. `make eval` writes [`report.md`](report.md), the source of every result
number in the project README, and one CSV per experiment in `results/`. Open `report.md` first.

| Experiment | Question | Module (`src/forecasttrail/experiments/`) | Needs key |
| --- | --- | --- | --- |
| E1 | Is the model sound? (vs seasonal naive, ETS/Croston) | `e1.py` | no |
| E2 | Does the graph feature improve the forecast? (ablation + bootstrap CI) | `e2.py` | no |
| E3 | Are explanations right? (a) Cypher-only, (b) LLM + graph tools, (c) LLM + raw logs | `e3a.py` (a); (b), (c) not implemented | (b), (c) |
| E4 | Do analogs beat simpler cold-start methods? day 0 vs week 1 | `e4.py` | no |
| FVA | Do overrides help? (simulated personas) | `fva.py` | no |

Each module registers `@experiment("<name>")` (see `forecasttrail.steps`). `make eval` writes
`results/<name>.csv` and `report.md`. README result numbers come only from `report.md`.

`make eval` runs the experiments that need no key: E1, E2, E3(a), FVA and E4. `make eval-llm`
(`ft eval --llm`) runs the LLM slots E3(b) and E3(c), which `forecasttrail.steps` declares in a
module `experiments/e3_llm.py` that was never written ((c) was dropped, (b) not implemented), so
today it runs no experiment and only rewrites `report.md` from the existing results.
