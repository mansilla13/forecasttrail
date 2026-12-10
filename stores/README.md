# stores/

The saved graph. `forecasttrail.rl` is the whole ForecastTrail graph in one Relate file; `make
demo` and the MCP server read it. You never need to open it by hand: run `make demo`, or see the
project README to open it in Neo4j Browser.

| Path | Committed | What it is |
| --- | --- | --- |
| `forecasttrail.rl` | yes | The lean store written by `make export` from a clean build |
| `planning/` | no (`.gitignore`) | Local working store from `make build`; `make clean` removes it |
| `tmp/` | no (`.gitignore`) | Scratch stores (for example the `make writers` copy) |

Paths come from `config/settings.toml` `[paths]` (`committed_store`, `working_store`,
`tmp_stores`).
