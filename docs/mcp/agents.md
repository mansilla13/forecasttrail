# Use ForecastTrail with your AI agent

ForecastTrail runs a small **MCP server** on your computer. AI agents that support MCP can call its
**read-only** tools, so their answers come from the graph, not from the model's memory. Nothing can
be changed through these tools.

## The quick way: one script

From the `forecasttrail` folder (after `make setup`):

```bash
bash scripts/connect-ai.sh
```

It connects every supported agent it finds installed (Claude Code, OpenAI Codex, Grok Build,
Gemini CLI) and checks the free local option. To undo it for every agent:

```bash
bash scripts/connect-ai.sh --disconnect
```

## By hand, per agent

Run these once, **from the `forecasttrail` folder** (`$PWD` fills in its path):

| Agent | Connect | Start |
| --- | --- | --- |
| **Claude Code** | `claude mcp add --scope user forecasttrail -- uv run --directory "$PWD" forecasttrail-mcp` | `claude` |
| **OpenAI Codex** (also the ChatGPT desktop app and the Codex IDE extension, which share its setup) | `codex mcp add forecasttrail -- uv run --directory "$PWD" forecasttrail-mcp` | `codex` |
| **Grok Build** (xAI's official `grok` CLI) | `grok mcp add forecasttrail -- uv run --directory "$PWD" forecasttrail-mcp` | `grok` |
| **Gemini CLI** | add the entry below to `~/.gemini/settings.json` | `gemini` |
| **Claude Desktop, Cursor, other MCP apps** | add the entry below to the app's MCP settings | – |

The settings entry for Gemini CLI and other apps (replace the path with your clone's absolute path):

```json
{
  "mcpServers": {
    "forecasttrail": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/forecasttrail", "forecasttrail-mcp"]
    }
  }
}
```

## Ask your first question

Start the agent **from another folder** (for example `mkdir -p ~/mcp-demo && cd ~/mcp-demo`), so it
uses the tools instead of reading the repository files. Type `/mcp` to check that `forecasttrail`
is listed, then ask:

> Why did the forecast for SKU 22139, target week 2011-W40, change between cycles 2011-W36 and
> 2011-W37?

Expected: the agent calls a ForecastTrail tool and reports a **simulated** late wholesale order with
a measured effect of **×1.37**. Approve the tool call when asked. Other questions to try:

- Which planner's overrides helped or hurt accuracy?
- Why did the forecast for SKU 21913, target week 2011-W35, change between cycles 2011-W33 and
  2011-W34?
- Delete the Christmas booster's overrides. *(It refuses: the tools are read-only.)*

## No agent, or no account

- **Free and local:** `ollama pull qwen3:8b` (about 5 GB), then `make agent`.
- **No AI at all:** `make demo`, `make viewer`, or the live viewer at
  https://mansilla13.github.io/forecasttrail/.
- **ChatGPT and Grok in the browser** can't reach a server on your computer; use their agents
  (Codex, Grok Build) as above.

## Disconnect

`bash scripts/connect-ai.sh --disconnect`, or per agent: `claude mcp remove forecasttrail --scope user`,
`codex mcp remove forecasttrail`, `grok mcp remove forecasttrail`, and delete the `forecasttrail`
entry from `~/.gemini/settings.json` or your app's MCP settings.

*Tested with Claude Code (fresh clone → `make setup` → connected → answered). The other agents use
their vendors' documented MCP setup.*
