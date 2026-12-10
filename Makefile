# ForecastTrail - every workflow is a make target. Run `make help`.
SHELL := /bin/bash
.DEFAULT_GOAL := help
UV ?= uv
RUN := $(UV) run
STORE_DIR := stores/planning
STORE_RL := stores/forecasttrail.rl

.PHONY: help
help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

# ---------------------------------------------------------------- setup
.PHONY: setup
setup: ## Install Python 3.12 + deps, git hooks, then check the environment
	$(UV) sync
	-$(RUN) pre-commit install
	$(RUN) ft doctor

.PHONY: doctor
doctor: ## Check Python, Relate library/CLI, config, stores, keys
	$(RUN) ft doctor

# ---------------------------------------------------------------- quality
.PHONY: lint
lint: ## ruff lint + format check
	$(RUN) ruff check .
	$(RUN) ruff format --check .

.PHONY: fmt
fmt: ## Auto-format
	$(RUN) ruff format .
	$(RUN) ruff check . --fix

.PHONY: typecheck
typecheck: ## pyright
	$(RUN) pyright

.PHONY: test
test: ## pytest (no key, no CLI needed; slow tests excluded)
	$(RUN) pytest -m "not llm and not cli and not slow and not browser"

.PHONY: test-full
test-full: ## pytest including slow tests (full eval on a built store); still no llm/cli
	$(RUN) pytest -m "not llm and not cli and not browser"

.PHONY: test-browser
test-browser: ## pytest -m browser: the viewer in headless Chromium (needs `make browser`)
	$(RUN) pytest -m browser

.PHONY: check
check: lint typecheck test ## Everything CI runs

.PHONY: check-full
check-full: lint typecheck test-full ## make check plus the slow tests

# ---------------------------------------------------------------- pipeline (filled by work packages)
.PHONY: data
data: ## WP1: download + clean Online Retail II -> data/processed/
	$(RUN) ft data

.PHONY: init-store
init-store: ## Create the working store and apply the schema
	$(RUN) ft init-store

.PHONY: build
build: ## All registered steps (base, cycles, simulation, analogs) -> FT_STORE or stores/planning/ (STEP=name, FORCE=1)
	$(RUN) ft build $(if $(STEP),--step $(STEP),) $(if $(FORCE),--force,)

.PHONY: export
export: ## WP8: clean full build (FT_STORE, never one an agent/demo wrote to) -> lean stores/forecasttrail.rl (OUT=path.rl)
	$(RUN) ft export $(if $(OUT),--out $(OUT),)

.PHONY: export-json
export-json: ## WP8: viewer JSON (paths, FVA, cold start) -> viewer/data/ (STORE=path to read)
	$(RUN) ft export-json $(if $(STORE),--store $(STORE),)

.PHONY: eval
eval: ## WP5-WP6: E1, E2, E3(a), E4, FVA -> eval/report.md (no key)
	$(RUN) ft eval

.PHONY: eval-llm
eval-llm: ## (planned) LLM parts of E3: planned, not implemented in this submission
	$(RUN) ft eval --llm

# ---------------------------------------------------------------- demo and agents
.PHONY: demo
demo: ## Judges start here: explained forecast, FVA, cold start from the committed store (no LLM, no key)
	$(RUN) ft demo $(if $(STORE),--store $(STORE),)

.PHONY: agent
agent: ## Planner agent (LLM from settings [llm]: local Ollama by default; Q="question")
	$(RUN) ft agent $(if $(Q),"$(Q)",)

.PHONY: agent-smoke
agent-smoke: ## Manual LLM check (not in check/CI): endpoint up, one question -> a valid tool call, no "forecast missing" misread
	$(RUN) ft agent-smoke

.PHONY: mcp
mcp: ## forecasttrail-mcp over stdio (what Claude Code / Desktop start; see README "MCP")
	@$(RUN) forecasttrail-mcp

.PHONY: serve
serve: ## relate serve: Bolt 7687, HTTP 7474, MCP 7475 on the working store (auth: FT_BOLT_TOKEN)
	@AUTH="$$($(RUN) python -m forecasttrail.agent.bolt auth)"; \
	if [ -n "$$AUTH" ]; then export RELATE_AUTH="$$AUTH"; fi; \
	relate serve --database $(STORE_DIR) --bolt 7687 --http 7474 --mcp 7475

.PHONY: writers
writers: ## Two-writer demo through `relate serve` on a scratch copy (no LLM; simulated override writer)
	$(RUN) ft writers

.PHONY: browser
browser: ## Download playwright's headless Chromium to ~/.cache/ms-playwright (no sudo)
	$(RUN) playwright install chromium-headless-shell

.PHONY: viewer-gif
viewer-gif: ## WP8: viewer shots (a), (b) + GIF of [viewer.shots] -> docs/img/ (DATA=viewer JSON dir)
	$(RUN) python -m forecasttrail.viewer_shots $(if $(DATA),--data $(DATA),)

.PHONY: report-pdf
report-pdf: ## WP9: docs/technical-report.md -> docs/forecasttrail-technical-report.pdf (headless Chromium)
	$(RUN) python -m forecasttrail.report_pdf

.PHONY: viewer
viewer: ## Serve the browser viewer on http://localhost:8000
	$(RUN) python -m http.server 8000 --directory viewer

.PHONY: clean
clean: ## Remove caches and the working store (keeps the committed .rl)
	rm -rf .pytest_cache .ruff_cache $(STORE_DIR) stores/tmp
