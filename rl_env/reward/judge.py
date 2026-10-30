"""LLM-judge scoring for free-text answers that the deterministic
exact/F1 match in scoring.py can't grade fairly (e.g. a correct
answer phrased very differently from the gold text). Same injected-
chat-client pattern as task_builder.qa_generation -- never imports
shared.ai_client directly, never called by the core reward gate
(reward.trl_adapter uses scoring.score_answer only); this is the
proposal's "or an LLM judge for free text" fallback, for later task
types (cross-file links, navigation) that need it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol

_JUDGE_PROMPT = """You are grading whether a RESPONSE correctly answers a QUESTION, given the GOLD answer.

QUESTION: {question}
GOLD ANSWER: {gold_answer}
RESPONSE: {response}

Output ONLY a JSON object: {{"correct": true|false, "rationale": "<one sentence>"}}. \
No prose, no markdown fences."""


class ChatClient(Protocol):
    def chat_completion(self, model: str, messages: list[dict[str, str]], **kwargs: Any) -> str: ...


@dataclass
class JudgeVerdict:
    correct: bool
    rationale: str


def _strip_fence(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        if t.endswith("```"):
            t = t[: t.rfind("```")]
    return t.strip()


class JudgeParseError(ValueError):
    pass


def judge_answer(
    question: str,
    gold_answer: str,
    response: str,
    chat_client: ChatClient,
    model: str,
) -> JudgeVerdict:
    raw = chat_client.chat_completion(
        model=model,
        messages=[
            {
                "role": "user",
                "content": _JUDGE_PROMPT.format(question=question, gold_answer=gold_answer, response=response),
            }
        ],
    )
    try:
        data = json.loads(_strip_fence(raw))
    except json.JSONDecodeError as exc:
        raise JudgeParseError(f"judge did not return valid JSON: {raw!r}") from exc

    if not isinstance(data, dict) or "correct" not in data:
        raise JudgeParseError(f"judge response missing 'correct' field: {data!r}")

    return JudgeVerdict(correct=bool(data["correct"]), rationale=str(data.get("rationale", "")))
