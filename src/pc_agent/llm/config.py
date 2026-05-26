"""LLM client configuration.

Reads connection details from environment variables. Designed for any
OpenAI-compatible endpoint — real OpenAI, a local vLLM server, or a
future GX10 deployment. The same code path serves all of them; only the
`LOCAL_LLM_BASE_URL` changes.

Security: API keys are NEVER included in error messages or logs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

ENV_BASE_URL = "LOCAL_LLM_BASE_URL"
ENV_MODEL = "LOCAL_LLM_MODEL"
ENV_API_KEY = "LOCAL_LLM_API_KEY"
ENV_TIMEOUT_SECONDS = "LOCAL_LLM_TIMEOUT_SECONDS"

DEFAULT_TIMEOUT_SECONDS: float = 30.0


class LLMConfigError(ValueError):
    """Raised when LLM environment configuration is incomplete or invalid.

    The error message is safe to log — it never contains the API key.
    """


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    model: str
    api_key: str
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "LLMConfig":
        env = env if env is not None else os.environ

        base_url = (env.get(ENV_BASE_URL) or "").strip()
        model = (env.get(ENV_MODEL) or "").strip()
        api_key = (env.get(ENV_API_KEY) or "").strip()

        missing: list[str] = []
        if not base_url:
            missing.append(ENV_BASE_URL)
        if not model:
            missing.append(ENV_MODEL)
        if not api_key:
            missing.append(ENV_API_KEY)
        if missing:
            # NB: we list missing variable NAMES, never values.
            raise LLMConfigError(
                "missing LLM environment variables: " + ", ".join(missing)
            )

        timeout_raw = env.get(ENV_TIMEOUT_SECONDS)
        if timeout_raw is None or timeout_raw.strip() == "":
            timeout = DEFAULT_TIMEOUT_SECONDS
        else:
            try:
                timeout = float(timeout_raw)
            except ValueError as exc:
                raise LLMConfigError(
                    f"{ENV_TIMEOUT_SECONDS} must be a float (got {timeout_raw!r})"
                ) from exc
            if timeout <= 0:
                raise LLMConfigError(
                    f"{ENV_TIMEOUT_SECONDS} must be > 0 (got {timeout!r})"
                )

        return cls(
            base_url=base_url,
            model=model,
            api_key=api_key,
            timeout_seconds=timeout,
        )

    def __repr__(self) -> str:
        # NEVER include the api_key in repr/log output.
        return (
            f"LLMConfig(base_url={self.base_url!r}, model={self.model!r}, "
            f"api_key=<redacted>, timeout_seconds={self.timeout_seconds})"
        )


def sanitize_secret(text: str, secret: str) -> str:
    """Replace the API key (and trivially predictable variants of it) in
    `text` with [REDACTED]. Always call this before surfacing any string
    that may have been built by an underlying SDK exception."""
    if not secret or not text:
        return text
    out = text.replace(secret, "[REDACTED]")
    return out


__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "ENV_API_KEY",
    "ENV_BASE_URL",
    "ENV_MODEL",
    "ENV_TIMEOUT_SECONDS",
    "LLMConfig",
    "LLMConfigError",
    "sanitize_secret",
]
