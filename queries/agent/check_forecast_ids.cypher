// WP7b writers invariant: Forecast ids are unique. Params: none. Returns forecasts, ids
// (equal when no id is duplicated).
MATCH (f:Forecast)
RETURN count(f) AS forecasts, count(DISTINCT f.id) AS ids
