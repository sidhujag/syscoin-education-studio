"""Shared limits and platform labels for archived audience tallies."""
PLATFORMS = {
    "x": "X", "reddit": "Reddit", "instagram": "Instagram", "bluesky": "Bluesky",
    "threads": "Threads", "linkedin": "LinkedIn", "youtube": "YouTube", "tiktok": "TikTok",
    "mastodon": "Mastodon", "facebook": "Facebook", "discord": "Discord", "telegram": "Telegram",
    "newsletter": "Newsletter", "website": "Website",
}


def _count(value):
    return type(value) is int and 0 <= value <= 2**53 - 1
