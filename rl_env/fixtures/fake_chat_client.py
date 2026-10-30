"""Deterministic stub matching the real shared.ai_client provider
shape (chat_completion(model, messages, **kwargs) -> str), so tests
never make a real API call. Records every call it receives so tests
can assert a chunk that should have been vetted out never reached it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field


@dataclass
class FakeChatClient:
    # Queue of canned responses, returned in order; if exhausted, the
    # last response repeats (handy for judge-style fixed-verdict tests).
    responses: list[str] = field(default_factory=list)
    calls: list[dict] = field(default_factory=list)

    def chat_completion(self, model: str, messages: list[dict[str, str]], **kwargs) -> str:
        self.calls.append({"model": model, "messages": messages, "kwargs": kwargs})
        if not self.responses:
            raise AssertionError("FakeChatClient.chat_completion called with no queued responses")
        if len(self.responses) == 1:
            return self.responses[0]
        return self.responses.pop(0)

    @property
    def call_count(self) -> int:
        return len(self.calls)


def qa_response(question: str, answer: str) -> str:
    return json.dumps({"question": question, "answer": answer})
