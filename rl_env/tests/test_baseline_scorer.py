from baseline.scorer import score_baseline
from task_builder.qa_generation import QATriple

_TASKS = [
    QATriple(
        question="What converts light to energy?",
        answer="Photosynthesis",
        source_chunk_id=1,
        source_title="biology.md",
        context_text="Photosynthesis converts light energy into chemical energy.",
    ),
    QATriple(
        question="What is the capital of France?",
        answer="Paris",
        source_chunk_id=2,
        source_title="geo.md",
        context_text="The capital of France is Paris.",
    ),
    QATriple(
        question="What is 2+2?",
        answer="4",
        source_chunk_id=3,
        source_title="math.md",
        context_text="Two plus two equals four.",
    ),
]

_CANNED_ANSWERS = {
    "What converts light to energy?": "Photosynthesis, see biology.md.",  # correct + cited
    "What is the capital of France?": "Paris.",  # correct, uncited
    "What is 2+2?": "Five.",  # wrong
}


def _stub_model(question: str, context: str) -> str:
    return _CANNED_ANSWERS[question]


def test_accuracy_and_citation_rate_match_hand_computed_expectation():
    report = score_baseline(_TASKS, _stub_model)

    assert len(report.results) == 3
    # 2 of 3 correct (photosynthesis, Paris); 1 of 3 cited (photosynthesis only).
    assert report.grounded_qa_accuracy == 2 / 3
    assert report.citation_rate == 1 / 3


def test_per_task_results_are_individually_correct():
    report = score_baseline(_TASKS, _stub_model)
    by_chunk = {r.task.source_chunk_id: r for r in report.results}

    assert by_chunk[1].correct and by_chunk[1].cited
    assert by_chunk[2].correct and not by_chunk[2].cited
    assert not by_chunk[3].correct and not by_chunk[3].cited


def test_answer_fn_receives_the_context_text_not_just_an_id():
    seen_contexts = []

    def recording_model(question: str, context: str) -> str:
        seen_contexts.append(context)
        return "irrelevant"

    score_baseline(_TASKS, recording_model)
    assert seen_contexts == [t.context_text for t in _TASKS]


def test_empty_task_list_returns_zeroed_report():
    report = score_baseline([], _stub_model)
    assert report.results == []
    assert report.grounded_qa_accuracy == 0.0
    assert report.citation_rate == 0.0


def test_all_wrong_gives_zero_accuracy():
    report = score_baseline(_TASKS, lambda q, c: "definitely wrong")
    assert report.grounded_qa_accuracy == 0.0
