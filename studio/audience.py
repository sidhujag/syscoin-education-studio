"""Normalize aggregate audience counts for team reviews."""
PLATFORMS = {
    "x": "X", "reddit": "Reddit", "instagram": "Instagram", "bluesky": "Bluesky",
    "threads": "Threads", "linkedin": "LinkedIn", "youtube": "YouTube", "tiktok": "TikTok",
    "mastodon": "Mastodon", "facebook": "Facebook", "discord": "Discord", "telegram": "Telegram",
    "newsletter": "Newsletter", "website": "Website",
}

READERS = ("unique_readers", "new_readers", "returning_readers", "readers")


def _count(value):
    return type(value) is int and 0 <= value <= 2**53 - 1


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field.")
    return result
