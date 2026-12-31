"""Synthetic Calendar events; no contact authority or network."""
from datetime import datetime, timezone



NOW=1800000000
OWNER="owner@example.invalid"
MEMBER="engineering"
OTHER="coordinator"
GUEST="guest@example.invalid"
LINK="https://meet.google.com/abc-defg-hij"


def when(t):
    return dict(dateTime=datetime.fromtimestamp(t,timezone.utc).isoformat())


def guest(name=MEMBER,status="needsAction"):
    return dict(email=name+"@example.invalid",responseStatus=status)


def event(**changes):
    return dict(dict(id="private-event",summary="Project   review",start=when(NOW-10),end=when(NOW+600),
                     hangoutLink=LINK,status="confirmed",organizer=dict(email=OWNER.upper()),
                     attendees=[guest(),guest("guest")]),**changes)
