"""LLM client abstraction.

This module is intentionally provider-agnostic and contains NO networking
code. Concrete adapters (Anthropic, OpenAI, vLLM on GX10) are out of MVP
scope; for now we expose only the abstract surface plus an offline
FakeLLMClient (see fake_client.py) so the higher layers can be written
and tested today.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class LLMError(Exception):
    """Raised by any LLM client when generation fails for a recoverable reason
    (rate limit, schema mismatch, malformed JSON, etc.)."""


class LLMClient(ABC):
    """The minimal interface every LLM adapter must implement.

    Subclasses may add provider-specific knobs (model id, temperature, ...)
    via __init__; the surface used by the rest of the codebase is just
    `generate_text` and `generate_json`.
    """

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Stable identifier (e.g. 'anthropic', 'openai', 'fake')."""

    @abstractmethod
    def generate_text(self, prompt: str) -> str:
        """Return free-form text for `prompt`."""

    @abstractmethod
    def generate_json(self, prompt: str, schema_name: str | None = None) -> dict:
        """Return a JSON object response.

        `schema_name` is an opaque hint a real adapter may use to constrain
        generation (e.g. with structured-output mode). Implementations must
        always return a `dict` — never raw text.
        """
