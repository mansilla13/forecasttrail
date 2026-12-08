// E1 (WP9): the stored split-conformal p10-p90 interval of every statistical (cycle) forecast
// (ADR-0007), scored against actuals on the E1 backtest rows.
MATCH (f:Forecast {kind: 'statistical'})
RETURN f.sku AS sku, f.cycle AS cycle, f.horizon AS horizon, f.target_week AS target_week,
       f.p10 AS p10, f.p90 AS p90
ORDER BY f.id
