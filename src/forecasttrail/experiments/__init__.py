"""The evaluation: the experiments `make eval` runs to produce eval/report.md.

Open the module named after an experiment (for example `e3a.py`); `report.py` renders the report.

`ft eval` experiments, one module per slot declared in forecasttrail.steps.EXPERIMENTS.

e1.py, e2.py, e3a.py, fva.py (Track A, WP5), e4.py (Track B, WP6). Each module registers one
function with `@experiment("<name>")`; the returned DataFrame is written to
eval/results/<name>.csv and listed in eval/report.md. `make eval` runs these (no key). The LLM
slots e3b and e3c (`make eval-llm`) point to an e3_llm module that was never written ((c) dropped,
(b) not implemented), so `make eval-llm` runs no experiment today.
"""
