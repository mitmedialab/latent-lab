"""Scores any answer-producing callable against a held-out task list,
reporting the two numbers the proposal's evaluation plan needs before
Week 3's post-training run has something to beat: grounded-QA
accuracy and correct-file-citation rate. ``answer_fn`` is injected --
it can be a stub in tests, a real local model, or a real API call in
``smoke_test_real_teacher.py`` -- this module never calls a model
itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from reward.scoring import score_answer
from task_builder.qa_generation import QATriple

# A match_score of 1.0 is an exact match; partial credit below this
# doesn't count as "answered correctly" for the accuracy metric (the
# raw score itself still matters for RL reward shaping -- this
# threshold is specific to the baseline *report*, not the reward).
_CORRECT_MATCH_THRESHOLD = 0.8

AnswerFn = Callable[[str, str], str]


@dataclass
class TaskResult:
    task: QATriple
    predicted: str
    match_score: float
    correct: bool
    cited: bool


@dataclass
class BaselineReport:
    results: list[TaskResult]
    grounded_qa_accuracy: float
    citation_rate: float


def score_baseline(tasks: list[QATriple], answer_fn: AnswerFn) -> BaselineReport:
    """``answer_fn(question, context_text) -> answer`` -- grounded QA
    means the model answers from the chunk's own text, not from
    memorization, so the task's ``context_text`` (not just its id) is
    what gets passed through."""
    results: list[TaskResult] = []
    for task in tasks:
        predicted = answer_fn(task.question, task.context_text)
        breakdown = score_answer(predicted, task.answer, task.source_title)
        results.append(
            TaskResult(
                task=task,
                predicted=predicted,
                match_score=breakdown.match_score,
                correct=breakdown.match_score >= _CORRECT_MATCH_THRESHOLD,
                cited=breakdown.cited,
            )
        )

    if not results:
        return BaselineReport(results=[], grounded_qa_accuracy=0.0, citation_rate=0.0)

    accuracy = sum(1 for r in results if r.correct) / len(results)
    citation_rate = sum(1 for r in results if r.cited) / len(results)
    return BaselineReport(results=results, grounded_qa_accuracy=accuracy, citation_rate=citation_rate)
