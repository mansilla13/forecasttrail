# ADR-0003: Store top-5 SHAP drivers plus an OTHER residual, on the log scale

- Status: accepted
- Date: 2026-12-03

## Context
~20 features × ~15k forecasts would mean ~300k DRIVEN_BY edges. Explanations must add up.

## Decision
Store the top 5 contributions by absolute value plus `OTHER` = sum of the rest, with the base
value on the `Cycle` node. Tweedie SHAP is additive on the log scale; show deltas as
multiplicative factors (exp(delta)).

## Consequences
4× fewer edges, exact additivity (tested). Small drivers merge into OTHER; factors do not add up
in units, which the README explains once.
