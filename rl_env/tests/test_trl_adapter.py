from reward.trl_adapter import grounded_qa_reward


def _call_like_grpo_trainer(completions, answer, source_title, **extra):
    """Mirrors exactly how trl's GRPOTrainer._calculate_rewards actually
    calls a reward function: prompts/completions/completion_ids
    positional-by-keyword, plus every other dataset column, plus
    framework extras the function must tolerate without crashing."""
    return grounded_qa_reward(
        prompts=["irrelevant prompt"] * len(completions),
        completions=completions,
        completion_ids=[[1, 2, 3]] * len(completions),
        answer=answer,
        source_title=source_title,
        trainer_state=object(),
        log_extra=lambda *a, **k: None,
        log_metric=lambda *a, **k: None,
        **extra,
    )


def test_returns_one_float_per_completion():
    rewards = _call_like_grpo_trainer(
        completions=["Photosynthesis (biology.md)", "Mitosis"],
        answer=["Photosynthesis", "Photosynthesis"],
        source_title=["biology.md", "biology.md"],
    )
    assert len(rewards) == 2
    assert all(isinstance(r, float) for r in rewards)


def test_correct_and_cited_outranks_wrong():
    rewards = _call_like_grpo_trainer(
        completions=["Photosynthesis (biology.md)", "Mitosis"],
        answer=["Photosynthesis", "Photosynthesis"],
        source_title=["biology.md", "biology.md"],
    )
    assert rewards[0] > rewards[1]


def test_tolerates_environments_kwarg():
    rewards = _call_like_grpo_trainer(
        completions=["Photosynthesis"],
        answer=["Photosynthesis"],
        source_title=["biology.md"],
        environments={"env_0": object()},
    )
    assert len(rewards) == 1


def test_handles_conversational_completions():
    rewards = _call_like_grpo_trainer(
        completions=[[{"role": "assistant", "content": "Photosynthesis (biology.md)"}]],
        answer=["Photosynthesis"],
        source_title=["biology.md"],
    )
    assert rewards[0] == 1.0 + 0.2
