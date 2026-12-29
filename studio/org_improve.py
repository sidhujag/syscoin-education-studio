"""Anonymous voice outcomes."""

from . import org_voice_outcomes as voice

SCHEMA = voice.SCHEMA


def voice_outcome(db, now, outcome, seconds=None, *, feedback=""):
    """Record one terminal input, including any tentative feedback, without storing its content."""
    voice.record(db, now, outcome, seconds, feedback=feedback)


def voice_signals(db, now):
    """Anonymous counts only. Safe to call before a Studio checkout is registered."""
    return voice.summarize(db, now)[0]
