// ForecastTrail graph schema. Idempotent. `{dims}` is replaced with the embedding size.
// See the design doc, "Graph schema" section, for what each label means.

// ---- uniqueness (business layer)
CREATE CONSTRAINT product_sku IF NOT EXISTS FOR (p:Product) REQUIRE p.sku IS UNIQUE;
CREATE CONSTRAINT customer_id IF NOT EXISTS FOR (c:Customer) REQUIRE c.id IS UNIQUE;
CREATE CONSTRAINT theme_name IF NOT EXISTS FOR (t:Theme) REQUIRE t.name IS UNIQUE;
CREATE CONSTRAINT week_iso IF NOT EXISTS FOR (w:Week) REQUIRE w.iso IS UNIQUE;

// ---- uniqueness (forecast and cause layers)
CREATE CONSTRAINT cycle_id IF NOT EXISTS FOR (c:Cycle) REQUIRE c.id IS UNIQUE;
CREATE CONSTRAINT forecast_id IF NOT EXISTS FOR (f:Forecast) REQUIRE f.id IS UNIQUE;
CREATE CONSTRAINT driver_name IF NOT EXISTS FOR (d:Driver) REQUIRE d.name IS UNIQUE;
CREATE CONSTRAINT source_name IF NOT EXISTS FOR (s:Source) REQUIRE s.name IS UNIQUE;
CREATE CONSTRAINT change_id IF NOT EXISTS FOR (c:Change) REQUIRE c.id IS UNIQUE;
CREATE CONSTRAINT override_id IF NOT EXISTS FOR (o:Override) REQUIRE o.id IS UNIQUE;
CREATE CONSTRAINT planner_name IF NOT EXISTS FOR (p:Planner) REQUIRE p.name IS UNIQUE;

// ---- range indexes for the explain and FVA queries
CREATE INDEX forecast_sku_cycle IF NOT EXISTS FOR (f:Forecast) ON (f.sku, f.cycle);
CREATE INDEX forecast_target_week IF NOT EXISTS FOR (f:Forecast) ON (f.target_week);
CREATE INDEX change_cycle IF NOT EXISTS FOR (c:Change) ON (c.cycle);
CREATE INDEX product_first_sale IF NOT EXISTS FOR (p:Product) ON (p.first_sale);

// ---- vector index for analog search.
// Properties used in a SEARCH ... WHERE filter MUST be listed in WITH [...]
// (verified on relate-db 1.5.0: otherwise WrongPropertyForVectorSearchFilter).
// Filters accept only equality or ranges joined by AND (no <>).
// curve_complete = first_sale + 8 weeks: an analog is eligible only if curve_complete <= launch
// (leakage rule L-b). price_band is display-only and not indexed (ADR-0005).
CREATE VECTOR INDEX product_desc IF NOT EXISTS
FOR (p:Product) ON (p.desc_emb)
WITH [p.first_sale, p.launch_price, p.curve_complete]
OPTIONS {indexConfig: {`vector.dimensions`: {dims}, `vector.similarity_function`: 'cosine'}};
