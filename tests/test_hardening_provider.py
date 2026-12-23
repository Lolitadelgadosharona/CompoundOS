"""Provider boundary checks are UNIT evidence, never a claimed real provider success."""

import anthropic
import httpx
import pytest

from apps.api.services import claude_client
from apps.api.services.ai_provider import ClaudeProvider, ProviderError
from tests.claude_fake import FakeClaude, reply


def test_claude_payload_and_bare_json():
    fake = FakeClaude(reply('```json\n{"a": 1}\n```'))
    response = ClaudeProvider(fake).call("system", "user")
    sent = fake.sent[0]
    assert sent["model"] == "claude-opus-5-6" and sent["system"] == "system"
    assert sent["fallbacks"] == "default" and sent["timeout"] == 120
    assert "temperature" not in sent
    assert response.raw_text == '{"a": 1}' and response.input_tokens == 100


@pytest.mark.parametrize("stop", ["max_tokens", "refusal", "schema_enforcement_failed"])
def test_unfinished_answers_are_rejected(stop):
    with pytest.raises(ProviderError):
        ClaudeProvider(FakeClaude(reply("{}", stop=stop))).call("system", "user")


def test_answer_without_json_is_rejected():
    with pytest.raises(ProviderError, match="Malformed"):
        ClaudeProvider(FakeClaude(reply("no json"))).call("system", "user")


@pytest.mark.parametrize(
    "status,error", [(401, "sign-in"), (429, "busy"), (400, "rejected"), (529, "unavailable")]
)
def test_provider_failures_are_safe(status, error):
    """The real SDK turns the HTTP answer into its own error; no request leaves this test."""

    def answer(_):
        return httpx.Response(status, json={"error": {"message": "secret detail"}})

    real = anthropic.Anthropic(
        api_key="synthetic-test-only",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx.MockTransport(answer)),
    )
    with pytest.raises(ProviderError, match=error) as caught:
        ClaudeProvider(real).call("system", "user")
    assert "secret detail" not in str(caught.value)


def test_tests_never_connect_to_claude():
    assert claude_client.ready() is False


@pytest.mark.parametrize(
    "field",
    [
        "supporting_arguments",
        "risks",
        "policy_alignment",
        "long_term_compounding",
        "index_passive_investing",
        "macroeconomic_context",
        "risk_capital_preservation",
        "devils_advocate",
        "policy_alignment_role",
        "synthesis_chair",
    ],
)
def test_incomplete_structured_committee_cannot_validate(field):
    from apps.api.services.provider_output_validator import validate_provider_output
    from tests.test_committee_provider import _valid_report

    report = _valid_report()
    if field in report["sections"]:
        report["sections"][field] = {}
    else:
        report[field] = " " if field == "policy_alignment" else []
    assert not validate_provider_output(report, set()).passed
