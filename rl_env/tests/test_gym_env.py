import pytest

from env.gym_env import LatentLabQAEnv
from task_builder.qa_generation import QATriple

_TASKS = [
    QATriple(
        question="What is 2+2?",
        answer="4",
        source_chunk_id=1,
        source_title="math.md",
        context_text="Two plus two equals four.",
    ),
    QATriple(
        question="What is the capital of France?",
        answer="Paris",
        source_chunk_id=2,
        source_title="geo.md",
        context_text="The capital of France is Paris.",
    ),
]


def test_reset_does_not_leak_the_gold_answer():
    env = LatentLabQAEnv(_TASKS)
    task = env.reset()
    assert task.question == "What is 2+2?"
    assert task.context_text == "Two plus two equals four."
    assert not hasattr(task, "answer")
    assert not hasattr(task, "_gold_answer")


def test_step_scores_against_the_current_task():
    env = LatentLabQAEnv(_TASKS)
    env.reset()
    result = env.step("4")
    assert result.match_score == 1.0


def test_reset_cycles_through_tasks_in_order():
    env = LatentLabQAEnv(_TASKS)
    first = env.reset()
    second = env.reset()
    assert first.source_chunk_id == 1
    assert second.source_chunk_id == 2


def test_reset_raises_once_exhausted():
    env = LatentLabQAEnv(_TASKS)
    env.reset()
    env.reset()
    with pytest.raises(StopIteration):
        env.reset()


def test_step_before_reset_raises():
    env = LatentLabQAEnv(_TASKS)
    with pytest.raises(RuntimeError):
        env.step("anything")


def test_empty_task_list_rejected():
    with pytest.raises(ValueError):
        LatentLabQAEnv([])


def test_remaining_count_decreases():
    env = LatentLabQAEnv(_TASKS)
    assert env.remaining == 2
    env.reset()
    assert env.remaining == 1
    env.reset()
    assert env.remaining == 0
