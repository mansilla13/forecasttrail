# eval/

| Experiment | Question | Script (to write) | Needs key |
| --- | --- | --- | --- |
| E1 | Is the model sound? (vs seasonal naive, ETS/Croston) | `e1_backtest.py` | no |
| E2 | Does the graph feature improve the forecast? (ablation + bootstrap CI) | `e2_ablation.py` | no |
| E3 | Are explanations right? (a) Cypher-only, (b) LLM + graph tools, (c) LLM + raw logs | `e3_explain.py` | (b), (c) |
| E4 | Do analogs beat simpler cold-start methods? day 0 vs week 1 | `e4_analog.py` | no |
| FVA | Do overrides help? (simulated personas) | `fva.py` | no |

`make eval` writes `results/*.csv` and `report.md`. README numbers come only from `report.md`.
