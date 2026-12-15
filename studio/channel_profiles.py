"""Local editorial preferences for disclosed Syscoin education channels."""
import json
import re
import time
import unicodedata

from .editorial import pack

DEFAULTS = {
    "x": ("Field notes", "curious readers following Syscoin",
          "Lead with one surprising distinction. Give one short check a reader can make."),
    "instagram": ("Visual lab", "people who learn by seeing how parts fit together",
                  "Make each card advance the same example. Let the last card resolve the opening question."),
    "telegram": ("Briefing room", "community members following releases",
                 "Start with what changed and who it affects. Separate a new announcement from an active feature."),
    "discord": ("Workshop", "builders learning together",
                "Pose a concrete question, let readers predict the result, then walk through a check."),
    "reddit": ("Open notebook", "skeptical readers who want to check the reasoning",
               "Take the strongest objection seriously. Show one worked example and name the remaining limitation."),
    "developer": ("Code notes", "developers reviewing a technical change",
                  "Describe the exact behavior in question, then give the relevant evidence and one focused test idea."),
    "media": ("Press desk", "reporters assessing a technical claim",
              "Explain the consequence before introducing terminology. Give a source and a fact that remains unknown."),
    "partnership": ("Community classroom", "organizers interested in a teaching session",
                    "Describe what participants will learn and how they can check it. Keep the invitation optional."),
}
DDL = """
CREATE TABLE IF NOT EXISTS outreach_profiles(
 channel TEXT PRIMARY KEY, name TEXT NOT NULL, audience TEXT NOT NULL, voice TEXT NOT NULL,
 learn INTEGER NOT NULL, version INTEGER NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS outreach_style_receipts(
 campaign_id TEXT NOT NULL, channel TEXT NOT NULL, desk_id TEXT NOT NULL,
 version INTEGER NOT NULL, revision INTEGER NOT NULL, features TEXT NOT NULL, approved_at REAL NOT NULL,
 PRIMARY KEY (campaign_id,channel)
);
CREATE INDEX IF NOT EXISTS approved_style ON outreach_style_receipts(channel,version,approved_at);
"""
HISTORY = 8


class Conflict(ValueError):
    pass


def settings(db):
    profiles = {key: dict(channel=key, name=name, audience=audience, voice=voice,
                          learn=True, version=0, updated_at=None)
                for key, (name, audience, voice) in DEFAULTS.items()}
    for row in db.execute("SELECT * FROM outreach_profiles"):
        if row["channel"] in profiles:
            profiles[row["channel"]] = {**dict(row), "learn": bool(row["learn"])}
    return profiles


def _lessons(samples):
    """Describe writing patterns only. Never reuse earlier claims as evidence."""
    if not samples:
        return []
    words = sorted(entry["words"] for entry in samples)
    cues = [f"Approved drafts used about {words[len(words) // 2]} words in the body."]
    if sum(s["question"] for s in samples) * 2 > len(samples):
        cues.append("Open with a question.")
    if sum(s["example"] for s in samples) * 2 > len(samples):
        cues.append("Include a concrete example.")
    if sum(s["short"] for s in samples) * 2 > len(samples):
        cues.append("Keep sentences short.")
    cards = sorted(s["cards"] for s in samples if s["cards"])
    if cards:
        cues.append(f"Use about {cards[len(cards) // 2]} cards for a carousel.")
    return cues


def _patterns(db, path, profile, desk_id=None):
    if not profile["learn"]:
        return []
    from .outreach import _fresh
    rows = db.execute("""SELECT c.*, s.features FROM outreach_style_receipts s
        JOIN outreach_campaigns c ON c.id=s.campaign_id
        WHERE s.channel=? AND json_extract(c.packet, '$.channel_styles.' || s.channel || '.name')=?
          AND (? IS NULL OR s.desk_id=?) AND c.status!='cancelled'
        ORDER BY s.approved_at DESC, s.rowid DESC""",
        (profile["channel"], profile["name"], desk_id, desk_id))
    # An intervening hold removes a sample, not a slot in the history.
    samples = []
    for row in rows:
        if _fresh(db, path, row):
            samples.append(json.loads(row["features"]))
            if len(samples) == HISTORY:
                break
    return samples


def _view(db, path, profile):
    from .outreach import ATTRIBUTION, CHANNELS
    samples = _patterns(db, path, profile)
    bio = f"{profile['name']} · {ATTRIBUTION}. For {profile['audience'].removesuffix('.')}."
    return {**profile, "label": CHANNELS[profile["channel"]][0], "bio": bio,
            "approved": len(samples), "lessons": _lessons(samples)}


def state(swarm):
    from .outreach import ATTRIBUTION
    with swarm._connection() as db:
        db.execute("BEGIN")
        return {"profiles": [_view(db, swarm.db_path, p) for p in settings(db).values()],
                "attribution": ATTRIBUTION}


def save(swarm, data):
    from .outreach import _copy
    if (not isinstance(data, dict) or set(data) != {"channel", "name", "audience", "voice", "learn", "version"}
            or not isinstance(data["channel"], str) or data["channel"] not in DEFAULTS
            or type(data["learn"]) is not bool or type(data["version"]) is not int or data["version"] < 0):
        raise ValueError("Choose one channel and its current profile.")
    values = {}
    for key, (minimum, maximum) in {"name": (2, 42), "audience": (3, 100), "voice": (10, 360)}.items():
        raw = data[key]
        value = _copy(raw.strip() if isinstance(raw, str) else raw, maximum, key, minimum)
        if key != "voice" and any(c in value for c in "\t\n\r"):
            raise ValueError("Use a single line for the name and audience.")
        if re.search(r"\b(?:impersonate|pretend to be|undisclosed|unaffiliated|independent fan|official"
                     r"|hide (?:the |our )?(?:affiliation|attribution))\b", unicodedata.normalize("NFKC", value), re.I):
            raise ValueError("Use a transparent Syscoin education identity and a public writing direction.")
        values[key] = value
    key, version = data["channel"], data["version"]
    values["learn"] = data["learn"]
    with swarm._connection(write=True) as db:
        current = settings(db)[key]
        changed = any(current[k] != v for k, v in values.items())
        # The preceding request may have committed before its reply was lost.
        if current["version"] != version and (changed or current["version"] != version + 1):
            raise Conflict("This channel changed in another window. Refresh to compare before saving.")
        if changed:
            db.execute("""INSERT INTO outreach_profiles (channel,name,audience,voice,learn,version,updated_at)
                VALUES (?,?,?,?,?,?,?) ON CONFLICT(channel) DO UPDATE SET
                name=excluded.name,audience=excluded.audience,voice=excluded.voice,learn=excluded.learn,
                version=excluded.version,updated_at=excluded.updated_at""",
                (key, values["name"], values["audience"], values["voice"], values["learn"], version + 1, time.time()))
        return {"profile": _view(db, swarm.db_path, settings(db)[key])}


def freeze(db, path, run_id, channels):
    """Select one writer's direction per channel. Never attach the desk notebook."""
    from .outreach import _copy
    persona = json.loads(db.execute("SELECT persona FROM runs WHERE id=?", (run_id,)).fetchone()[0] or "{}")
    desk, style = "", ""
    if isinstance(persona, dict) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", str(persona.get("id", ""))):
        desk = str(persona["id"])
        try:
            style = _copy(persona.get("voice"), 500, "writing direction")
        except ValueError:
            pass
    profiles = settings(db)
    frozen = {}
    for channel in channels:
        profile = profiles[channel]
        frozen[channel] = {**{k: profile[k] for k in ("name", "voice", "audience", "version", "learn")},
                           "desk_id": desk, "desk_style": style,
                           "lessons": _lessons(_patterns(db, path, profile, desk))}
    return frozen


def record(db, campaign, piece):
    """One approval per channel and campaign. Editing revokes its influence."""
    ident, channel = campaign["id"], piece["channel"]
    db.execute("DELETE FROM outreach_style_receipts WHERE campaign_id=? AND channel=?", (ident, channel))
    if piece["status"] != "approved":
        return
    profile = json.loads(campaign["packet"]).get("channel_styles", {}).get(channel)
    if not profile or not profile["learn"] or not settings(db)[channel]["learn"]:
        return
    body = piece["body"]
    sentences = [s for s in re.split(r"[.!?。！？]+", body) if s.strip()]
    words = len(body.split())
    features = {"words": words, "short": words <= 15 * max(1, len(sentences)),
                "question": bool(re.match(r"^[^.!?。！？]*[?？]", body)),
                "example": bool(re.search(r"\b(?:for example|suppose|imagine|say|example)\b|\d", body, re.I)),
                "cards": len(piece["slides"])}
    db.execute("""INSERT INTO outreach_style_receipts
        (campaign_id,channel,desk_id,version,revision,features,approved_at) VALUES(?,?,?,?,?,?,?)""",
        (ident, channel, profile["desk_id"], profile["version"], piece["revision"], pack(features), time.time()))
