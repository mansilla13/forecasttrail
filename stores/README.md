# stores/

The saved graph. `forecasttrail.rl` is the whole ForecastTrail graph in one Relate file; `make
demo` and the MCP server read it. You never need to open it by hand: run `make demo`, or see the
project README to open it in Neo4j Browser.

| Path | Committed | What it is |
| --- | --- | --- |
| `forecasttrail.rl` | yes | `make export`: a clean build minus a few stored values nothing reads |
| `planning/` | no (`.gitignore`) | Local working store from `make build`; `make clean` removes it |
| `tmp/` | no (`.gitignore`) | Scratch stores, e.g. the two-writer demo's copy (`make writers`) |

Paths come from `config/settings.toml` `[paths]` (`committed_store`, `working_store`,
`tmp_stores`); the values left out of the committed store are listed in its `[export]
drop_properties`.
