"""Minimal gym-style wrapper over a fixed task list: ``reset()``
returns the next task, ``step(answer)`` scores it and returns the
reward. This is the interactive-loop shape the proposal asks for;
GRPO training itself doesn't call reset/step (it samples from a
dataset and calls a reward function directly -- see
reward.trl_adapter), so this class is for interactive use/evaluation,
not the training path itself.
"""

from __future__ import annotations

from dataclasses import dataclass

from reward.scoring import ScoreBreakdown, score_answer
from task_builder.qa_generation import QATriple


@dataclass
class QATask:
    """What the policy sees -- deliberately carries no gold answer;
    step() grades against the gold answer it already holds internally."""

    question: str
    context_text: str
    source_chunk_id: int
    source_title: str


class LatentLabQAEnv:
    """Cycles through ``tasks`` in order. Raises once exhausted rather
    than silently wrapping around -- an evaluation run should know
    when it has covered every held-out task."""

    def __init__(self, tasks: list[QATriple]) -> None:
        if not tasks:
            raise ValueError("LatentLabQAEnv requires at least one task")
        self._tasks = tasks
        self._index = -1
        self._current: QATriple | None = None

    def reset(self) -> QATask:
        self._index += 1
        if self._index >= len(self._tasks):
            raise StopIteration("no more tasks -- every task has been reset() once")
        self._current = self._tasks[self._index]
        return QATask(
            question=self._current.question,
            context_text=self._current.context_text,
            source_chunk_id=self._current.source_chunk_id,
            source_title=self._current.source_title,
        )

    def step(self, answer: str) -> ScoreBreakdown:
        if self._current is None:
            raise RuntimeError("step() called before reset()")
        return score_answer(answer, self._current.answer, self._current.source_title)

    @property
    def remaining(self) -> int:
        return max(0, len(self._tasks) - self._index - 1)
