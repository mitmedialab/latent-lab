import pytest

from fixtures.fake_chat_client import FakeChatClient
from reward.judge import JudgeParseError, judge_answer


def test_judge_parses_correct_verdict():
    client = FakeChatClient(responses=['{"correct": true, "rationale": "Matches the gold answer."}'])
    verdict = judge_answer("What is 2+2?", "4", "Four", client, model="judge-model")
    assert verdict.correct is True
    assert "gold" in verdict.rationale.lower()


def test_judge_parses_incorrect_verdict():
    client = FakeChatClient(responses=['{"correct": false, "rationale": "Wrong number."}'])
    verdict = judge_answer("What is 2+2?", "4", "Five", client, model="judge-model")
    assert verdict.correct is False


def test_judge_strips_markdown_fences():
    client = FakeChatClient(responses=['```json\n{"correct": true, "rationale": "ok"}\n```'])
    verdict = judge_answer("Q", "A", "A", client, model="judge-model")
    assert verdict.correct is True


def test_judge_raises_on_unparseable_response():
    client = FakeChatClient(responses=["I think it is correct."])
    with pytest.raises(JudgeParseError):
        judge_answer("Q", "A", "A", client, model="judge-model")


def test_judge_raises_when_field_missing():
    client = FakeChatClient(responses=['{"rationale": "no verdict field"}'])
    with pytest.raises(JudgeParseError):
        judge_answer("Q", "A", "A", client, model="judge-model")
