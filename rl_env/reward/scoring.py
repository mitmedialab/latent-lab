"""Deterministic reward: answer match (exact or token-F1) + a +0.2
citation bonus if the answer names the correct source file -- the
proposal's literal formula, and this slice's actual gate criterion
("reward checks out"). No model call anywhere in this module.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

CITATION_BONUS = 0.2


@dataclass
class ScoreBreakdown:
    match_score: float
    cited: bool
    total: float


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _token_f1(predicted: str, gold: str) -> float:
    pred_tokens = _tokenize(predicted)
    gold_tokens = _tokenize(gold)
    if not pred_tokens or not gold_tokens:
        return 0.0

    pred_counts: dict[str, int] = {}
    for tok in pred_tokens:
        pred_counts[tok] = pred_counts.get(tok, 0) + 1

    overlap = 0
    gold_counts: dict[str, int] = {}
    for tok in gold_tokens:
        gold_counts[tok] = gold_counts.get(tok, 0) + 1
    for tok, count in gold_counts.items():
        overlap += min(count, pred_counts.get(tok, 0))

    if overlap == 0:
        return 0.0
    precision = overlap / len(pred_tokens)
    recall = overlap / len(gold_tokens)
    return 2 * precision * recall / (precision + recall)


def _match_score(predicted: str, gold_answer: str) -> float:
    norm_pred = _normalize(predicted)
    norm_gold = _normalize(gold_answer)
    if norm_pred == norm_gold:
        return 1.0
    # A correct short answer wrapped in a fuller sentence (or with a
    # citation tacked on, e.g. "Photosynthesis, see biology.md.")
    # should still score as a full match -- token-F1 alone would
    # instead penalize it for the extra words, which would make
    # citing the source *lower* the reward. Full containment of the
    # gold answer gets full match credit; only a genuine partial
    # overlap falls through to F1.
    if norm_gold and norm_gold in norm_pred:
        return 1.0
    return _token_f1(predicted, gold_answer)


def _is_cited(predicted: str, gold_title: str) -> bool:
    if not gold_title:
        return False
    return gold_title.lower() in predicted.lower()


def score_answer(predicted: str, gold_answer: str, gold_title: str) -> ScoreBreakdown:
    match = _match_score(predicted, gold_answer)
    cited = _is_cited(predicted, gold_title)
    total = match + (CITATION_BONUS if cited else 0.0)
    return ScoreBreakdown(match_score=match, cited=cited, total=total)
