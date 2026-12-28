import secrets
from datetime import datetime

# A dataset slug is a URL path segment and the key under which its objects
# are stored, and until the unique index (migration b7c8d9e0f1a2) it was also
# its only identity on the sheet / folder doors. The generated ones therefore
# carry a random part from the ``secrets`` module — never ``random``, whose
# Mersenne Twister state is recoverable from a few outputs — of
# RANDOM_SLUG_CHARS lowercase base-32 characters: 10 × 5 = 50 bits, enough
# that a private dataset's slug cannot be enumerated or predicted from the
# upload time.
RANDOM_SLUG_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
RANDOM_SLUG_CHARS = 10

# Lists of adjectives and nouns for random slug generation (same as client)
ADJECTIVES = [
    'swift',
    'bright',
    'cosmic',
    'deep',
    'eager',
    'fresh',
    'gentle',
    'happy',
    'icy',
    'jolly',
    'kind',
    'lucky',
    'mighty',
    'neat',
    'orange',
    'proud',
    'quiet',
    'rapid',
    'smart',
    'tall',
    'unique',
    'vivid',
    'warm',
    'yellow',
    'zesty',
]

NOUNS = [
    'apple',
    'bird',
    'cloud',
    'deer',
    'eagle',
    'fish',
    'goat',
    'hawk',
    'iris',
    'jazz',
    'koala',
    'lion',
    'moon',
    'nest',
    'ocean',
    'panda',
    'quail',
    'river',
    'star',
    'tiger',
    'umbrella',
    'valley',
    'wave',
    'xenon',
    'zebra',
]


def get_random_element(array: list) -> str:
    """Get a cryptographically random element from an array."""
    return secrets.choice(array)


def random_slug_part(length: int = RANDOM_SLUG_CHARS) -> str:
    """``length`` lowercase base-32 characters from ``secrets`` (5 bits each)."""
    return "".join(secrets.choice(RANDOM_SLUG_ALPHABET) for _ in range(length))


def generate_random_slug() -> str:
    """
    Generate a random slug in the client's generateRandomSlug shape.
    Format: YYYYMMDD-adjective-noun-<10 random base-32 chars>

    The date and the word pair are for people; the trailing part carries
    the entropy (50 bits — the old 4-digit millisecond timestamp carried
    none).
    """
    now = datetime.now()
    # Format date as YYYYMMDD
    date_str = now.strftime('%Y%m%d')

    return (
        f"{date_str}-{get_random_element(ADJECTIVES)}-"
        f"{get_random_element(NOUNS)}-{random_slug_part()}"
    )


def generate_simple_slug(name: str) -> str:
    """
    Generate a simple slug from a name (similar to client's generateSlug function).
    Converts name to lowercase, replaces non-alphanumeric with hyphens.
    """
    import re
    
    # Convert to lowercase and replace non-alphanumeric characters with hyphens
    slug = re.sub(r'[^a-z0-9]', '-', name.lower())
    # Replace multiple consecutive hyphens with single hyphen
    slug = re.sub(r'-+', '-', slug)
    # Remove leading and trailing hyphens
    slug = slug.strip('-')
    
    return slug


def generate_watched_file_slug() -> str:
    """
    Generate a unique slug identifier for watched files.
    Uses the same format as the random slug generator.
    """
    return generate_random_slug()


def generate_dataset_slug() -> str:
    """
    Generate a unique slug identifier for datasets.
    Uses the same format as the random slug generator.
    """
    return generate_random_slug()


 