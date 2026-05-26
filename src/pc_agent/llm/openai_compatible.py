"""OpenAI-compatible LLM client.

Works against any endpoint that speaks the OpenAI Chat Completions API —
the real OpenAI service, a self-hosted vLLM server, or a future GX10
deployment. Only the `LOCAL_LLM_BASE_URL` changes between them.

All exception paths sanitise the API key before re-raising as `LLMError`,
so a leaky upstream stack trace can't expose the secret in CLI output or
logs.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from pc_agent.llm.client import LLMClient, LLMError
from pc_agent.llm.config import LLMConfig, sanitize_secret

ClientFactory = Callable[[LLMConfig], Any]


def _default_client_factory(config: LLMConfig) -> Any:
    """Build a real openai.OpenAI client. Imported lazily so tests that
    inject `client_factory=` never load the network stack."""
    try:
        from openai import OpenAI  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover — openai is a declared dep
        raise LLMError(
            "openai package not installed; add it to your environment to use "
            "OpenAICompatibleLLMClient."
        ) from exc
    return OpenAI(
        base_url=config.base_url,
        api_key=config.api_key,
        timeout=config.timeout_seconds,
    )


class OpenAICompatibleLLMClient(LLMClient):
    """Concrete LLMClient backed by an OpenAI-compatible Chat API."""

    def __init__(
        self,
        config: LLMConfig,
        *,
        client_factory: ClientFactory | None = None,
    ) -> None:
        self._config = config
        factory = client_factory if client_factory is not None else _default_client_factory
        try:
            self._client = factory(config)
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise LLMError(
                f"failed to construct LLM client: {sanitize_secret(str(exc), config.api_key)}"
            ) from None

    @property
    def provider_name(self) -> str:
        return "openai-compatible"

    # -- text ----------------------------------------------------------

    def generate_text(self, prompt: str) -> str:
        try:
            response = self._client.chat.completions.create(
                model=self._config.model,
                messages=[{"role": "user", "content": prompt}],
                timeout=self._config.timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001
            raise LLMError(
                f"LLM generate_text failed: {sanitize_secret(str(exc), self._config.api_key)}"
            ) from None

        text = _first_message_content(response)
        if not text or not text.strip():
            raise LLMError("LLM returned empty content")
        return text

    # -- json ----------------------------------------------------------

    def generate_json(
        self, prompt: str, schema_name: str | None = None
    ) -> dict:
        # Nudge the model toward valid JSON without imposing structured-output
        # constraints — those are vendor-specific and out of MVP scope.
        json_prompt = (
            f"{prompt}\n\n"
            "Reply with a single JSON object only. No prose, no code fences."
        )
        text = self.generate_text(json_prompt)
        try:
            return _extract_json(text)
        except ValueError as exc:
            # Sanitise just in case the model echoed the key back (shouldn't,
            # but we treat unknown content as potentially leaking).
            safe_excerpt = sanitize_secret(text[:200], self._config.api_key)
            raise LLMError(
                f"LLM did not return valid JSON: {exc}; head={safe_excerpt!r}"
            ) from None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _first_message_content(response: Any) -> str:
    """Pull `choices[0].message.content` from an OpenAI-style response object,
    defending against ducks that don't quite match (some local servers omit
    fields or wrap them differently)."""
    choices = getattr(response, "choices", None)
    if not choices:
        return ""
    first = choices[0]
    message = getattr(first, "message", None)
    if message is None:
        return ""
    content = getattr(message, "content", None)
    return content or ""


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


def _extract_json(text: str) -> dict:
    """Permissive JSON extraction: try the whole string first, then strip
    common code-fence wrappers, then look for the first `{...}` block."""
    text = text.strip()
    if not text:
        raise ValueError("empty response")

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None

    if parsed is None:
        m = _JSON_FENCE_RE.search(text)
        if m:
            try:
                parsed = json.loads(m.group(1))
            except json.JSONDecodeError:
                parsed = None

    if parsed is None:
        # Last resort: find the outermost { ... } substring.
        first = text.find("{")
        last = text.rfind("}")
        if first != -1 and last != -1 and last > first:
            snippet = text[first : last + 1]
            try:
                parsed = json.loads(snippet)
            except json.JSONDecodeError:
                parsed = None

    if not isinstance(parsed, dict):
        raise ValueError("response was not a JSON object")
    return parsed


__all__ = ["OpenAICompatibleLLMClient"]
