"""Picks the model provider from AGENT_PROVIDER."""
from functools import lru_cache

from common.config import ConfigError, env

from .base import ChatModel

PROVIDERS = ("openai", "anthropic")


def provider_name() -> str:
    name = env("AGENT_PROVIDER", "openai")
    if name not in PROVIDERS:
        raise ConfigError(f"AGENT_PROVIDER must be one of: {', '.join(PROVIDERS)}")
    return name


@lru_cache(maxsize=1)
def get_model() -> ChatModel:
    if provider_name() == "anthropic":
        from .anthropic import ClaudeModel

        return ClaudeModel()
    from .openai import OpenAIModel

    return OpenAIModel()
