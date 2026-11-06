"""Rule-based cleanup that makes rows read alike whatever platform they came
from, so the embeddings group videos by what they are about rather than by
where they were watched.

The rules come from the hand-harmonised Mirror study (2026-11): a
platform classifier on the text alone dropped from 0.80 to 0.71 accuracy
(chance 0.33) with these rules plus the short-phrase rewrite. They run on
every row before the LLM rewrite, and again on its output, so @handles
never reach the chat model and no platform tell survives it.

Pure string work, no I/O: tests/test_mirror_text_cleanup.py pins it.
"""

import re

# @handles: removed before any text leaves the server.
_HANDLE = re.compile(r"(?<![\w.])@[\w.]+")
# Hashtags: #346 (a part number) is kept as "part 346"; the rest go.
_NUM_TAG = re.compile(r"#(\d+)\b")
_TAG = re.compile(r"#[^\s#]+")
# [Fun] Entertain friends → Fun: Entertain friends
_BRACKET = re.compile(r"[\[【]\s*([^\]】]{1,40}?)\s*[\]】]\s*")
# Netflix boilerplate: "Show: Season 1: Episode 8" → "Show, episode 8"
_SEASON_EP = re.compile(r":\s*(?:Season|Part|Volume|Chapter)\s+\d+\s*:\s*(?:Episode|Chapter)\s*(\d+)", re.I)
_SEASON_EP_TITLE = re.compile(r":\s*(?:Season|Part|Volume|Chapter)\s+\d+\s*:\s*", re.I)
_LIMITED = re.compile(r":\s*(?:Limited Series|Miniseries)\s*:\s*", re.I)
# Platform names and jargon.
_PLATFORM_JARGON = [
    (re.compile(r"\b(?:YouTuber|TikToker|Tiktoker)s?\b"), "creator"),
    (re.compile(r"\b(?:YouTube\s+)?Shorts\b|\bTikToks\b"), "short videos"),
    (re.compile(r"\b(?:fyp|foryou|foryoupage|xyzbca|viral)\b", re.I), ""),
    (re.compile(r"\s*[|｜-]?\s*\b(?:YouTube|TikTok|Netflix)\b\s*(?:Original|Official)?", re.I), " "),
]
# Emoji and pictographs (and the joiners / variation selectors around them).
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF"
    "\U0000FE00-\U0000FE0F\U0000200D\U000020E3\U0001F1E6-\U0001F1FF]+"
)
_SPACES = re.compile(r"\s+")
_DANGLING = re.compile(r"^[\s,;:|\-–—·.]+|[\s,;:|\-–—·]+$")

# Rows that carry nothing: an export's stand-in for a missing title.
PLACEHOLDERS = {
    "",
    "youtube video link",
    "video link",
    "untitled video",
    "untitled",
    "no description available",
    "video",
    "deleted video",
    "private video",
}


def strip_handles(text: str) -> str:
    """Remove @handles only (the first step, before anything is sent out)."""
    if not isinstance(text, str):
        return ""
    return _SPACES.sub(" ", _HANDLE.sub(" ", text)).strip()


def clean_text(text) -> str:
    """One row's title or description, with every platform tell removed."""
    if not isinstance(text, str):
        return ""
    t = _HANDLE.sub(" ", text)
    t = _SEASON_EP.sub(r", episode \1", t)
    t = _SEASON_EP_TITLE.sub(", ", t)
    t = _LIMITED.sub(", ", t)
    t = _NUM_TAG.sub(r"part \1", t)
    t = _TAG.sub(" ", t)
    t = _BRACKET.sub(lambda m: m.group(1).strip() + ": ", t)
    t = re.sub(r"\s*[|｜]\s*", ", ", t)
    for pattern, repl in _PLATFORM_JARGON:
        t = pattern.sub(repl, t)
    t = _EMOJI.sub(" ", t)
    t = re.sub(r"\s+([,.;:!?])", r"\1", _SPACES.sub(" ", t))
    t = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", t)
    return _DANGLING.sub("", t).strip()


def is_placeholder(text) -> bool:
    """True when a row says nothing about its content (checked before and
    after cleanup: "YouTube video link" cleans to "video link")."""
    raw = text.lower().strip(" .") if isinstance(text, str) else ""
    return raw in PLACEHOLDERS or clean_text(text).lower().strip(" .") in PLACEHOLDERS
