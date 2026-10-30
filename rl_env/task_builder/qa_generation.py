"""Generates grounded-QA triples from vetted chunks using a teacher
model. The chat client is an injected dependency matching the real
shared.ai_client provider shape -- ``chat_completion(model, messages,
**kwargs) -> str`` (see shared/ai_client/providers/base.py) -- by duck
typing rather than importing shared.ai_client here, so this module
(and its tests) never pull in every provider SDK. Production code
wires in the real client via ``shared.ai_client.get_chat_client()``;
tests use ``fixtures.fake_chat_client.FakeChatClient``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol

from .vetting import vet_chunk_text

_PROMPT_TEMPLATE = """You are writing one grounded question-answer pair from a document excerpt.

Document title: {title}

Excerpt:
{text}

Write ONE question whose answer is explicitly stated in the excerpt, and the \
exact answer. Output ONLY a JSON object: {{"question": "...", "answer": "..."}}. \
No prose, no markdown fences."""


class ChatClient(Protocol):
    def chat_completion(self, model: str, messages: list[dict[str, str]], **kwargs: Any) -> str: ...


@dataclass
class ChunkInput:
    chunk_id: int
    title: str
    text: str


@dataclass
class QATriple:
    question: str
    answer: str
    source_chunk_id: int
    source_title: str
    # The chunk's own text -- grounded QA means the policy answers
    # from this context, not from memorization; carried through so
    # baseline/scorer.py and env/gym_env.py can hand it to the model
    # being evaluated without a separate chunk-text lookup.
    context_text: str = ""


@dataclass
class QAGenerationReport:
    triples: list[QATriple]
    dropped_chunk_ids: list[int]
    drop_reasons: dict[int, list[str]]


def _strip_fence(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        if t.endswith("```"):
            t = t[: t.rfind("```")]
    return t.strip()


def _parse_qa_response(raw: str) -> tuple[str, str] | None:
    try:
        data = json.loads(_strip_fence(raw))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    question, answer = data.get("question"), data.get("answer")
    if not isinstance(question, str) or not isinstance(answer, str):
        return None
    return question, answer


def generate_qa_triples(
    chunks: list[ChunkInput],
    chat_client: ChatClient,
    model: str,
) -> QAGenerationReport:
    """Vets each chunk first -- a chunk that fails vetting is dropped
    before ``chat_client`` is ever called on it. Chunks the teacher
    model fails to produce a parseable QA pair for are dropped too
    (recorded as such), never raising -- a single bad generation
    should not abort the whole batch."""
    triples: list[QATriple] = []
    dropped: list[int] = []
    reasons: dict[int, list[str]] = {}

    for chunk in chunks:
        vetting = vet_chunk_text(chunk.text)
        if not vetting.ok:
            dropped.append(chunk.chunk_id)
            reasons[chunk.chunk_id] = vetting.reasons
            continue

        prompt = _PROMPT_TEMPLATE.format(title=chunk.title, text=chunk.text)
        raw = chat_client.chat_completion(model=model, messages=[{"role": "user", "content": prompt}])
        parsed = _parse_qa_response(raw)
        if parsed is None:
            dropped.append(chunk.chunk_id)
            reasons[chunk.chunk_id] = ["unparseable_teacher_response"]
            continue

        question, answer = parsed
        triples.append(
            QATriple(
                question=question,
                answer=answer,
                source_chunk_id=chunk.chunk_id,
                source_title=chunk.title,
                context_text=chunk.text,
            )
        )

    return QAGenerationReport(triples=triples, dropped_chunk_ids=dropped, drop_reasons=reasons)
