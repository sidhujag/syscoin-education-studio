"""Channel membership, independent of operator identities and administration."""
from base64 import b64encode
from functools import lru_cache
from hashlib import sha256
import re
import time

from . import org_store as store, org_people, organization


def resolve(path):
    # Several requests on the same socket can authenticate against one
    # committed workspace revision. A channel always rechecks its own grant
    # inside the transaction that reads or posts the actual message.
    @lru_cache(maxsize=512)
    def current(address, revision):
        with store.database(path) as db:
            return org_people.identity(db, address)

    return lambda address: current(address, path.revision())


def actor(user, service):
    if user.role == "participant":
        return user.email
    if user.role == "viewer" and getattr(service.identity, "participant", None):
        return service.identity.participant(sha256(user.email.encode("ascii")).hexdigest())
    return None


def _previews(db, path, visible):
    """Only explicitly shared owner posts already visible in this channel stay."""
    from . import cloud_media, org_arrival_media, org_channel_media
    marked = org_channel_media.marked(db, visible)
    if not marked:
        return
    ids = {row[0] for row in db.execute("""SELECT id FROM org_events WHERE member_id='owner'
        AND kind='group' AND id = ANY(%s)""", (sorted(marked),))}
    if not ids:
        return
    for event, slot, mime, size, preview in org_arrival_media._rows(path, sorted(ids)):
        if (event not in ids or type(slot) is not int or not 0 <= slot < cloud_media.MAX_FILES
                or mime not in org_arrival_media.VISUAL or not 0 < size <= cloud_media.MAX_MESSAGE
                or not preview or len(preview) > cloud_media.MAX_PREVIEW):
            continue
        raw = bytes(preview)
        if cloud_media._valid("image/jpeg", raw) and raw.endswith(b"\xff\xd9"):
            yield event, dict(slot=slot, mime=mime, preview=sha256(raw).hexdigest()), raw


def _read_preview(db, path, now, who, data):
    from . import cloud_media, org_people_view
    if (not isinstance(data, dict) or set(data) != {"group_id", "event", "slot", "preview"}
            or not isinstance(data["preview"], str) or not re.fullmatch("[0-9a-f]{64}", data["preview"])):
        raise ValueError("Choose a channel preview.")
    slot = store.integer(data["slot"], 0, cloud_media.MAX_FILES-1, "attachment")
    event = org_people_view.verify_reply(db, now, who, data["group_id"], data["event"])
    for _, info, raw in _previews(db, path, [event]):
        if info["slot"] == slot and info["preview"] == data["preview"]:
            return dict(data=b64encode(raw).decode("ascii"))
    raise store.Conflict("Reopen the channel to choose an available preview.")


def route(service, user, op, data, member, *, current=None):
    from . import org_people_chat, org_people_view, org_interactive, org_files, cloud_media
    who = actor(user, service)
    if not who:
        raise PermissionError()
    def authorize(now):
        if now >= user.expires_at or current is not None and not current():
            raise PermissionError()

    path = service.swarm.db_path
    with store.database(path, write=op in ("channel-post","channel-upload"),
                        current_media=op in ("channel-read","channel-preview","channel-file")) as db:
        now = int(time.time())
        authorize(now)
        if op == "channel-list" and not member and not (set(data) - {"before"}):
            result = org_people_view.overview(db, now, who, before=data.get("before"),
                                              apps=getattr(service, "apps", None))
        elif op == "channel-upload" and not member:
            group=store.integer(data["group_id"],1,2**63-1,"group")
            grant=org_people_view._channel(db,who,group)
            from . import org_groups
            if org_groups.groups(db,now,[group]).get(group,{}).get("archived",True):
                raise store.Conflict("Restore the channel before sharing files.")
            result=cloud_media.upload_document(db,{k:v for k,v in data.items() if k!="group_id"},
                                               org_files.participant_uploader(who,grant))
            authorize(int(time.time()))
            return result
        elif op == "channel-post" and not member:
            result = org_people_chat.post(db, now, who, data)
            # Recheck before the writer commits, not after a successful post.
            authorize(int(time.time()))
            return result
        elif op == "channel-read" and re.fullmatch(r"group:[1-9][0-9]{0,17}", member):
            result = org_people_view.conversation(db, now, who, int(member[6:]),
                                                  before=organization._cursor(data,"before"),
                                                  root=organization._cursor(data,"root"))
            posts = {item["id"]: item for item in result["items"]}
            if "root" in result:
                posts[result["root"]["id"]] = result["root"]
            if (apps := getattr(service, "apps", None)) and (getattr(apps, "path", True) or org_interactive.available(db)):
                from . import org_app_chat
                org_app_chat.decorate(db, now, apps, who, posts.values())
            for event, info, _ in _previews(db, path, posts):
                posts[event].setdefault("previews", []).append(info)
            org_files.describe(db,posts.values())
        elif op == "channel-file" and not member:
            if set(data)!={"group_id","event","slot","part","sha256"}:
                raise ValueError("Choose a channel file.")
            from . import pg_org, client_files
            event=store.integer(data["event"],1,2**63-1,"message")
            slot=store.integer(data["slot"],0,client_files.MAX_FILES-1,"attachment")
            part=store.integer(data["part"],0,(client_files.MAX_MESSAGE-1)//client_files.CHUNK,"part")
            pg_org.fence(db,"media",event,shared=True)
            org_people_view.verify_reply(db,now,who,data["group_id"],event)
            item=dict(id=event,kind="group")
            org_files.describe(db,[item])
            result=org_files.read(db,event,slot,part,data["sha256"],item.get("files",[]))
        elif op == "channel-preview" and not member:
            result = _read_preview(db, path, now, who, data)
        else:
            raise ValueError("Select a channel.")
    authorize(int(time.time()))
    return result


def audience(db, page, items):
    """Label people on the owner's authorized page without sharing email."""
    from . import org_portraits
    group = page["group"]
    if group:
        people = org_portraits.people(db, group["id"])
        if people:
            group["people"] = people
        ids = {item["member_id"] for item in items}
        for item in items:
            ids.add(item.get("reply", {}).get("member_id"))
            info = item.get("discussion", {})
            ids.add(info.get("member_id"))
            ids.update(info.get("participants", ()))
        for change in group.get("changes", ()):
            ids.update(change.get("members", ()))
        if names := org_people.names(db, ids):
            page["names"] = names
