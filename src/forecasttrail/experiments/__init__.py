"""`ft eval` experiments, one module per slot declared in forecasttrail.steps.EXPERIMENTS.

e1.py, e2.py, e3a.py, fva.py (Track A, WP5), e4.py (Track B, WP6), e3_llm.py (WP8). Each module
registers one function with `@experiment("<name>")`; the returned DataFrame is written to
eval/results/<name>.csv and listed in eval/report.md.
"""
