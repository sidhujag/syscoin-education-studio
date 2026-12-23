"""Two fixed Calendar reads for an authenticated worker. Only the API uses Google."""
from dataclasses import replace
import re
import time

from . import cloud_calendar, cloud_captions, cloud_invitation_reader as display, cloud_meet_host
from . import org_attendance, org_invited, org_store as store


def _host(service):
    grant = cloud_meet_host.current(service)
    if not grant:
        raise PermissionError()
    return grant[0]


def handle(service, action, oidc):
    """The route authenticates this request, release and purpose before entry."""
    from google.auth.identity_pool import SubjectTokenSupplier

    if action not in ("invitations", "meet"):
        raise ValueError("Unknown Calendar request.")
    source = service.calendar_reader
    if not source or not isinstance(oidc, str) or not re.fullmatch(r"[!-~]+", oidc):
        raise PermissionError()

    class Subject(SubjectTokenSupplier):
        def get_subject_token(self, context, request):
            return oidc

    # Never put the request's subject or Google session on the shared Service.
    reader = display.Reader(service, source.reader, source.provider)
    if reader.binding != source.binding:
        raise PermissionError()

    def current():
        if service.calendar_reader is not source or service.config is not reader.config:
            raise PermissionError()

    binding = _host(service) if action == "meet" else None
    with display._session(reader.reader, reader.provider, supplier=Subject()) as session:
        if action == "invitations":
            reader.session = session
            reader.tick(service, valid=current)
            # The existing claim and snapshot, including any failure, live in Postgres.
            return {"binding": reader.binding}
        path = service.swarm.db_path
        calendar = cloud_calendar.Calendar(reader.owner, path, reader=reader, config=service.config, session=session)
        checked, replies = int(time.time()), []
        # The authenticated API and the connector share the receipt. Neither
        # side accepts a request to extend a visit on the other's word alone.
        with store.database(path) as db:
            active = org_attendance.following(db, checked)
        events = calendar.poll(checked, replies=replies, following=active)

    # The worker reopens the local contacts. No mailbox or other guests cross
    # the bridge. Keep just the current eligible admission and reply proofs.
    visits, targets = {}, []
    if events or replies:
        with store.database(path) as db:
            for actor, i in cloud_calendar.approved(db, service, events, exporting=True).items():
                visits[actor] = dict(room=i.room, link=i.link, start=i.start, end=i.end,
                                     organizer=cloud_captions._label(i.organizer), binding=i.binding)
                if i.scheduled:
                    visits[actor]["scheduled"] = i.scheduled
            boxes = org_invited.mailboxes(db) if replies else {}
            for row in replies:
                actor = row["actor"]
                if actor in boxes and boxes[actor][0] == row["address"]:
                    targets.append(dict(actor=actor, mailbox=boxes[actor][1], origin=row["origin"],
                                        title=row["title"], at=row["at"], ends=row["ends"], binding=row["binding"]))
    current()
    if _host(service) != binding or not checked <= int(time.time()) < checked + org_attendance.FRESH:
        raise PermissionError()
    return dict(binding=binding, calendar=reader.binding, checked=checked, visits=visits, replies=targets)


class _Calendar:
    """Preserve the watcher's generation, complete-read and reply handling."""
    session = None

    def __init__(self, reader, binding, valid):
        self.reader, self.binding, self.valid = reader, binding, valid

    def poll(self, now, *, replies, following=None):
        replies.clear()
        self.valid()
        page = self.reader.request("meet")
        # Allow five seconds of clock skew. The read must belong to this
        # request, and latency must not extend the existing attendance window.
        checked, returned = page["checked"], int(time.time())
        if (page["binding"] != self.binding or page["calendar"] != self.reader.binding
                or type(checked) is not int or not now - 5 <= checked <= returned + 5
                or returned - min(checked, now) >= org_attendance.FRESH):
            raise PermissionError()
        if not page["visits"] and not page["replies"]:
            self.valid()
            return {}
        visits, targets = {}, []
        with store.database(self.reader.workspace) as db:
            contacts = cloud_calendar.contacts(db, config=self.reader.config) if page["visits"] else {}
            for actor, row in page["visits"].items():
                if actor in contacts:
                    i = cloud_calendar.Invitation(actor, row["room"], row["link"], row["start"], row["end"],
                                                  contacts[actor], organizer=row["organizer"])
                    if i.binding != row["binding"]:
                        continue
                    if "scheduled" in row:
                        permit = (following or {}).get((actor, i.room))
                        if (not permit or permit["scheduled"] != row["scheduled"]
                                or permit["binding"] != i.binding):
                            continue
                        i = replace(i, scheduled=permit["scheduled"],
                            end=min(i.end, permit["ceiling"], now + org_attendance.FRESH))
                    visits[actor] = i
            if page["replies"]:
                boxes = org_invited.mailboxes(db)
                for row in page["replies"]:
                    actor = row["actor"]
                    if actor in boxes and boxes[actor][1] == row["mailbox"]:
                        targets.append(dict(actor=actor, sender=self.reader.owner, address=boxes[actor][0],
                                            origin=row["origin"], title=row["title"],
                                            at=row["at"], ends=row["ends"], binding=row["binding"]))
        self.valid()
        replies.extend(targets)
        return visits


class _Reader(display.Reader):
    def tick(self, service):
        if self.request("invitations") != {"binding": self.binding}:
            raise PermissionError()

    def bridge_calendar(self, binding, valid):
        return _Calendar(self, binding, valid)


def attach(service, request):
    """Install once on the external worker before its scheduling threads start."""
    source = service.calendar_reader
    if source is not None:
        reader = _Reader(service, source.reader, source.provider)
        reader.workspace = service.swarm.db_path
        reader.request = request
        service.calendar_reader = reader
        service.swarm.org_calendar = reader.member
