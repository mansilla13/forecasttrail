#!/usr/bin/env bash
# ForecastTrail: connect your AI agent in one step.
#
#   bash connect-ai.sh                 # inside an existing forecasttrail clone
#   bash connect-ai.sh ~/forecasttrail # a clone elsewhere (cloned + set up if missing)
#   bash connect-ai.sh --disconnect    # remove ForecastTrail from every agent
#
# Registers ForecastTrail's read-only MCP server with every agent it finds:
#   Claude Code (claude) · OpenAI Codex (codex; also the ChatGPT desktop app)
#   Grok Build (grok) · Gemini CLI (gemini)
# and checks the free local option (Ollama + `make agent`).
set -euo pipefail

REPO_URL="https://github.com/mansilla13/forecasttrail.git"
TARGET="${1:-.}"
NAME="forecasttrail"
DEMO_DIR="$HOME/mcp-demo"

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  ✓ %s\n' "$*"; }
skip() { printf '  – %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*"; }
fail() { printf '\n✗ %s\n' "$*" >&2; exit 1; }
RESULTS=()

# Disconnect ------------------------------------------------------------------
if [ "$TARGET" = "--disconnect" ]; then
  say "Disconnecting ForecastTrail from your AI agents"
  if command -v claude >/dev/null; then
    claude mcp remove "$NAME" --scope user >/dev/null 2>&1 && ok "Claude Code" || skip "Claude Code: not connected"
  fi
  if command -v codex >/dev/null; then
    codex mcp remove "$NAME" >/dev/null 2>&1 && ok "OpenAI Codex" || skip "OpenAI Codex: not connected"
  fi
  if command -v grok >/dev/null; then
    grok mcp remove "$NAME" >/dev/null 2>&1 && ok "Grok Build" || skip "Grok Build: not connected"
  fi
  S="$HOME/.gemini/settings.json"
  if [ -f "$S" ]; then
    cp "$S" "$S.bak.$(date +%Y%m%d%H%M%S)"
    python3 - "$S" "$NAME" <<'PY'
import json, sys, pathlib
p, name = pathlib.Path(sys.argv[1]), sys.argv[2]
d = json.loads(p.read_text()) if p.read_text().strip() else {}
removed = d.get("mcpServers", {}).pop(name, None) is not None
if "mcpServers" in d and not d["mcpServers"]:
    del d["mcpServers"]
p.write_text(json.dumps(d, indent=2) + "\n")
print("  ✓ Gemini CLI (backup saved)" if removed else "  – Gemini CLI: not connected")
PY
  fi
  printf '\n  Done. The repo, the graph and %s were not touched.\n' "$DEMO_DIR"
  printf '  To delete the project too:  rm -rf <your forecasttrail folder>\n'
  exit 0
fi

# 1. Get the project ----------------------------------------------------------
say "1/4 Project"
command -v git  >/dev/null || fail "git is not installed."
command -v make >/dev/null || fail "make is not installed."
command -v uv   >/dev/null || fail "uv is not installed: https://docs.astral.sh/uv/ (one command), then rerun."

if [ ! -f "$TARGET/pyproject.toml" ]; then
  [ "$TARGET" = "." ] && TARGET="./forecasttrail"
  echo "  cloning into $TARGET ..."
  git clone --quiet "$REPO_URL" "$TARGET"
fi
REPO="$(cd "$TARGET" && pwd)"
[ -f "$REPO/stores/forecasttrail.rl" ] || fail "$REPO is not a ForecastTrail clone."
ok "repo: $REPO"

if ! uv run --directory "$REPO" python -c "import forecasttrail" >/dev/null 2>&1; then
  echo "  running make setup (about 1 minute the first time) ..."
  make -C "$REPO" setup >/dev/null
fi
ok "environment ready"

SERVER=(uv run --directory "$REPO" forecasttrail-mcp)

# 2. Register with each installed agent --------------------------------------
say "2/4 Connecting your AI agents"

# Claude Code
if command -v claude >/dev/null; then
  claude mcp remove "$NAME" --scope user >/dev/null 2>&1 || true
  if claude mcp add --scope user "$NAME" -- "${SERVER[@]}" >/dev/null 2>&1; then
    ok "Claude Code"; RESULTS+=("Claude Code      → run: claude")
  else warn "Claude Code: registration failed (try: claude mcp add --scope user $NAME -- ${SERVER[*]})"; fi
else skip "Claude Code not installed"; fi

# OpenAI Codex (shared with the ChatGPT desktop app and the Codex IDE extension)
if command -v codex >/dev/null; then
  codex mcp remove "$NAME" >/dev/null 2>&1 || true
  if codex mcp add "$NAME" -- "${SERVER[@]}" >/dev/null 2>&1; then
    ok "OpenAI Codex (also ChatGPT desktop app)"; RESULTS+=("OpenAI Codex     → run: codex")
  else warn "Codex: registration failed (try: codex mcp add $NAME -- ${SERVER[*]})"; fi
else skip "OpenAI Codex not installed"; fi

# Grok Build (xAI's official grok CLI)
if command -v grok >/dev/null; then
  grok mcp remove "$NAME" >/dev/null 2>&1 || true
  if grok mcp add "$NAME" -- "${SERVER[@]}" >/dev/null 2>&1; then
    ok "Grok Build"; RESULTS+=("Grok Build       → run: grok")
  else warn "grok: registration failed. This needs xAI's official Grok Build CLI (not the community grok-cli). Try: grok mcp add $NAME -- ${SERVER[*]}"; fi
else skip "Grok Build not installed"; fi

# Gemini CLI (settings file)
if command -v gemini >/dev/null; then
  mkdir -p "$HOME/.gemini"; S="$HOME/.gemini/settings.json"
  [ -f "$S" ] && cp "$S" "$S.bak.$(date +%Y%m%d%H%M%S)"
  python3 - "$S" "$NAME" "${SERVER[@]}" <<'PY'
import json, sys, pathlib
p, name, cmd = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
d = json.loads(p.read_text()) if p.exists() and p.read_text().strip() else {}
d.setdefault("mcpServers", {})[name] = {"command": cmd[0], "args": cmd[1:]}
p.write_text(json.dumps(d, indent=2) + "\n")
PY
  ok "Gemini CLI (backup of your settings saved)"; RESULTS+=("Gemini CLI       → run: gemini")
else skip "Gemini CLI not installed"; fi

# 3. Free local option ---------------------------------------------------------
say "3/4 Free local option (no account, no key)"
if command -v ollama >/dev/null; then
  if ollama list 2>/dev/null | grep -q "qwen3:8b"; then
    ok "Ollama + qwen3:8b ready"; RESULTS+=("Built-in agent   → run: make -C $REPO agent")
  else
    warn "Ollama found, model missing. To use it: ollama pull qwen3:8b  (about 5 GB), then make -C $REPO agent"
  fi
else skip "Ollama not installed (optional: https://ollama.com)"; fi

# 4. Next steps ---------------------------------------------------------------
say "4/4 Ready"
mkdir -p "$DEMO_DIR"
if [ ${#RESULTS[@]} -eq 0 ]; then
  cat <<EOF
  No AI agent found. You can still explore without AI:
    make -C $REPO demo      # answers in the terminal
    make -C $REPO viewer    # interactive graph on http://localhost:8000
    or open https://mansilla13.github.io/forecasttrail/
  Install any of: Claude Code, OpenAI Codex, Grok Build, Gemini CLI, then rerun this script.
EOF
  exit 0
fi

printf '  Connected:\n'; printf '    %s\n' "${RESULTS[@]}"
cat <<EOF

  Start your agent from an empty folder (so it uses the tools, not the repo files):
    cd $DEMO_DIR

  Type /mcp to see '$NAME', then ask:
    Why did the forecast for SKU 22139, target week 2011-W40, change between
    cycles 2011-W36 and 2011-W37?

  Expected: it calls a ForecastTrail tool and mentions a SIMULATED late order with
  a measured effect of x1.37. Every tool is read-only: nothing can be changed.

  To disconnect later from every agent at once:
    bash $0 --disconnect
EOF
