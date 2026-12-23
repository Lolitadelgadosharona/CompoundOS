"""Sprint 006 Slice B — AI Model Provider abstraction.

Every real AI review goes to Claude, as the Owner requires.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

from apps.api.services import claude_client

# ═══════════════════════════════════════════════════════════════════════════
# Data types
# ═══════════════════════════════════════════════════════════════════════════


@dataclass
class ProviderResponse:
    """Normalized provider response."""

    raw_text: str
    parsed_json: Optional[dict[str, Any]] = None
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    duration_ms: int = 0


@dataclass
class ProviderConfig:
    """Configuration for a provider call."""

    model: str = claude_client.MODEL
    temperature: float = 0.0
    max_output_tokens: int = 8000
    timeout_seconds: int = 120
    extra_params: dict[str, Any] = field(default_factory=dict)


class ProviderError(Exception):
    """Raised when a provider call fails."""

    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class ProviderTimeoutError(ProviderError):
    """Raised on connection timeout."""

    def __init__(self, message: str = "Provider connection timed out."):
        super().__init__(message, retryable=True)


class ProviderRateLimitError(ProviderError):
    """Raised on HTTP 429."""

    def __init__(self, message: str = "Provider rate limit exceeded."):
        super().__init__(message, retryable=True)


class ProviderServerError(ProviderError):
    """Raised on transient 5xx."""

    def __init__(self, message: str = "Provider server error."):
        super().__init__(message, retryable=True)


# ═══════════════════════════════════════════════════════════════════════════
# Abstract provider interface
# ═══════════════════════════════════════════════════════════════════════════


class AIModelProvider(ABC):
    """Abstract interface for LLM providers.

    Claude is the only real provider; FakeProvider is for tests.
    """

    @abstractmethod
    def call(
        self,
        system_prompt: str,
        user_prompt: str,
        config: Optional[ProviderConfig] = None,
    ) -> ProviderResponse:
        """Make a single structured call to the provider.

        Args:
            system_prompt: System-level instructions (role definitions, output schema)
            user_prompt: User-level content (evidence packet + proposal)
            config: Optional provider configuration

        Returns:
            ProviderResponse with raw_text and metadata

        Raises:
            ProviderTimeoutError: Connection timeout (retryable)
            ProviderRateLimitError: HTTP 429 (retryable)
            ProviderServerError: Transient 5xx (retryable)
            ProviderError: Non-retryable failure (4xx, auth, schema, etc.)
        """
        ...

    @property
    @abstractmethod
    def provider_name(self) -> str: ...


# ═══════════════════════════════════════════════════════════════════════════
# Claude adapter
# ═══════════════════════════════════════════════════════════════════════════


class ClaudeProvider(AIModelProvider):
    """Claude through the official SDK. The only real provider."""

    def __init__(self, client=None):
        self._client = client

    @property
    def provider_name(self) -> str:
        return "claude"

    def call(
        self,
        system_prompt: str,
        user_prompt: str,
        config: Optional[ProviderConfig] = None,
    ) -> ProviderResponse:
        cfg = config or ProviderConfig()
        start = time.monotonic()
        try:
            message = claude_client.send(
                self._client or claude_client.client(),
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
                max_tokens=cfg.max_output_tokens,
                timeout=cfg.timeout_seconds,
                output_config={"effort": "medium"},
            )
            raw_text = claude_client.final_text(message)
        except claude_client.ClaudeUnavailable as exc:
            raise ProviderError(str(exc), retryable=False) from exc
        # The prompt asks for bare JSON; drop a Markdown fence or a sentence around it.
        first, last = raw_text.find("{"), raw_text.rfind("}")
        if first < 0 or last < first:
            raise ProviderError("Malformed provider response", retryable=False)
        return ProviderResponse(
            raw_text=raw_text[first : last + 1],
            input_tokens=message.usage.input_tokens,
            output_tokens=message.usage.output_tokens,
            model=message.model,
            duration_ms=int((time.monotonic() - start) * 1000),
        )


# ═══════════════════════════════════════════════════════════════════════════
# Fake provider for deterministic testing
# ═══════════════════════════════════════════════════════════════════════════


class FakeProvider(AIModelProvider):
    """Deterministic fake provider for testing.

    Returns a pre-configured response.  Never calls an external API.
    """

    def __init__(
        self,
        response_text: str = "",
        response_json: Optional[dict[str, Any]] = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        raise_error: Optional[Exception] = None,
    ):
        self._response_text = response_text
        self._response_json = response_json
        self._input_tokens = input_tokens
        self._output_tokens = output_tokens
        self._raise_error = raise_error

    @property
    def provider_name(self) -> str:
        return "fake"

    def call(
        self,
        system_prompt: str,
        user_prompt: str,
        config: Optional[ProviderConfig] = None,
    ) -> ProviderResponse:
        if self._raise_error:
            raise self._raise_error
        return ProviderResponse(
            raw_text=self._response_text,
            parsed_json=self._response_json,
            input_tokens=self._input_tokens,
            output_tokens=self._output_tokens,
            model="fake-model",
            duration_ms=1,
        )
