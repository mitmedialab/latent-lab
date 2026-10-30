from reward.scoring import score_answer


def test_correct_and_cited_scores_strictly_highest():
    correct_cited = score_answer(
        "The answer is photosynthesis, as covered in biology.md.",
        gold_answer="Photosynthesis",
        gold_title="biology.md",
    )
    correct_uncited = score_answer(
        "The answer is photosynthesis.",
        gold_answer="Photosynthesis",
        gold_title="biology.md",
    )
    wrong_uncited = score_answer(
        "The answer is mitosis.",
        gold_answer="Photosynthesis",
        gold_title="biology.md",
    )

    assert correct_cited.total > correct_uncited.total > wrong_uncited.total


def test_exact_match_scores_full_match_component():
    result = score_answer("Photosynthesis", gold_answer="Photosynthesis", gold_title="biology.md")
    assert result.match_score == 1.0
    assert not result.cited
    assert result.total == 1.0


def test_citation_bonus_is_additive_point_two():
    result = score_answer("Photosynthesis (biology.md)", gold_answer="Photosynthesis", gold_title="biology.md")
    assert result.cited
    assert result.total == 1.0 + 0.2


def test_citation_match_is_case_insensitive():
    result = score_answer("See BIOLOGY.MD for details: Photosynthesis", gold_answer="Photosynthesis", gold_title="biology.md")
    assert result.cited


def test_partial_overlap_gets_partial_f1_not_zero_or_one():
    result = score_answer(
        "It converts light energy into chemical energy",
        gold_answer="Converts light energy into chemical energy stored in glucose",
        gold_title="biology.md",
    )
    assert 0.0 < result.match_score < 1.0


def test_completely_wrong_answer_scores_zero_match():
    result = score_answer("Mitosis", gold_answer="Photosynthesis", gold_title="biology.md")
    assert result.match_score == 0.0
    assert result.total == 0.0


def test_empty_title_never_counts_as_cited():
    result = score_answer("Some answer text", gold_answer="Some answer text", gold_title="")
    assert not result.cited
