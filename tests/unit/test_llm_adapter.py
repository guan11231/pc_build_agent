"""Unit tests for the OpenAI-compatible LLM adapter.

All tests inject a fake client factory — no real network calls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

import pc_agent.llm as llm_pkg
from pc_agent.llm import (
    ENV_API_KEY,
    ENV_BASE_URL,
    ENV_MODEL,
    ENV_TIMEOUT_SECONDS,
    LLMConfig,
    LLMConfigError,
    LLMError,
    OpenAICompatibleLLMClient,
    sanitize_secret,
)


# ---------------------------------------------------------------------------
# Fake OpenAI client (duck-typed, never touches the network)
# ---------------------------------------------------------------------------

@dataclass
class _FakeMessage:
    content: str


@dataclass
class _FakeChoice:
    message: _FakeMessage


@dataclass
class _FakeResponse:
    choices: list[_FakeChoice]


class _FakeCompletions:
    def __init__(
        self,
        *,
        text: str = "",
        raise_exc: Exception | None = None,
    ) -> None:
        self.text = text
        self.raise_exc = raise_exc
        self.calls: list[dict] = []

    def create(self, *, model: str, messages: list[dict], timeout: float | None = None, **kw):
        self.calls.append({"model": model, "messages": messages, "timeout": timeout})
        if self.raise_exc is not None:
            raise self.raise_exc
        return _FakeResponse(choices=[_FakeChoice(message=_FakeMessage(content=self.text))])


@dataclass
class _FakeChat:
    completions: _FakeCompletions


@dataclass
class FakeOpenAIClient:
    text: str = ""
    raise_exc: Exception | None = None
    chat: _FakeChat = field(init=False)

    def __post_init__(self) -> None:
        self.chat = _FakeChat(completions=_FakeCompletions(text=self.text, raise_exc=self.raise_exc))


def _factory(text: str = "", raise_exc: Exception | None = None):
    """Return a client_factory callable that always yields a FakeOpenAIClient."""
    def make(config: LLMConfig) -> Any:
        return FakeOpenAIClient(text=text, raise_exc=raise_exc)
    return make


def _cfg(api_key: str = "test-key-123") -> LLMConfig:
    return LLMConfig(
        base_url="http://localhost:8000/v1",
        model="pc-builder-llm",
        api_key=api_key,
        timeout_seconds=15.0,
    )


# ---------------------------------------------------------------------------
# 1. LLMConfig.from_env reads all four env vars
# ---------------------------------------------------------------------------

def test_llm_config_from_env_reads_all_four_variables():
    env = {
        ENV_BASE_URL: "http://localhost:8000/v1",
        ENV_MODEL: "pc-builder-llm",
        ENV_API_KEY: "secret",
        ENV_TIMEOUT_SECONDS: "12.5",
    }
    cfg = LLMConfig.from_env(env=env)
    assert cfg.base_url == "http://localhost:8000/v1"
    assert cfg.model == "pc-builder-llm"
    assert cfg.api_key == "secret"
    assert cfg.timeout_seconds == 12.5


def test_llm_config_uses_default_timeout_when_unset():
    env = {
        ENV_BASE_URL: "http://localhost:8000/v1",
        ENV_MODEL: "m",
        ENV_API_KEY: "k",
    }
    cfg = LLMConfig.from_env(env=env)
    assert cfg.timeout_seconds == 30.0


# ---------------------------------------------------------------------------
# 2. Missing env → clear, non-leaky LLMConfigError
# ---------------------------------------------------------------------------

def test_llm_config_missing_env_raises_clear_error_with_names_only():
    with pytest.raises(LLMConfigError) as exc:
        LLMConfig.from_env(env={})
    msg = str(exc.value)
    assert ENV_BASE_URL in msg
    assert ENV_MODEL in msg
    assert ENV_API_KEY in msg


def test_llm_config_invalid_timeout_raises_clear_error():
    with pytest.raises(LLMConfigError):
        LLMConfig.from_env(env={
            ENV_BASE_URL: "u", ENV_MODEL: "m", ENV_API_KEY: "k",
            ENV_TIMEOUT_SECONDS: "not-a-number",
        })
    with pytest.raises(LLMConfigError):
        LLMConfig.from_env(env={
            ENV_BASE_URL: "u", ENV_MODEL: "m", ENV_API_KEY: "k",
            ENV_TIMEOUT_SECONDS: "0",
        })


# ---------------------------------------------------------------------------
# 3. API key never appears in error messages or repr
# ---------------------------------------------------------------------------

def test_api_key_is_not_in_repr():
    cfg = _cfg(api_key="super-secret-1234567890")
    assert "super-secret" not in repr(cfg)
    assert "<redacted>" in repr(cfg)


def test_sanitize_secret_replaces_key():
    assert sanitize_secret("something something super-secret-1234567890 happened", "super-secret-1234567890") == \
        "something something [REDACTED] happened"
    # Empty secret is a no-op.
    assert sanitize_secret("anything", "") == "anything"


def test_generate_text_error_does_not_leak_api_key():
    secret = "DO-NOT-LEAK-12345"
    cfg = _cfg(api_key=secret)
    # Underlying client raises an error whose message includes the key —
    # a worst-case for some real SDKs.
    boom = RuntimeError(f"auth failed for key={secret}")
    client = OpenAICompatibleLLMClient(cfg, client_factory=_factory(raise_exc=boom))
    with pytest.raises(LLMError) as exc:
        client.generate_text("hi")
    assert secret not in str(exc.value)
    assert "[REDACTED]" in str(exc.value)


# ---------------------------------------------------------------------------
# 4. generate_text works via injected fake client
# ---------------------------------------------------------------------------

def test_generate_text_returns_first_choice_content():
    cfg = _cfg()
    client = OpenAICompatibleLLMClient(cfg, client_factory=_factory(text="hello world"))
    assert client.generate_text("ping") == "hello world"


def test_generate_text_empty_response_raises_llmerror():
    cfg = _cfg()
    client = OpenAICompatibleLLMClient(cfg, client_factory=_factory(text=""))
    with pytest.raises(LLMError):
        client.generate_text("ping")


def test_generate_text_passes_model_and_prompt_through():
    cfg = _cfg()
    fake = _factory(text="ok")
    client = OpenAICompatibleLLMClient(cfg, client_factory=fake)
    client.generate_text("specific-prompt-marker")
    calls = client._client.chat.completions.calls  # type: ignore[attr-defined]
    assert calls[0]["model"] == "pc-builder-llm"
    assert calls[0]["messages"][0]["content"] == "specific-prompt-marker"


# ---------------------------------------------------------------------------
# 5. generate_json parses valid JSON
# ---------------------------------------------------------------------------

def test_generate_json_parses_plain_json_object():
    cfg = _cfg()
    client = OpenAICompatibleLLMClient(cfg, client_factory=_factory(text='{"a": 1, "b": "x"}'))
    assert client.generate_json("ask") == {"a": 1, "b": "x"}


def test_generate_json_strips_code_fences():
    text = """```json
{"key": "value"}
```"""
    client = OpenAICompatibleLLMClient(_cfg(), client_factory=_factory(text=text))
    assert client.generate_json("ask") == {"key": "value"}


def test_generate_json_finds_object_inside_prose():
    text = "Sure, here is the JSON: {\"foo\": 42} hope it helps."
    client = OpenAICompatibleLLMClient(_cfg(), client_factory=_factory(text=text))
    assert client.generate_json("ask") == {"foo": 42}


# ---------------------------------------------------------------------------
# 6. generate_json raises LLMError on garbage
# ---------------------------------------------------------------------------

def test_generate_json_invalid_response_raises_llmerror():
    client = OpenAICompatibleLLMClient(_cfg(), client_factory=_factory(text="not json at all"))
    with pytest.raises(LLMError):
        client.generate_json("ask")


def test_generate_json_non_object_response_raises_llmerror():
    client = OpenAICompatibleLLMClient(_cfg(), client_factory=_factory(text="[1, 2, 3]"))
    with pytest.raises(LLMError):
        client.generate_json("ask")


def test_generate_json_excerpt_in_error_is_sanitized():
    secret = "PLEASE-DO-NOT-LEAK-A1B2"
    cfg = _cfg(api_key=secret)
    # Underlying response (improbably) echoes the key as plain text.
    client = OpenAICompatibleLLMClient(cfg, client_factory=_factory(text=f"junk {secret} more junk"))
    with pytest.raises(LLMError) as exc:
        client.generate_json("ask")
    assert secret not in str(exc.value)


# ---------------------------------------------------------------------------
# Provider name
# ---------------------------------------------------------------------------

def test_provider_name():
    client = OpenAICompatibleLLMClient(_cfg(), client_factory=_factory(text="ok"))
    assert client.provider_name == "openai-compatible"


# ---------------------------------------------------------------------------
# Import hygiene
# ---------------------------------------------------------------------------

def test_llm_package_has_no_forbidden_imports():
    forbidden = (
        "pc_agent.crawler",
        "pc_agent.parser",
        "pc_agent.forum_pipeline",
        "pc_agent.background",
        "hermes",
    )
    pkg_dir = Path(llm_pkg.__file__).parent
    offenders: list[str] = []
    for f in pkg_dir.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        for needle in forbidden:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports forbidden {needle!r}")
    assert not offenders, offenders
