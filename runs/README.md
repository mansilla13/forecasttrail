# runs/

`replay/` holds recorded agent sessions (prompt, tool calls, tool results, answer) so `make demo`
works without an API key. Tool calls are re-executed live against the committed store; only the
LLM text is replayed.
