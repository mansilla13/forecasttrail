"""Which model the optional LLM agents use (planner `ft agent`, override agent).

Nothing in `make demo`, `make writers` or `make check` needs a model. Default: a local
OpenAI-compatible endpoint (Ollama, settings [llm] base_url + models.ollama), no key and no
cloud. Judges with a key set FT_LLM_PROVIDER=anthropic|openai (+ ANTHROPIC_API_KEY /
OPENAI_API_KEY, optionally FT_LLM_MODEL) in .env. Model names live in settings and .env, never
in code. Building a model object never touches the network (requests happen at run time).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, get_args

from forecasttrail.config import LlmCfg, LlmProvider, Secrets, get_config, get_secrets

if TYPE_CHECKING:
    from pydantic_ai.models import Model
    from pydantic_ai.settings import ModelSettings

PROVIDERS: tuple[str, ...] = get_args(LlmProvider)


_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN = re.compile(r"<think>.*\Z", re.DOTALL | re.IGNORECASE)  # unclosed: drop to the end
_THINK_CLOSE = re.compile(r"\A.*?</think>", re.DOTALL | re.IGNORECASE)  # template opened it


def strip_think(text: str) -> str:
    """Remove reasoning-model thinking (Qwen3 `<think>...</think>`) from model text.

    Closed blocks are removed wherever they are; an unclosed `<think>` drops everything after it
    (the model was cut off while thinking); a `</think>` with no opening tag (the chat template
    opened the block) drops everything before it. Defensive layer next to `thinking = false`."""
    out = _THINK_BLOCK.sub("", text)
    out = _THINK_OPEN.sub("", out)
    out = _THINK_CLOSE.sub("", out)
    return out.strip()


def strip_think_args(args: dict[str, Any]) -> dict[str, Any]:
    """Tool arguments with thinking removed from every string value (before a tool runs)."""
    return {k: strip_think(v) if isinstance(v, str) else v for k, v in args.items()}


class LlmConfigError(ValueError):
    """The selected provider cannot be used (unknown provider, no model name, missing key)."""


@dataclass(frozen=True)
class LlmChoice:
    provider: str
    model: str
    base_url: str | None  # ollama only
    key_env: str | None  # env var holding the key (None for ollama)
    has_key: bool

    @property
    def ready(self) -> bool:
        return (
            self.provider in PROVIDERS
            and bool(self.model)
            and (self.key_env is None or self.has_key)
        )

    @property
    def status(self) -> str:
        if self.provider not in PROVIDERS:
            return f"unknown provider {self.provider!r} (use one of {', '.join(PROVIDERS)})"
        if not self.model:
            return f"no model name for {self.provider}: set FT_LLM_MODEL in .env"
        if self.key_env is not None and not self.has_key:
            return f"{self.model}: {self.key_env} not set in .env"
        where = f" at {self.base_url}" if self.base_url else ""
        return f"{self.model}{where}"


def resolve_llm(cfg: LlmCfg | None = None, secrets: Secrets | None = None) -> LlmChoice:
    """Provider and model from settings [llm], overridden by FT_LLM_PROVIDER / FT_LLM_MODEL."""
    cfg = cfg or get_config().llm
    s = secrets or get_secrets()
    provider = (s.ft_llm_provider or cfg.provider).strip().lower()
    model = (s.ft_llm_model or cfg.models.get(provider, "")).strip()
    key_env = None if provider == "ollama" else f"{provider.upper()}_API_KEY"
    return LlmChoice(
        provider=provider,
        model=model,
        base_url=cfg.base_url if provider == "ollama" else None,
        key_env=key_env,
        has_key=bool(s.api_key(provider)),
    )


def model_settings(cfg: LlmCfg | None = None) -> ModelSettings:
    """Request settings for every agent run: thinking off (settings [llm] thinking) and the
    request timeout. PydanticAI maps `thinking=False` onto each provider's own switch."""
    from pydantic_ai.settings import ModelSettings  # noqa: PLC0415

    cfg = cfg or get_config().llm
    return ModelSettings(thinking=cfg.thinking, timeout=cfg.request_timeout_s)


def build_model(choice: LlmChoice | None = None, secrets: Secrets | None = None) -> Model:
    """PydanticAI model for the choice (default: resolve_llm()). No network access here."""
    choice = choice or resolve_llm(secrets=secrets)
    if not choice.ready:
        raise LlmConfigError(f"LLM not usable: {choice.status}")
    s = secrets or get_secrets()
    # Imported here: `ft demo` and the MCP server never load provider SDKs.
    if choice.provider == "ollama":
        from pydantic_ai.models.openai import OpenAIChatModel  # noqa: PLC0415
        from pydantic_ai.providers.ollama import OllamaProvider  # noqa: PLC0415

        return OpenAIChatModel(choice.model, provider=OllamaProvider(base_url=choice.base_url))
    if choice.provider == "openai":
        from pydantic_ai.models.openai import OpenAIChatModel  # noqa: PLC0415
        from pydantic_ai.providers.openai import OpenAIProvider  # noqa: PLC0415

        return OpenAIChatModel(choice.model, provider=OpenAIProvider(api_key=s.openai_api_key))
    from pydantic_ai.models.anthropic import AnthropicModel  # noqa: PLC0415
    from pydantic_ai.providers.anthropic import AnthropicProvider  # noqa: PLC0415

    return AnthropicModel(choice.model, provider=AnthropicProvider(api_key=s.anthropic_api_key))
