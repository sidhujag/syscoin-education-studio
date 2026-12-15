"""Local editorial preferences for disclosed Syscoin education channels."""
import json
import re
import time
import unicodedata

from .editorial import pack

DEFAULTS = {
    "x": ("Syscoin Change Notes", "curious readers following Syscoin",
          "Lead with the change and who it affects. Give one short check a reader can make."),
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
# Starting points for an editor. They are not accounts or active authors.
STARTERS = [
    dict(name="Pip Sillinger", channels=["x"], series="Is it stuck?", learn=False,
         intro="I like charts that look broken. What’s in the queue?",
         audience="people who keep a block explorer open in another tab",
         voice="Start with a puzzling number. Ask the one question that changes the diagnosis. "
               "Keep the delivery dry and the sentences short. Say when the data can’t settle it."),
    dict(name="Jules Vega", channels=["reddit"], series="What would change your mind?", learn=False,
         intro="I bring the strongest objection I can find. What would change your mind?",
         audience="readers who like to test an argument",
         voice="Offer a working conclusion, then give the strongest objection a fair hearing. "
               "Say exactly what evidence would change the conclusion. Be warm, skeptical and specific."),
    dict(name="Mika Chen", channels=["instagram"], series="One picture, one puzzle", learn=False,
         intro="I draw one puzzle at a time. Make your guess before the last card.",
         audience="visual learners who like to guess before the reveal",
         voice="Think in panels. Follow one object and one plain sentence per card. "
               "Reveal the decisive detail on the last card. Keep the puzzle light and the claim precise."),
    dict(name="Ren Patel", channels=["discord"], series="One more clue", learn=False,
         intro="I’ll give you two clues. You tell me what happens next.",
         audience="builders who enjoy figuring things out together",
         voice="Give two clues and let the group predict what happens. Then change one condition. "
               "Be a patient host who welcomes more than one defensible answer."),
]
DDL = """
CREATE TABLE IF NOT EXISTS outreach_contributors(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, channels TEXT NOT NULL, series TEXT NOT NULL,
 intro TEXT NOT NULL DEFAULT '', ticker INTEGER NOT NULL DEFAULT 0,
 audience TEXT NOT NULL, voice TEXT NOT NULL, learn INTEGER NOT NULL,
 version INTEGER NOT NULL, updated_at REAL NOT NULL
);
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
    # Preserve an established default byline and its learned examples on upgrade.
    if not profiles["x"]["version"] and db.execute("""SELECT 1 FROM outreach_style_receipts s
            JOIN outreach_campaigns c ON c.id=s.campaign_id WHERE s.channel='x'
            AND json_extract(c.packet,'$.channel_styles.x.name')='Field notes'
            AND json_extract(c.packet,'$.channel_styles.x.contributor_id') IS NULL LIMIT 1""").fetchone():
        profiles["x"].update(name="Field notes", voice="Lead with one surprising distinction. "
                             "Give one short check a reader can make.")
    return profiles


def contributors(db):
    return [{**dict(row), "channels": json.loads(row["channels"]), "learn": bool(row["learn"]),
             "ticker": bool(row["ticker"])}
            for row in db.execute("SELECT * FROM outreach_contributors ORDER BY name COLLATE NOCASE,id")]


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
    # Named authors keep the same identity across renames. Historical channel
    # feeds (which had no author ID) retain their original name-based isolation.
    author = profile.get("id", "")
    channels = [profile["channel"]] if "channel" in profile else profile["channels"]
    rows = db.execute("""SELECT c.*, s.features FROM outreach_style_receipts s
        JOIN outreach_campaigns c ON c.id=s.campaign_id
        WHERE s.channel IN (SELECT value FROM json_each(?))
          AND coalesce(json_extract(c.packet,'$.channel_styles.' || s.channel || '.contributor_id'),'')=?
          AND (?!='' OR json_extract(c.packet,'$.channel_styles.' || s.channel || '.name')=?)
          AND (? IS NULL OR s.desk_id=?) AND c.status!='cancelled'
        ORDER BY s.approved_at DESC, s.rowid DESC""",
        (pack(channels), author, author, profile["name"], desk_id, desk_id))
    # An intervening hold removes a sample, not a slot in the history.
    samples = []
    for row in rows:
        if _fresh(db, path, row):
            samples.append(json.loads(row["features"]))
            if len(samples) == HISTORY:
                break
    return samples


def _bio(profile, override=""):
    from .outreach import ATTRIBUTION
    intro = override or profile.get("intro") or f"For {profile['audience'].removesuffix('.')}."
    name = profile["name"]
    credit = ATTRIBUTION if _name(name) == _name(ATTRIBUTION) else f"{name} · {ATTRIBUTION}"
    return f"{credit}. {intro}" + (" · $SYS" if profile.get("ticker") else "")


def _view(db, path, profile):
    from .outreach import CHANNELS
    samples = _patterns(db, path, profile)
    label = {"label": CHANNELS[profile["channel"]][0]} if "channel" in profile else {}
    return {**profile, **label, "bio": _bio(profile),
            "approved": len(samples), "lessons": _lessons(samples)}


def state(swarm):
    from .outreach import ATTRIBUTION
    with swarm._connection() as db:
        db.execute("BEGIN")
        return {"profiles": [_view(db, swarm.db_path, p) for p in settings(db).values()],
                "contributors": [_view(db, swarm.db_path, p) for p in contributors(db)],
                "starters": STARTERS, "attribution": ATTRIBUTION}


def _writing_field(raw, key, minimum, maximum):
    from .outreach import _copy
    value = _copy(raw.strip() if isinstance(raw, str) else raw, maximum, key, minimum)
    if key != "voice" and any(c in value for c in "\t\n\r"):
        raise ValueError("Only the writing direction may span several lines.")
    if re.search(r"\b(?:impersonate|pretend to be|undisclosed|unaffiliated|independent fan|official"
                 r"|hide (?:the |our )?(?:affiliation|attribution))\b", unicodedata.normalize("NFKC", value), re.I):
        raise ValueError("Use a transparent Syscoin education identity and a public writing direction.")
    return value


def _writing_fields(data):
    values = {}
    limits = {"name": (2, 42), "audience": (3, 100), "voice": (10, 360)}
    if "series" in data:
        limits["series"] = (0, 55)
    if "intro" in data:
        limits["intro"] = (0, 90)
    for key, (minimum, maximum) in limits.items():
        values[key] = _writing_field(data[key], key, minimum, maximum)
    values["learn"] = data["learn"]
    return values


def _name(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _conflict(current, version, changed):
    # Replay an identical lost save, never an edit based on stale settings.
    if current["version"] != version and (changed or current["version"] != version + 1):
        raise Conflict("This profile changed in another window. Refresh to compare before saving.")


def save_contributor(swarm, data):
    """Register a local editorial byline. Client IDs make create retries idempotent."""
    from . import contributor_desk
    from .outreach import ATTRIBUTION
    fields = {"id", "channels", "series", "name", "audience", "voice", "learn", "version"}
    if (not isinstance(data, dict) or set(data) - {"intro", "ticker"} != fields
            or type(data.get("ticker", False)) is not bool
            or not isinstance(data["id"], str) or not re.fullmatch("[a-f0-9]{32}", data["id"])
            or type(data["learn"]) is not bool or type(data["version"]) is not int or data["version"] < 0):
        raise ValueError("Choose a valid contributor and version.")
    channels = data["channels"]
    if (not isinstance(channels, list) or not 1 <= len(channels) <= len(DEFAULTS)
            or any(not isinstance(key, str) or key not in DEFAULTS for key in channels)
            or len(set(channels)) != len(channels)):
        raise ValueError("Choose at least one supported channel without duplicates.")
    values = _writing_fields(data)
    values["channels"] = [key for key in DEFAULTS if key in channels]
    ident, version = data["id"], data["version"]
    with swarm._connection(write=True) as db:
        roster = {p["id"]: p for p in contributors(db)}
        current = roster.get(ident)
        if not current and version:
            raise Conflict("I couldn’t find that contributor. Refresh the list.")
        values.setdefault("intro", current["intro"] if current else "")
        values["ticker"] = data.get("ticker", current["ticker"] if current else False)
        changed = not current or any(current[k] != v for k, v in values.items())
        if current:
            _conflict(current, version, changed)
        if changed:
            if _name(values["name"]) == _name(ATTRIBUTION):
                raise Conflict(f"{ATTRIBUTION} is reserved for the project. Choose a distinct contributor name.")
            names = [p["name"] for key, p in roster.items() if key != ident]
            names.extend(p["name"] for p in settings(db).values())
            if _name(values["name"]) in {_name(n) for n in names}:
                raise Conflict("That byline is already in use. Choose a distinct editorial name.")
            if current:
                contributor_desk.reset_changed_cards(db, current, values)
            db.execute("""INSERT INTO outreach_contributors
                (id,name,channels,series,intro,ticker,audience,voice,learn,version,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,channels=excluded.channels,series=excluded.series,intro=excluded.intro,
                ticker=excluded.ticker,audience=excluded.audience,
                voice=excluded.voice,learn=excluded.learn,version=excluded.version,updated_at=excluded.updated_at""",
                (ident, values["name"], pack(values["channels"]), values["series"], values["intro"], values["ticker"],
                 values["audience"], values["voice"], values["learn"], version + 1, time.time()))
            current = next(p for p in contributors(db) if p["id"] == ident)
        return {"contributor": _view(db, swarm.db_path, current)}


def save(swarm, data):
    if (not isinstance(data, dict) or set(data) != {"channel", "name", "audience", "voice", "learn", "version"}
            or not isinstance(data["channel"], str) or data["channel"] not in DEFAULTS
            or type(data["learn"]) is not bool or type(data["version"]) is not int or data["version"] < 0):
        raise ValueError("Choose one channel and its current profile.")
    values = _writing_fields(data)
    key, version = data["channel"], data["version"]
    with swarm._connection(write=True) as db:
        current = settings(db)[key]
        changed = any(current[k] != v for k, v in values.items())
        _conflict(current, version, changed)
        if changed:
            if any(_name(c["name"]) == _name(values["name"]) for c in contributors(db)):
                raise Conflict("A contributor already uses this name. Choose a distinct feed name.")
            db.execute("""INSERT INTO outreach_profiles (channel,name,audience,voice,learn,version,updated_at)
                VALUES (?,?,?,?,?,?,?) ON CONFLICT(channel) DO UPDATE SET
                name=excluded.name,audience=excluded.audience,voice=excluded.voice,learn=excluded.learn,
                version=excluded.version,updated_at=excluded.updated_at""",
                (key, values["name"], values["audience"], values["voice"], values["learn"], version + 1, time.time()))
        return {"profile": _view(db, swarm.db_path, settings(db)[key])}


def freeze(db, path, run_id, channels, author=None):
    """Select one writer's direction per channel. Never attach the desk notebook."""
    from . import contributor_desk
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
        profile = {**author, "channel": channel} if author else profiles[channel]
        byline = {}
        if author:
            # The byline is the editorial identity. A proposed account name,
            # public bio, owner checklist and private notes are not model input.
            card = contributor_desk.card(db, author["id"], channel)
            profile["voice"] = card["voice"] or profile["voice"]
            byline = {"contributor_id": author["id"], "series": author["series"],
                      "channel_version": card["version"]}
        frozen[channel] = {**byline, **{k: profile[k] for k in ("name", "voice", "audience", "version", "learn")},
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
    if not profile or not profile["learn"]:
        return
    if author_id := profile.get("contributor_id"):
        current = next((c for c in contributors(db) if c["id"] == author_id), None)
        if not current or not current["learn"] or channel not in current["channels"]:
            return
    elif not settings(db)[channel]["learn"]:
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
