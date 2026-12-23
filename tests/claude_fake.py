"""A stand-in for the Anthropic client. Synthetic answers only; nothing is sent."""

from contextlib import contextmanager
from types import SimpleNamespace as Obj


def reply(text, stop="end_turn", pages=(), searches=0, container=None):
    content = [
        Obj(
            type="web_search_tool_result",
            content=[Obj(type="web_search_result", url=u, title=t) for u, t in pages],
        ),
        Obj(type="text", text=text),
    ]
    return Obj(
        content=content,
        stop_reason=stop,
        model="claude-opus-5-6",
        container=container and Obj(id=container),
        usage=Obj(
            input_tokens=100,
            output_tokens=50,
            server_tool_use=Obj(web_search_requests=searches),
        ),
    )


class FakeClaude:
    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []
        self.beta = Obj(messages=Obj(stream=self.stream))

    @contextmanager
    def stream(self, **request):
        # The caller goes on adding to the same list of messages.
        self.sent.append({**request, "messages": list(request["messages"])})
        yield Obj(get_final_message=lambda: self.replies.pop(0))
