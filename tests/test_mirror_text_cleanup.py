"""The cross-platform cleanup from the Mirror harmonisation study."""

import os
import sys

PS = os.path.join(os.path.dirname(__file__), "..", "processing_server")
sys.path.insert(0, PS)

from algorithmic_mirror.text_cleanup import clean_text, is_placeholder, strip_handles  # noqa: E402


def test_netflix_boilerplate():
    assert clean_text("Show: Season 1: Episode 8") == "Show, episode 8"
    assert clean_text("Drama: Limited Series: The Start") == "Drama, The Start"


def test_hashtags_and_part_numbers():
    assert clean_text("Morning routine #shorts #vlog") == "Morning routine"
    assert clean_text("Long story #346") == "Long story part 346"


def test_brackets_bars_and_platform_words():
    assert clean_text("[Fun] Entertain friends") == "Fun: Entertain friends"
    assert clean_text("Sia - Cheap Thrills | Dance Workout") == "Sia - Cheap Thrills, Dance Workout"
    assert clean_text("Best YouTuber pranks | YouTube") == "Best creator pranks"
    assert clean_text("cat compilation fyp") == "cat compilation"


def test_emoji_and_handles():
    assert clean_text("Tokyo café 🍰✨ with @fixture.friend") == "Tokyo café with"
    assert strip_handles("hi @a.b and @c") == "hi and"
    assert clean_text("support@example.com") == "support@example.com"


def test_placeholders():
    assert is_placeholder("YouTube video link")
    assert is_placeholder("Untitled video")
    assert is_placeholder(float("nan"))
    assert not is_placeholder("Cooking pasta")
