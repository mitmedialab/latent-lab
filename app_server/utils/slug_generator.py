import random
import time
from datetime import datetime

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
    """Get a random element from an array."""
    return random.choice(array)


def generate_random_slug() -> str:
    """
    Generate a random slug similar to the client's generateRandomSlug function.
    Format: YYYYMMDD-adjective-noun-shorttimestamp
    """
    now = datetime.now()
    # Format date as YYYYMMDD
    date_str = now.strftime('%Y%m%d')
    
    # Keep a short timestamp for uniqueness within the same day
    short_timestamp = format(int(time.time() * 1000) % 10000, '04d')
    
    return f"{date_str}-{get_random_element(ADJECTIVES)}-{get_random_element(NOUNS)}-{short_timestamp}"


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


 