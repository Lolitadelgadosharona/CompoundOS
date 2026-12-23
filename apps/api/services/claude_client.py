"""The one place CompoundOS connects to Claude. Used for every AI review and decision."""

from __future__ import annotations

import os
from decimal import Decimal

from apps.api.services.credential_manager import CredentialError, get_api_key

MODEL = "claude-opus-5-6"
BETAS = ["server-side-fallback-2026-07-01"]
SEARCH_USD = Decimal("0.01")
# USD per million tokens, input and output. A declined request can be answered by an
# older Claude model, which costs more, so unknown models use the higher price.
RATES = {MODEL: (Decimal(4), Decimal(20))}
OTHER_RATES = (Decimal(5), Decimal(25))


class ClaudeUnavailable(ValueError):
    """Message is safe to show to the Owner."""


def client():
    """Key from the macOS Keychain, or whatever sign-in the Anthropic SDK finds itself."""
    if os.getenv("ENVIRONMENT", "").lower() == "test":
        raise ClaudeUnavailable("Claude is not connected yet.")
    import anthropic

    try:
        key = get_api_key("anthropic")
    except CredentialError:
        key = None
    try:
        found = anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
    except anthropic.AnthropicError:
        raise ClaudeUnavailable("Claude is not connected yet.") from None
    if not (found.api_key or found.auth_token or found.credentials):
        raise ClaudeUnavailable("Claude is not connected yet.")
    return found


def ready():
    try:
        client().close()
        return True
    except ClaudeUnavailable:
        return False


def cost(model, input_tokens, output_tokens, searches=0):
    rate_in, rate_out = RATES.get(model, OTHER_RATES)
    return (input_tokens * rate_in + output_tokens * rate_out) / 1_000_000 + searches * SEARCH_USD


def send(found, *, system, messages, max_tokens, **options):
    """One complete Claude message. Raises ClaudeUnavailable with a plain reason."""
    import anthropic

    try:
        with found.beta.messages.stream(
            model=MODEL,
            max_tokens=max_tokens,
            system=system,
            messages=messages,
            thinking={"type": "adaptive"},
            betas=BETAS,
            fallbacks="default",
            **options,
        ) as stream:
            return stream.get_final_message()
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        raise ClaudeUnavailable("Claude did not accept the sign-in or API key.") from None
    except anthropic.RateLimitError:
        raise ClaudeUnavailable("Claude is busy or your limit is reached. Try later.") from None
    except anthropic.BadRequestError as exc:
        if "credit balance" in str(exc):
            raise ClaudeUnavailable("Your Claude API account has no credit left.") from None
        raise ClaudeUnavailable("Claude rejected the request.") from None
    except anthropic.APIStatusError:
        raise ClaudeUnavailable("Claude is unavailable now. Try later.") from None
    except anthropic.APIConnectionError:
        raise ClaudeUnavailable("Claude could not be reached. Try again later.") from None


def final_text(message):
    """The last text block. Anything but a normal ending is unusable."""
    if message.stop_reason != "end_turn":
        raise ClaudeUnavailable("Claude did not finish the review. Nothing was approved.")
    texts = [b.text for b in message.content if b.type == "text" and b.text.strip()]
    if not texts:
        raise ClaudeUnavailable("Claude did not finish the review. Nothing was approved.")
    return texts[-1]
