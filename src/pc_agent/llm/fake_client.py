"""Offline FakeLLMClient.

Returns canned text or JSON without any network access — designed for
unit tests and CLI dry runs. Configure via the constructor:

    fake = FakeLLMClient(canned_json={"budget_twd": 50000, "usage": "gaming"})
    fake.generate_json("…")  →  the canned dict

Per-prompt mappings are also supported for tests that need multiple
distinct responses in a single run.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pc_agent.llm.client import LLMClient, LLMError


class FakeLLMClient(LLMClient):
    def __init__(
        self,
        *,
        canned_text: str = "",
        canned_json: Mapping[str, Any] | None = None,
        text_by_prompt: Mapping[str, str] | None = None,
        json_by_prompt: Mapping[str, Mapping[str, Any]] | None = None,
        name: str = "fake",
    ) -> None:
        self._text = canned_text
        self._json: dict[str, Any] = dict(canned_json or {})
        self._text_by_prompt: dict[str, str] = dict(text_by_prompt or {})
        self._json_by_prompt: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in (json_by_prompt or {}).items()
        }
        self._name = name

        # For test assertions on how the client was driven.
        self.calls: list[tuple[str, str, str | None]] = []  # (mode, prompt, schema_name)

    @property
    def provider_name(self) -> str:
        return self._name

    def generate_text(self, prompt: str) -> str:
        self.calls.append(("text", prompt, None))
        return self._text_by_prompt.get(prompt, self._text)

    def generate_json(self, prompt: str, schema_name: str | None = None) -> dict:
        self.calls.append(("json", prompt, schema_name))
        if prompt in self._json_by_prompt:
            return dict(self._json_by_prompt[prompt])
        if self._json:
            return dict(self._json)
        raise LLMError(
            "FakeLLMClient has no canned JSON response configured "
            "(set canned_json= or json_by_prompt= in the constructor)."
        )
