"""Settings come only from environment variables, so any host (or Terraform) can supply them."""
import os


class ConfigError(RuntimeError):
    """A required setting is missing or unsafe."""


def env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if not value:
        raise ConfigError(f"Missing required environment variable: {name}")
    return value


def env_list(name: str) -> list[str]:
    """Comma-separated list; an unset variable means an empty list."""
    return [item.strip() for item in os.environ.get(name, "").split(",") if item.strip()]


def secret(name: str, min_length: int = 32) -> str:
    """A signing key or credential. Short values are refused rather than silently accepted."""
    value = env(name)
    if len(value) < min_length:
        raise ConfigError(f"{name} must be at least {min_length} characters")
    return value
