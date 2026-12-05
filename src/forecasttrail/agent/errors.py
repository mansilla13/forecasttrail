"""Errors a tool raises on purpose; their text is safe to show the LLM or an MCP client."""

from __future__ import annotations


class ToolError(ValueError):
    """A tool call the graph cannot answer (unknown SKU, bad argument, rejected Cypher)."""
