"""A stand-in for the Claude Code program. Synthetic answers only; nothing is started."""

import json


def reply(text="", data=None, pages=(), model="claude-opus-test", **result):
    """What Claude Code prints for one answer."""
    found = [{"tool_use_id": "t", "content": [{"url": u, "title": t} for u, t in pages]}]
    events = [
        {"type": "system", "subtype": "init"},
        {"type": "user", "tool_use_result": {"query": "q", "results": found}},
        {"type": "assistant", "message": {"model": model}},
        {
            "type": "result", "subtype": "success", "is_error": False, "stop_reason": "end_turn",
            "result": text, "structured_output": data,
            "usage": {"input_tokens": 100, "cache_read_input_tokens": 20, "output_tokens": 50},
            **result,
        },
    ]  # fmt: skip
    return "\n".join(json.dumps(e) for e in events)


class FakeClaude:
    """Install with `FakeClaude(reply(...)).install(monkeypatch)`."""

    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []

    def install(self, monkeypatch):
        from apps.api.services import claude_client

        monkeypatch.setattr(claude_client, "ready", lambda: True)
        monkeypatch.setattr(claude_client, "_execute", self.execute)
        return self

    def execute(self, arguments, prompt="", timeout=20):
        self.sent.append({"arguments": arguments, "prompt": prompt, "timeout": timeout})
        answer = self.replies.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
