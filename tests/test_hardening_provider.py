"""Provider boundary checks are UNIT evidence, never a claimed real provider success."""

import json
import subprocess

import pytest

from apps.api.services import claude_client
from apps.api.services.ai_provider import ClaudeProvider, ProviderError
from tests.claude_fake import FakeClaude, reply


def test_claude_request_and_bare_json(monkeypatch):
    fake = FakeClaude(reply('```json\n{"a": 1}\n```')).install(monkeypatch)
    response = ClaudeProvider().call("system", "user")
    sent = fake.sent[0]
    arguments = sent["arguments"]
    assert sent["prompt"] == "user" and sent["timeout"] == 120
    assert arguments[arguments.index("--system-prompt") + 1] == "system"
    # No tools, no settings, hooks or connectors of the owner's own Claude Code.
    assert arguments[arguments.index("--tools") + 1] == ""
    assert arguments[arguments.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" in arguments and "--allowedTools" not in arguments
    assert response.raw_text == '{"a": 1}' and response.input_tokens == 120


@pytest.mark.parametrize("changes", [{"subtype": "error_max_turns"}, {"stop_reason": "refusal"}])
def test_unfinished_answers_are_rejected(changes, monkeypatch):
    FakeClaude(reply("{}", **changes)).install(monkeypatch)
    with pytest.raises(ProviderError, match="did not finish"):
        ClaudeProvider().call("system", "user")


@pytest.mark.parametrize("output", ["", "not json", "[]", '{"type": "system"}'])
def test_cut_off_output_is_rejected(output, monkeypatch):
    FakeClaude(output).install(monkeypatch)
    with pytest.raises(ProviderError, match="did not finish"):
        ClaudeProvider().call("system", "user")


def test_answer_without_json_is_rejected(monkeypatch):
    FakeClaude(reply("no json")).install(monkeypatch)
    with pytest.raises(ProviderError, match="Malformed"):
        ClaudeProvider().call("system", "user")


@pytest.mark.parametrize(
    "message,error",
    [
        ("Failed to authenticate: secret detail", "sign-in has ended"),
        ("You've hit your session limit, secret detail", "limit is reached"),
        ("secret detail", "unavailable"),
    ],
)
def test_provider_failures_are_safe(message, error, monkeypatch):
    # A failed run still says subtype "success"; only is_error tells.
    FakeClaude(reply(message, is_error=True)).install(monkeypatch)
    with pytest.raises(ProviderError, match=error) as caught:
        ClaudeProvider().call("system", "user")
    assert "secret detail" not in str(caught.value)


def test_slow_answers_stop(monkeypatch):
    FakeClaude(subprocess.TimeoutExpired("claude", 1)).install(monkeypatch)
    with pytest.raises(ProviderError, match="too long"):
        ClaudeProvider().call("system", "user")


@pytest.mark.parametrize(
    "status,connected",
    [
        ({"loggedIn": True, "authMethod": "claude.ai"}, True),
        ({"loggedIn": True, "authMethod": "api_key"}, False),
        ({"loggedIn": True, "authMethod": "oauth_token"}, False),
        ({"loggedIn": False, "authMethod": "none"}, False),
    ],
)
def test_only_a_claude_plan_counts_as_connected(status, connected, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setitem(claude_client._status, "until", 0.0)
    monkeypatch.setattr(claude_client, "_execute", lambda *a: json.dumps(status))
    assert claude_client.ready() is connected
    monkeypatch.setitem(claude_client._status, "until", 0.0)


def test_api_keys_are_never_passed_on(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK"):
        monkeypatch.setenv(name, "synthetic")
    assert "synthetic" not in claude_client._environment().values()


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
