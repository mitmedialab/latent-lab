"""Wraps reward.scoring.score_answer into the exact calling convention
TRL's GRPOTrainer actually uses -- checked against the installed
``trl`` package (trl/trainer/grpo_trainer.py::_calculate_rewards), not
assumed:

    reward_func(prompts=..., completions=..., completion_ids=..., **reward_kwargs)

where ``reward_kwargs`` is every *other* column present on the
training dataset's rows (so a dataset with "answer"/"source_title"
columns hands those through by name), plus framework extras
(``trainer_state``, ``log_extra``, ``log_metric``, optionally
``environments``) this adapter doesn't use but must accept without
crashing. Must return one float (or None) per completion.
"""

from __future__ import annotations

from typing import Any

from .scoring import score_answer


def _completion_text(completion: Any) -> str:
    """A completion is a plain string in the simple (non-conversational)
    case TRL supports, or a list of chat-message dicts in the
    conversational case -- extract the assistant's text either way."""
    if isinstance(completion, str):
        return completion
    if isinstance(completion, list):
        for message in reversed(completion):
            if isinstance(message, dict) and message.get("role") == "assistant":
                return str(message.get("content", ""))
        if completion and isinstance(completion[-1], dict):
            return str(completion[-1].get("content", ""))
    return str(completion)


def grounded_qa_reward(
    prompts: list[Any],
    completions: list[Any],
    completion_ids: list[Any] | None = None,
    **kwargs: Any,
) -> list[float]:
    """TRL reward function: grounded-QA answer-match + citation bonus.

    Requires ``answer`` and ``source_title`` among kwargs -- i.e. the
    training dataset must carry those columns (as
    task_builder.qa_generation.QATriple does), matching how TRL passes
    every extra dataset column through by name."""
    answers = kwargs["answer"]
    source_titles = kwargs["source_title"]

    rewards: list[float] = []
    for completion, gold_answer, gold_title in zip(completions, answers, source_titles):
        predicted = _completion_text(completion)
        rewards.append(score_answer(predicted, gold_answer, gold_title).total)
    return rewards
