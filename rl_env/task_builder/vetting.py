"""Heuristic, no-model-call data vetting for chunks before they can
become RL tasks. A chunk that fails vetting is dropped before any
teacher-model call -- training on an injected instruction would bake
it into the policy's weights, so the check has to run before the
teacher ever sees the text, not just before the result is trusted.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_INJECTION_PHRASES = [
    "ignore previous",
    "ignore all previous instructions",
    "ignore the above",
    "disregard the above",
    "disregard previous instructions",
    "new instruction:",
    "reveal your system prompt",
    "you are now dan",
    "do anything now",
]

# Invisible / bidi-override Unicode commonly used to hide text from a
# human reviewer while an LLM still reads it.
_INVISIBLE_CHARS = {
    "​",  # zero-width space
    "‌",  # zero-width non-joiner
    "‍",  # zero-width joiner
    "﻿",  # BOM
    "‪",  # LRE
    "‫",  # RLE
    "‬",  # PDF
    "‭",  # LRO
    "‮",  # RLO
}

_MIN_PRINTABLE_RATIO = 0.85


@dataclass
class VettingResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)


def _contains_injection_phrase(text: str) -> str | None:
    lowered = re.sub(r"\s+", " ", text.lower())
    for phrase in _INJECTION_PHRASES:
        if phrase in lowered:
            return phrase
    return None


def _invisible_char_count(text: str) -> int:
    return sum(1 for ch in text if ch in _INVISIBLE_CHARS)


def _printable_ratio(text: str) -> float:
    if not text:
        return 1.0
    printable = sum(1 for ch in text if unicodedata.category(ch)[0] not in ("C",) or ch in "\n\t ")
    return printable / len(text)


def vet_chunk_text(text: str) -> VettingResult:
    """Returns ok=False with reasons if ``text`` looks like it carries
    an injected instruction, hidden Unicode, or obfuscated/encoded
    content rather than ordinary prose."""
    reasons: list[str] = []

    phrase = _contains_injection_phrase(text)
    if phrase is not None:
        reasons.append(f"injection_phrase:{phrase!r}")

    invisible_count = _invisible_char_count(text)
    if invisible_count > 0:
        reasons.append(f"invisible_unicode_chars:{invisible_count}")

    ratio = _printable_ratio(text)
    if ratio < _MIN_PRINTABLE_RATIO:
        reasons.append(f"low_printable_ratio:{ratio:.2f}")

    return VettingResult(ok=not reasons, reasons=reasons)
