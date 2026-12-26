"""Explicit provider HTML for one already-authorized human result or blank form."""
from dataclasses import dataclass

from . import app_mcp, org_store as store
from .agent_store import digest
from .org_apps import fields, request_id, require


def _stamp(access, tool, version, subject):
    if (not access.native and access.enabled and tool in access.install.views
            and (access.actor == "owner" or access.actor.startswith("human-"))
            and access.permits("invoke", tool)):
        return digest(["provider", access.authority, tool, version, subject])[:32]


def offer(access, item, tool, version, subject=None):
    """Annotate only the ordinary projection. Never contact a provider here."""
    if stamp := _stamp(access, tool, version, subject):
        item.update(provider_view=True, provider_stamp=stamp)


def shared(view, row, card):
    # The presenter can withdraw rendering without retracting the ordinary card.
    source = getattr(view.hub, "view_sources", {}).get((row["actor"], row["source"]))
    if source:
        access = view.hub.access(view.db, view.now, view.actor, row["app"])
        authority, version = source
        offer(access, card, card["tool"], version, ["card", card["stamp"], authority, row["source"]])


def check_form(access, data, session):
    """The form supplies input, never authority. Check again at the call boundary."""
    require(session and session.fields is None)
    stamp = _stamp(access, data["tool"], data["version"], None)
    require(stamp and data["provider_stamp"] == stamp)


def _current(db, now, hub, actor, data, session):
    from . import org_app_chat, org_app_results
    require(session and session.fields is None)
    require(isinstance(data.get("provider_stamp"), str) and len(data["provider_stamp"]) == 32)
    access = hub.target(db, now, actor, data)
    require(not access.native and access.enabled)
    common = "app revision provider_stamp "
    reply = dict(app=data["app"], revision=data["revision"])
    if "tool" in data:
        fields(data, common + "tool version", "form_ref")
        require(all(isinstance(data[k], str) and 1 <= len(data[k]) <= 128 for k in ("tool", "version")))
        check_form(access, data, session)
        org_app_chat.check_form(db, now, hub, actor, data)
        reply.update(tool=data["tool"], version=data["version"])
    else:
        if "event" in data:
            fields(data, common + "event stamp")
            event = store.integer(data["event"], 1, 2**63-1, "message")
            row = next(org_app_chat._rows(db, "c.event=%s", (event,)), None)
            card = row and org_app_chat._View(db, now, hub, actor).card(row)
            require(card and card.get("provider_view") and card["app"] == data["app"]
                    and card["revision"] == data["revision"] and card["stamp"] == data["stamp"])
            item = card
            _, version = hub.view_sources[row["actor"], row["source"]]
        else:
            fields(data, common + "source")
            key = request_id({"request_id": data["source"]})
            item = org_app_results._receipt(access, org_app_results.saved(db, actor, key))
            require(item.get("provider_view"))
            version = item["version"]
        require(item["provider_stamp"] == data["provider_stamp"])
        reply.update(tool=item["tool"], version=version, summary=item["summary"], data=item["data"])
    return access.install.server, reply


def prepare(db, now, hub, actor, data, session):
    server, reply = _current(db, now, hub, actor, data, session)
    if data["action"] == "view_check":
        return {"current": True}
    return View(server, reply["tool"], reply["version"], data)


@dataclass(frozen=True, repr=False)
class View:
    server: dict
    tool: str
    version: str
    data: dict

    def resolve(self, session):
        # Both the resource read and discovery run outside workspace locks.
        def current():
            with session.transaction() as (db, now, hub):
                return _current(db, now, hub, session.actor, self.data, session)[1]

        checked = False
        def before_read():
            nonlocal checked
            current()
            checked = True
            return True

        options = {"form": True} if "tool" in self.data else {}
        try:
            html = app_mcp.read_view(self.server, self.tool, self.version, before_read=before_read, **options)
            require(checked and isinstance(html, str) and html)
        except Exception:
            raise store.Conflict("The provider view is unavailable. Use the standard view.") from None
        return dict(current(), html=html)
