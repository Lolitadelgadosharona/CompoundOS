"""The one place CompoundOS connects to Claude. Used for every AI review and decision.

It runs the Claude Code program on this computer, signed in with the Owner's own Claude
plan. The paid API is never used: API keys are not passed on, and any sign-in other than
a Claude plan is refused.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

MODEL = "opus"  # the newest Opus the installed Claude Code knows
KEPT = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR")
PLACES = ("/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local/bin"))
STATUS_SECONDS = 60

NOT_CONNECTED = "Claude is not connected yet."
UNFINISHED = "Claude did not finish the review. Nothing was approved."

_status = {"until": 0.0}
# One at a time, so opening several stocks does not use up the plan's limit at once.
_one = threading.Lock()


class ClaudeUnavailable(ValueError):
    """Message is safe to show to the Owner."""


@dataclass
class Answer:
    text: str
    data: dict | None
    model: str
    input_tokens: int
    output_tokens: int
    pages: dict = field(default_factory=dict)  # address -> title, as the search returned it


def _path():
    return os.pathsep.join([*PLACES, "/usr/bin", "/bin", "/usr/sbin", "/sbin"])


def _environment():
    """Nothing but the basics. API keys and other sign-ins stay behind."""
    kept = {k: os.environ[k] for k in KEPT if k in os.environ}
    # Points the paid Console sign-in of the `ant` tool at a folder that does not exist.
    unused = str(Path(tempfile.gettempdir()) / "compoundos-no-console-sign-in")
    return {**kept, "PATH": _path(), "ANTHROPIC_CONFIG_DIR": unused}


def _execute(arguments, prompt="", timeout=20):
    """Run Claude Code away from any project folder and return what it printed."""
    program = shutil.which("claude", path=_path())
    if not program:
        raise ClaudeUnavailable(NOT_CONNECTED)
    with tempfile.TemporaryDirectory(prefix="compoundos-claude-") as folder:
        return subprocess.run(
            [program, *arguments],
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=folder,
            env=_environment(),
        ).stdout


def ready():
    """True only while Claude Code is signed in with a Claude plan."""
    if os.getenv("ENVIRONMENT", "").lower() == "test":
        return False
    if time.monotonic() < _status["until"]:
        return True
    try:
        found = json.loads(_execute(["auth", "status"]))
    except (ValueError, OSError, subprocess.SubprocessError):
        return False
    if not (found.get("loggedIn") and found.get("authMethod") == "claude.ai"):
        return False
    _status["until"] = time.monotonic() + STATUS_SECONDS
    return True


def _pages(value, found):
    """Every page listed anywhere in a search result."""
    if isinstance(value, dict):
        url = value.get("url")
        if isinstance(url, str) and url.startswith("https://"):
            found[url] = str(value.get("title") or url)
        for part in value.values():
            _pages(part, found)
    elif isinstance(value, list):
        for part in value:
            _pages(part, found)
    elif isinstance(value, str) and "Links: [" in value:
        start = value.index("Links: [") + len("Links: ")
        try:
            _pages(json.JSONDecoder().raw_decode(value[start:])[0], found)
        except ValueError:
            pass


def _events(output):
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def _refused(reason, message):
    """A plain reason. Claude Code's own message is never shown."""
    message = message.lower()
    if reason == "authentication_failed" or "authenticat" in message or "/login" in message:
        _status["until"] = 0.0
        return ClaudeUnavailable("Your Claude sign-in has ended. Sign in again.")
    if reason in {"rate_limit", "billing_error"} or "limit" in message:
        return ClaudeUnavailable("Your Claude plan's limit is reached. Try again later.")
    return ClaudeUnavailable("Claude is unavailable now. Try later.")


def read(output):
    """Turn Claude Code's event stream into one answer, or raise."""
    result, model, reason, pages = None, "", None, {}
    for event in _events(output):
        if event.get("type") == "assistant":
            reason = event.get("error") or reason
            model = event.get("message", {}).get("model") or model
        elif event.get("type") == "user":
            _pages(event, pages)
        elif event.get("type") == "result":
            result = event
    if result is None:
        raise ClaudeUnavailable(UNFINISHED)
    if result.get("is_error"):
        raise _refused(reason, str(result.get("result") or ""))
    if result.get("subtype") != "success" or result.get("stop_reason") == "refusal":
        raise ClaudeUnavailable(UNFINISHED)
    usage = result.get("usage") or {}
    return Answer(
        text=str(result.get("result") or ""),
        data=result.get("structured_output"),
        model=model,
        input_tokens=sum(
            usage.get(k) or 0
            for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        ),
        output_tokens=usage.get("output_tokens") or 0,
        pages=pages,
    )


def ask(system, prompt, *, schema=None, search=False, timeout=600):
    """One complete answer. Claude can search the web if told to, and do nothing else."""
    if not ready():
        raise ClaudeUnavailable(NOT_CONNECTED)
    # Data goes through standard input: other programs can see a command's arguments.
    arguments = [
        "-p", "--model", MODEL, "--effort", "medium", "--system-prompt", system,
        "--tools", "WebSearch" if search else "", "--strict-mcp-config",
        "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
        "--output-format", "stream-json", "--verbose",
    ]  # fmt: skip
    if search:
        arguments += ["--allowedTools", "WebSearch"]
    if schema:
        arguments += ["--json-schema", json.dumps(schema)]
    try:
        with _one:
            output = _execute(arguments, prompt, timeout)
    except subprocess.TimeoutExpired:
        raise ClaudeUnavailable("Claude took too long. Try again.") from None
    except OSError:
        raise ClaudeUnavailable(NOT_CONNECTED) from None
    answer = read(output)
    if schema and not isinstance(answer.data, dict):
        raise ClaudeUnavailable(UNFINISHED)
    return answer
