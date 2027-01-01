"""Authorized app refresh hints in actual local and independent signed workspaces."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_arrival, app_mcp, cloud_apps, cloud_identity, cloud_people
from studio import org_app_chat, org_apps, org_chat, org_people
from tests.peer_workspace import peer_workspace
from tests.app_pg_observe import measured_read, indexes, advance_identity
from tests.test_studio_apps import ANSWER, CALL, GRANT, REQ, TOOL, reviewed_preference, commit_identity


class Refresh:
    def test_empty_external_installations_skip_retained_form_witnesses(self):
        from studio import agent_chat, app_native
        from studio.agent_store import digest

        with peer_workspace() as w:
            worker=w.agents[0]
            chat=agent_chat.Client(worker,w.transport)
            room=chat.create("Shared forms",operation="archive-form-room")["group_id"]
            with w.db(write=True) as db:
                guest = org_people.change(db,w.now,dict(action="add",group_id=room,revision=1,
                    email="reader@example.invalid",name="Human Reader"),owner="owner@example.invalid")["id"]
                rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
                root=org_chat.post(db,w.now,dict(group_id=room,revision=rev,body="Can you share the form?",
                    mentions=[w.members[0]]))["event_id"]
            key = "agent:" + agent_arrival.public_key(worker)
            config = w.root/"apps.json"
            entry=dict(id="forms",name="Form",description="Optional form.",provider="Local fixture",
                       revision="1",server=dict(command=["/opt/test-fixture"]),
                       access={"owner":GRANT,guest:GRANT,key:GRANT})
            config.write_text(json.dumps(dict(installations=[entry])))
            w.service.apps=w.service.swarm.org_apps=org_apps.Hub(config)
            apps=agent_apps.Client(worker,w.transport)
            dest=dict(thread=f"group:{room}",root=root)
            with (patch.object(cloud_apps,"time",SimpleNamespace(time=lambda:w.now)),
                  patch.object(app_mcp,"discovery",return_value=[dict(TOOL,version="a"*64)]),
                  patch.object(app_mcp,"invoke",side_effect=AssertionError("No provider call"))):
                app,=apps.catalog()["items"]
                app=apps.preferences(app,enabled=True)
                tool,=apps.tools(app)["items"]
                preview=apps.preview_form(app,apps.describe(app,tool),dict(dest,reply_to=root))
                request=agent_apps.request_id()
                form=apps.share(preview,mode="form",request_id=request)
                self.assertEqual(apps.share(preview,mode="form",request_id=request),form)
                self.assertEqual(apps.shared(dest)["items"],[form])
                interactive=chat.interactive(chat.get(room),dict(title="Choose",text="Release update.",
                    data={"status":"ready"},receiver=w.members[0],expires=w.now+3600,
                    actions=[dict(id="choose",label="Choose",inputSchema=dict(type="object",
                        properties={"note":dict(type="string")},required=["note"],additionalProperties=False))]),
                    operation="interactive-stamp")["event_id"]

                def stamps(witnesses):
                    with w.db() as db:
                        original=org_app_chat._form_keys
                        with patch.object(org_app_chat,"_form_keys",wraps=original) as keys:
                            hub=w.service.apps.read()
                            owner=org_app_chat.stamp(db,w.now,hub,"owner",None)
                            channel=org_app_chat.channel_stamps(db,w.now,hub,guest,[
                                dict(id=room,joined_after=org_app_chat._stay(db,guest,room))])[room]
                        latest=form["event"] if witnesses else interactive
                        seq=db.execute("SELECT seq FROM org_app_cards WHERE event=%s",(latest,)).fetchone()[0]
                        expected=tuple(digest([hub.policy(db,w.now,actor),seq]+witnesses)
                                       for actor in ("owner",guest))
                        self.assertEqual((owner,channel),expected)
                        return (owner,channel),keys.call_count

                current,count=stamps([[[w.members[0],"forms"]]])
                self.assertEqual(count,2)
                config.write_text(json.dumps(dict(installations=[])))
                retired,count=stamps([])
                self.assertNotEqual(retired,current)
                self.assertEqual(count,0)
                # Native adapters cannot back a shared external blank form.
                w.service.apps=w.service.swarm.org_apps=org_apps.Hub(config,native=app_native.registry())
                self.assertEqual(stamps([]),(retired,0))
                # A different current installation cannot make the retired
                # form current again. Its absence of cards is a bounded seek,
                # not another pass through historical thread/author keys.
                other=dict(entry,id="other",name="Other form")
                config.write_text(json.dumps(dict(installations=[other])))
                unrelated,count=stamps([])
                self.assertEqual(count,0)
                with w.db(write=True) as db:
                    db.execute("DROP INDEX org_app_updates")
                self.assertEqual(stamps([]),(unrelated,0))
                with w.db() as db:
                    self.assertNotIn("org_app_updates",dict(indexes(db)))
                with w.db(write=True) as db:
                    org_app_chat._install(db)
                self.assertEqual(stamps([]),(unrelated,0))
                self.assertEqual(apps.shared(dest)["items"],[])
                self.assertEqual([item["event"] for item in apps.shared(dict(dest,root=0))["items"]],[interactive])
                with w.db() as db:
                    self.assertTrue(db.execute("SELECT 1 FROM org_app_posts WHERE event=%s AND request=%s",
                                               (form["event"],request)).fetchone())
                    self.assertTrue(db.execute("SELECT 1 FROM org_app_cards WHERE event=%s AND mode='form'",
                                               (form["event"],)).fetchone())
                # The original non-managed installation can be restored from
                # the same config; the current form again affects the stamp.
                config.write_text(json.dumps(dict(installations=[entry])))
                restored,count=stamps([[[w.members[0],"forms"]]])
                self.assertEqual(restored,current)
                self.assertEqual(count,2)

    def test_signed_shared_pages_reuse_one_current_history_roster(self):
        from studio import org_agent_history, org_roster
        try:
            from httpx2 import HTTPStatusError
        except ImportError:
            from httpx import HTTPStatusError

        with peer_workspace() as w:
            with w.db(write=True) as db:
                room = org_chat.change(db,w.now,dict(action="create_group",title="Shared forms",
                    members=["coordinator",w.members[0]]))["group_id"]
                hidden = org_chat.change(db,w.now,dict(action="create_group",title="Other forms",
                    members=["coordinator",w.members[1]]))["group_id"]
                guest = org_people.change(db,w.now,dict(action="add",group_id=room,revision=1,
                    email="reader@example.invalid",name="Human Reader"),owner="owner@example.invalid")["id"]
                # Unrelated active people must not be reread for every card.
                db.executemany(org_roster._INSERT, ((f"other-{i:05d}","coordinator","studio","staff",
                    f"Unrelated {i:05d}","Reviewer","Global","","",w.now) for i in range(4096)))
            service = w.service
            identities = dict(owner=cloud_identity.Principal("owner@example.invalid","owner",2**60,0),
                              guest=cloud_identity.Principal(guest,"participant",2**60,0))
            service.identity = commit_identity(service,lambda token, **kw: identities.get(token))
            worker = w.agents[0]
            key = "agent:" + agent_arrival.public_key(worker)
            config = w.root/"apps.json"
            entry=dict(id="forms",name="Form",description="Optional form.",provider="Local fixture",
                       revision="1",server=dict(command=["/opt/test-fixture"]),
                       access={"owner":GRANT,guest:GRANT,key:GRANT})
            config.write_text(json.dumps(dict(installations=[entry])))
            service.apps=service.swarm.org_apps=org_apps.Hub(config)
            target=dict(app="forms",revision=org_apps.Installation.configured(entry).profile["revision"])
            client=agent_apps.Client(worker,w.transport)
            version="a"*64
            def api(data,token="owner"):
                return cloud_apps.portal(service,token,identities[token],data)
            def dest(group):
                return dict(thread=f"group:{group}",root=0)
            def form_source(token):
                tool=api(dict(action="describe",tool=TOOL["name"],version=version,**target),token)["item"]
                return tool.get("form_source",f"form:{version}:{TOOL['name']}")
            def post(group,source,token="owner"):
                fields=dict(source=source,destination=dest(group),**target)
                preview=api(dict(action="preview",**fields),token)
                return api(dict(action="share",mode="form",stamp=preview["stamp"],
                    request_id=preview["post_id"],**fields),token)["item"]

            with (patch.object(cloud_apps,"time",SimpleNamespace(time=lambda:w.now)),
                  patch.object(app_mcp,"discovery",return_value=[dict(TOOL,version=version)]),
                  patch.object(app_mcp,"invoke",side_effect=AssertionError("No provider call")) as invoke):
                for token in ("owner","guest"):
                    api(reviewed_preference(api,target,token,enabled=True),token)
                app,=client.catalog()["items"]
                client.preferences(app,enabled=True,subscribed=True)
                source,other=form_source("owner"),form_source("guest")
                owners,guests=[],[]
                for i in range(14):
                    owners.append(post(room,source))
                    if i in (2,10):
                        guests.append(post(room,other,"guest"))
                inaccessible=post(hidden,source)["event"]
                expected=sorted([c["event"] for c in owners+guests],reverse=True)

                def measured(read):
                    with patch.object(org_agent_history,"_names",wraps=org_agent_history._names) as names:
                        page=read()
                    # One history roster, plus the existing group discussion roster.
                    self.assertLessEqual(names.call_count,2)
                    return page
                first=measured(lambda:client.shared(dest(room)))
                second=measured(lambda:client.shared(dest(room),cursor=first["next"]))
                self.assertEqual([c["event"] for c in first["items"]+second["items"]],expected)
                self.assertEqual({c["author"] for c in first["items"]},{"Owner","Human Reader"})
                self.assertIsNone(second["next"])
                updates=measured(client.updates)
                self.assertTrue(updates["items"])
                self.assertTrue(set(c["event"] for c in updates["items"])<=set(expected))
                self.assertNotIn(inaccessible,{c["event"] for c in updates["items"]})
                with self.assertRaises(HTTPStatusError):
                    client.shared(dest(hidden))
                client.preferences(app,enabled=False)
                disabled=measured(lambda:client.shared(dest(room)))
                self.assertEqual([c["event"] for c in disabled["items"]],expected[:12])
                self.assertFalse(any(c.get("can_fill") for c in disabled["items"]))
                client.preferences(app,enabled=True)
                with w.db(write=True) as db:
                    rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
                    org_people.change(db,w.now,dict(action="remove",id=guest,group_id=room,revision=rev),
                                      owner="owner@example.invalid")
                current=measured(lambda:client.shared(dest(room)))
                self.assertEqual([c["event"] for c in current["items"]],
                                 sorted([c["event"] for c in owners],reverse=True)[:12])
                self.assertTrue(all(c["author"]=="Owner" for c in current["items"]))
                with w.db(write=True) as db:
                    rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
                    org_chat.change(db,w.now,dict(action="remove_group",group_id=room,revision=rev,
                                                  members=[w.members[0]]))
                with self.assertRaises(HTTPStatusError) as removed:
                    client.shared(dest(room))
                self.assertEqual(removed.exception.response.status_code,409)
                invoke.assert_not_called()

    def test_signed_updates_across_distinct_discussion_roots_measure_roster_projection(self):
        from studio import org_agent_history, org_roster
        try:
            from httpx2 import HTTPStatusError
        except ImportError:
            from httpx import HTTPStatusError

        with peer_workspace() as w:
            with w.db(write=True) as db:
                room = org_chat.change(db,w.now,dict(action="create_group",title="Shared forms",
                    members=["coordinator",w.members[0]]))["group_id"]
                hidden = org_chat.change(db,w.now,dict(action="create_group",title="Other forms",
                    members=["coordinator",w.members[1]]))["group_id"]
                guest = org_people.change(db,w.now,dict(action="add",group_id=room,revision=1,
                    email="reader@example.invalid",name="Human Reader"),owner="owner@example.invalid")["id"]
            service = w.service
            identities = dict(owner=cloud_identity.Principal("owner@example.invalid","owner",2**60,0),
                              guest=cloud_identity.Principal(guest,"participant",2**60,0))
            service.identity = commit_identity(service,lambda token, **kw: identities.get(token))
            worker = w.agents[0]
            key = "agent:" + agent_arrival.public_key(worker)
            config = w.root/"apps.json"
            entry=dict(id="forms",name="Form",description="Optional form.",provider="Local fixture",
                       revision="1",server=dict(command=["/opt/test-fixture"]),
                       access={"owner":GRANT,guest:GRANT,key:GRANT})
            config.write_text(json.dumps(dict(installations=[entry])))
            service.apps=service.swarm.org_apps=org_apps.Hub(config)
            target=dict(app="forms",revision=org_apps.Installation.configured(entry).profile["revision"])
            client=agent_apps.Client(worker,w.transport)
            version="a"*64
            def api(data,token="owner"):
                return cloud_apps.portal(service,token,identities[token],data)
            def dest(group):
                return dict(thread=f"group:{group}",root=0)
            def form_source(token):
                tool=api(dict(action="describe",tool=TOOL["name"],version=version,**target),token)["item"]
                return tool.get("form_source",f"form:{version}:{TOOL['name']}")
            def post(group,source,token="owner",root=0):
                fields=dict(source=source,destination=dict(thread=f"group:{group}", root=root),**target)
                preview=api(dict(action="preview",**fields),token)
                return api(dict(action="share",mode="form",stamp=preview["stamp"],
                    request_id=preview["post_id"],**fields),token)["item"]

            with (patch.object(cloud_apps,"time",SimpleNamespace(time=lambda:w.now)),
                  patch.object(app_mcp,"discovery",return_value=[dict(TOOL,version=version)]),
                  patch.object(app_mcp,"invoke",side_effect=AssertionError("No provider call")) as invoke):
                for token in ("owner","guest"):
                    api(reviewed_preference(api,target,token,enabled=True),token)
                app,=client.catalog()["items"]
                client.preferences(app,enabled=True,subscribed=True)
                source,other=form_source("owner"),form_source("guest")
                owners=[]
                for i in range(12):
                    with w.db(write=True) as db:
                        rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
                        root=org_chat.post(db,w.now,dict(group_id=room,revision=rev,body="Fictional branch "+str(i)))["event_id"]
                    owners.append(post(room,source,root=root))
                inaccessible=post(hidden,source)["event"]
                expected={c["event"] for c in owners}

                def measured(density):
                    full=[]
                    original=org_agent_history._names
                    def observed(db, **kwargs):
                        names=original(db, **kwargs)
                        if kwargs.get("ids") is None:
                            full.append(len(names)-1)
                        return names
                    with patch.object(org_agent_history,"_names",side_effect=observed):
                        page=client.updates()
                    self.assertEqual(set(c["event"] for c in page["items"]),expected)
                    self.assertNotIn(inaccessible,{c["event"] for c in page["items"]})
                    self.assertEqual(len({c["destination"]["root"] for c in page["items"]}),12)
                    self.assertTrue(all(c["author"]=="Owner" for c in page["items"]))
                    print("APP_DISTINCT_ROOT_ROSTER",density,len(full),sum(full),full,flush=True)
                    return page,full

                before,small=measured(0)
                with w.db(write=True) as db:
                    db.executemany(org_roster._INSERT, ((f"other-{i:05d}","coordinator","studio","staff",
                        f"Unrelated {i:05d}","Reviewer","Global","","",w.now) for i in range(4096)))
                after,dense=measured(4096)
                self.assertEqual(before,after)
                self.assertEqual(len(small),len(dense))
                self.assertEqual(len(dense),1)
                self.assertEqual(sum(dense)-sum(small),4096)
                invoke.assert_not_called()

    def test_older_form_author_withdrawal_is_visible_to_existing_readers(self):
        with peer_workspace() as w:
            service = w.service
            with w.db(write=True) as db:
                rooms = []
                # The recipient reads two rooms; a third room is not invited.
                for title in ("Visible form", "Quiet results", "Uninvited form", "Visible older branch"):
                    room = org_chat.change(db, w.now, dict(action="create_group", title=title,
                                           members=["coordinator", w.members[0]]))["group_id"]
                    rooms.append(room)
                guest_id = org_people.change(db, w.now, dict(action="add", group_id=rooms[0],
                    revision=1, email="reader@example.org", name="Human Reader"),
                    owner="owner@example.org")["id"]
            owner = cloud_identity.Principal("owner@example.org", "owner", 2**60, 0)
            guest = cloud_identity.Principal(guest_id, "participant", 2**60, 0)
            identities = dict(owner=owner, guest=guest)
            service.identity = commit_identity(service,lambda token, **kw: identities.get(token))
            key = "agent:" + agent_arrival.public_key(w.agents[0])
            config = w.root / "apps.json"
            long_name, long_title = "a"*128, "😀"*200
            bare_names = ("b"*127+"a", "b"*127+"b")
            names = [TOOL["name"],long_name,*bare_names]
            grant = dict(GRANT,invoke=names,present=names)
            entry = dict(id="resources", name="Room finder", description="Search meeting rooms.",
                         provider="Building team", revision="1", server=dict(command=["/opt/test-fixture"]),
                         access={"owner":grant, guest_id:grant, key:grant})
            config.write_text(json.dumps(dict(installations=[entry, dict(entry,id="other",name="Other rooms")])))
            service.apps = service.swarm.org_apps = org_apps.Hub(config)
            target = dict(app="resources", revision=org_apps.Installation.configured(entry).profile["revision"])
            other = dict(app="other", revision=org_apps.Installation.configured(dict(entry,id="other",name="Other rooms")).profile["revision"])
            version = "a"*64
            client = agent_apps.Client(w.agents[0], w.transport)

            def api(data, token="owner"):
                return cloud_apps.portal(service, token, identities[token], data)

            def destination(room):
                return dict(thread=f"group:{room}", root=0)

            def post(room, source, mode, *, token="owner", root=0):
                fields = dict(source=source, destination=dict(destination(room),root=root), **target)
                preview = api(dict(action="preview", **fields),token)
                return api(dict(action="share", mode=mode, stamp=preview["stamp"],
                                request_id=preview["post_id"], **fields),token)["item"]

            def stamps():
                page = cloud_people.route(service, guest, "channel-list", {}, "")
                result = {c["id"]: c["app_revision"] for c in page["channels"]}
                with w.db() as db:
                    hub = service.apps.read()
                    self.assertEqual(result, {room:org_app_chat.stamp(db,w.now,hub,guest_id,room)
                                              for room in result})
                    owner_stamp = org_app_chat.stamp(db,w.now,hub,"owner",None)
                self.assertEqual(set(result),{rooms[0],rooms[1],rooms[3]})
                return result, owner_stamp

            def human_cards():
                return [m["app_card"] for m in cloud_people.route(service,guest,"channel-read",{},
                        destination(rooms[0])["thread"])["items"] if "app_card" in m]

            calls = []
            def invoke(server, name, ver, args, *, before_call):
                if before_call() is False:
                    raise app_mcp.Rejected()
                calls.append((name,ver,args))
                return ANSWER

            with (patch.object(cloud_apps,"time",SimpleNamespace(time=lambda:w.now)),
                  patch.object(cloud_people,"time",SimpleNamespace(time=lambda:w.now)),
                  patch.object(app_mcp,"discovery",return_value=[dict(TOOL,version=version),
                      dict(TOOL,name=long_name,title=long_title,version=version),
                      *(dict(TOOL,name=n,title=n,version=version) for n in bare_names)]),
                  patch.object(app_mcp,"invoke",side_effect=invoke)):
                api(reviewed_preference(api,target,enabled=True))
                api(reviewed_preference(api,target,"guest",enabled=True),"guest")
                app = next(a for a in client.catalog()["items"] if a["id"]==target["app"])
                client.preferences(app,enabled=True)
                tool = api(dict(action="describe",**target,tool=TOOL["name"],version=version))["item"]
                source = tool.get("form_source",f"form:{version}:{TOOL['name']}")
                form = post(rooms[0], source, "form")
                post(rooms[2], source, "form")
                for room in (rooms[1],rooms[3]):
                    prejoin = post(room, source, "form")
                    with w.db(write=True) as db:
                        self.assertEqual(org_people.change(db,w.now,dict(action="add",group_id=room,
                            revision=1,email="reader@example.org",name="Human Reader"),
                            owner="owner@example.org")["id"],guest_id)
                    if room == rooms[3]:
                        visible_older = post(room,source,"form")
                    # A newer reply is in an older, inaccessible discussion.
                    post(room,source,"form",root=prejoin["event"])
                api(dict(CALL,**target,version=version))
                snapshot = post(rooms[0], REQ, "snapshot")
                post(rooms[1], REQ, "snapshot")
                latest_branch = post(rooms[3], REQ, "snapshot")
                def branch_cards():
                    return [m["app_card"]["event"] for m in cloud_people.route(service,guest,"channel-read",{},
                            destination(rooms[3])["thread"])["items"] if "app_card" in m]
                self.assertEqual(set(branch_cards()),{visible_older["event"],latest_branch["event"]})
                previous, owner_previous = stamps()
                cards = client.shared(destination(rooms[0]))["items"]
                self.assertEqual([c["event"] for c in cards],[snapshot["event"],form["event"]])
                self.assertTrue(cards[-1]["can_fill"])
                self.assertEqual({c["event"] for c in human_cards()},{form["event"],snapshot["event"]})
                # Changes to the other app and author-only Pin/Follow never
                # change the reader's actual card or require a chat refresh.
                api(reviewed_preference(api,other,enabled=True))
                api(reviewed_preference(api,target,pinned=True,subscribed=True))
                self.assertEqual(stamps()[0],previous)
                api(reviewed_preference(api,target,enabled=False))
                current, owner_current = stamps()
                self.assertEqual(current[rooms[1]],previous[rooms[1]])
                self.assertEqual(branch_cards(),[latest_branch["event"]])
                self.assertNotEqual(current[rooms[3]],previous[rooms[3]])
                self.assertNotEqual(owner_current,owner_previous)
                self.assertEqual(client.shared(destination(rooms[0]))["items"],[cards[0]])
                self.assertEqual([c["event"] for c in human_cards()],[snapshot["event"]])
                self.assertRaises(ValueError,client.current_form,cards[-1])
                self.assertEqual(len(calls),1)
                self.assertNotEqual(current[rooms[0]],previous[rooms[0]])
                # Re-enabling is a new grant: the old blank form stays withdrawn.
                api(reviewed_preference(api,target,enabled=True))
                self.assertEqual(stamps()[0],current)
                tool = api(dict(action="describe",**target,tool=TOOL["name"],version=version))["item"]
                new = post(rooms[0], tool.get("form_source",f"form:{version}:{TOOL['name']}"), "form")
                self.assertEqual([c["event"] for c in client.shared(destination(rooms[0]))["items"]],
                                 [new["event"], snapshot["event"]])
                self.assertNotEqual(stamps()[0][rooms[0]],current[rooms[0]])
                # The global owner's poll also notices another author's form
                # withdrawn behind an otherwise unchanged, newer result.
                human_tool = api(dict(action="describe",**target,tool=TOOL["name"],version=version),"guest")["item"]
                human = post(rooms[0],human_tool.get("form_source",f"form:{version}:{TOOL['name']}"),
                             "form",token="guest")
                newest = post(rooms[0],REQ,"snapshot")
                owner_before = stamps()[1]
                api(reviewed_preference(api,target,"guest",enabled=False),"guest")
                self.assertNotEqual(stamps()[1],owner_before)
                visible_ids = [c["event"] for c in client.shared(destination(rooms[0]))["items"]]
                self.assertNotIn(human["event"],visible_ids)
                self.assertEqual(visible_ids,[newest["event"],new["event"],snapshot["event"]])
                self.assertEqual(len(calls),1)

                # The eager native schema owns both indexes. A diagnostic
                # drop cannot change authorized content or trigger runtime DDL.
                def indexed(db, name="org_app_form_refresh"):
                    return name in dict(indexes(db))

                def work(room=rooms[1]):
                    with w.db() as db:
                        return measured_read(db,lambda:org_app_chat.stamp(
                            db,w.now,service.apps.read(),guest_id,room))

                def retain(room, example, count):
                    with w.db(write=True) as db:
                        floor = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
                        db.execute("""INSERT INTO org_events(id,member_id,kind,title,body,created_at)
                            SELECT %s+i,e.member_id,e.kind,e.title,e.body,e.created_at
                            FROM generate_series(1,%s) n(i) CROSS JOIN org_events e WHERE e.id=%s""",(floor,count,example))
                        advance_identity(db,"org_events")
                        db.execute("""INSERT INTO org_chat_log(event_id,thread,inferred)
                            SELECT id,%s,0 FROM org_events WHERE id>%s""",(destination(room)["thread"],floor))
                        db.execute("""INSERT INTO org_app_cards(event,actor,thread,root,parent,app,revision,source,checksum,mode,updated,seq)
                            SELECT e.id,c.actor,c.thread,c.root,c.parent,c.app,c.revision,c.source,c.checksum,c.mode,c.updated,0
                            FROM org_events e CROSS JOIN org_app_cards c WHERE c.event=%s AND e.id>%s""",(example,floor))
                        db.execute("""INSERT INTO org_app_posts(actor,request,checksum,event)
                            SELECT actor,'retained_app_request_'||event,checksum,event FROM org_app_cards WHERE event>%s""",(floor,))
                        db.execute("""UPDATE org_app_cards SET seq=(SELECT id FROM org_app_posts p WHERE p.event=org_app_cards.event)
                            WHERE event>%s""",(floor,))

                before, small_work = work()
                with w.db() as db:
                    example = db.execute("SELECT max(event) FROM org_app_cards WHERE thread=%s AND mode='snapshot'",
                                         (destination(rooms[1])["thread"],)).fetchone()[0]
                retain(rooms[1],example,12000)
                after, large_work = work()
                self.assertNotEqual(before,after)
                self.assertLess(large_work,small_work+30)
                with w.db(write=True) as db:
                    self.assertTrue(indexed(db))
                    db.execute("DROP INDEX org_app_form_refresh")
                    db.execute("SAVEPOINT index_upgrade")
                    org_app_chat._install(db)
                    self.assertTrue(indexed(db))
                    db.execute("ROLLBACK TO index_upgrade")
                    db.execute("RELEASE index_upgrade")
                    self.assertFalse(indexed(db))
                # This read must not recreate the index or change its hint.
                legacy, _ = work()
                self.assertEqual(legacy,after)
                with w.db() as db:
                    self.assertFalse(indexed(db))
                # The structural heads now accelerate this witness even when
                # the old native form index is absent. Remove that actual
                # acceleration as well for the same physical negative control.
                from studio import org_app_heads
                from tests.native_signed_checks import measured,assert_read_only
                from tests.app_pg_observe import relation_revision
                def projected(db):
                    # Rebuilding may assign fresh internal range IDs. The
                    # exact source and raw head, not that surrogate, is the
                    # semantic derived projection.
                    return sorted(tuple(r) for r in db.execute("""SELECT h.app,h.revision,h.thread,h.actor,h.mode,
                        h.is_range,h.checksum,coalesce(c.source,''),h.event_head,h.seq,h.seq_event
                        FROM studio_app_card_heads h LEFT JOIN org_app_cards c
                            ON h.is_range AND c.event=h.event_head"""))
                with w.db() as db:
                    original_heads=projected(db)
                    original_revision=relation_revision(db)
                    self.assertFalse(indexed(db))
                with w.db(write=True) as db:
                    db.execute("DROP TABLE studio_app_card_heads")
                try:
                    with w.db() as db:
                        steps,sql=[],[]
                        with measured(db,work=steps,sql=sql):
                            fallback=org_app_chat.stamp(db,w.now,service.apps.read(),guest_id,rooms[1])
                        assert_read_only(sql)
                        self.assertEqual(fallback,after)
                        self.assertFalse(org_app_heads.installed(db))
                        self.assertFalse(indexed(db))
                    old_work=sum(steps)
                finally:
                    with w.db(write=True) as db:
                        org_app_heads.install(db)
                        self.assertEqual(projected(db),original_heads)
                        self.assertFalse(indexed(db))
                with w.db() as db:
                    self.assertEqual(relation_revision(db),original_revision)
                self.assertEqual(work()[0],after)
                self.assertGreater(old_work,large_work+100)
                previous_event = post(rooms[0],REQ,"snapshot")["event"]
                with w.db(write=True) as db:
                    self.assertFalse(indexed(db))
                    org_app_chat._install(db)
                    self.assertTrue(indexed(db))
                # The publication was in a different room.
                self.assertEqual(work()[0],after)

                # Recover the exact existing publication behind newer cards of
                # another source, without reading those unrelated results.
                def publication(source=REQ):
                    with w.db() as db:
                        return measured_read(db,lambda:org_app_chat.dispatch(
                            db,w.now,service.apps.read(),"owner",
                            dict(action="preview",source=source,destination=destination(rooms[0]),**target)))

                small_form = work(rooms[0])[1]
                previous, small_publication = publication()
                self.assertEqual(previous["previous"]["mode"],"snapshot")
                retain(rooms[0],new["event"],12000)
                found, large_publication = publication()
                self.assertEqual(found,previous)
                self.assertLess(large_publication,small_publication+100)
                with w.db(write=True) as db:
                    db.execute("DROP INDEX org_app_publication")
                    db.execute("SAVEPOINT publication_upgrade")
                    org_app_chat._install(db)
                    self.assertTrue(indexed(db,"org_app_publication"))
                    db.execute("ROLLBACK TO publication_upgrade")
                    db.execute("RELEASE publication_upgrade")
                    self.assertFalse(indexed(db,"org_app_publication"))
                self.assertEqual(publication()[0],previous)
                with w.db() as db:
                    self.assertFalse(indexed(db,"org_app_publication"))
                    before_posts = db.execute("SELECT count(*) FROM org_app_posts").fetchone()[0]
                # Recovering a receipt cannot publish or consume another
                # receipt, nor may it alter the database schema.
                recovered = api(dict(action="share",source=REQ,destination=destination(rooms[0]),**target,
                    mode=previous["previous"]["mode"],stamp=previous["stamp"],request_id=previous["previous"]["request_id"]))["item"]
                self.assertEqual(recovered["event"],previous_event)
                with w.db(write=True) as db:
                    self.assertFalse(indexed(db,"org_app_publication"))
                    self.assertEqual(db.execute("SELECT count(*) FROM org_app_posts").fetchone()[0],before_posts)
                    org_app_chat._install(db)
                post(rooms[0],REQ,"snapshot")
                # Thousands of ordinary repeats of a still-current form
                # must cost only one exact visible witness; Disable skips
                # the pair, not every card, even behind a newer result.
                current_form, large_form = work(rooms[0])
                self.assertLess(large_form,small_form+30)
                api(reviewed_preference(api,target,enabled=False))
                disabled, disabled_work = work(rooms[0])
                self.assertNotEqual(disabled,current_form)
                self.assertLess(disabled_work,small_form+30)
                api(reviewed_preference(api,target,enabled=True))
                # The exact old-grant fallback is a source-only check,
                # not thousands of full audience/card projections.
                original = org_app_chat._View.card
                with patch.object(org_app_chat._View,"card",autospec=True,side_effect=original) as projections:
                    old, old_epoch_work = work(rooms[0])
                self.assertEqual(old,disabled)
                self.assertLessEqual(projections.call_count,3)
                self.assertLess(old_epoch_work,small_form+7000)

                # A printable, full-size caption can be far larger in bytes
                # than its form identifier. Recover it using the original source.
                long_tool = api(dict(action="describe",**target,tool=long_name,version=version))["item"]
                long_source = long_tool["form_source"]
                self.assertGreater(len(long_source.encode()),1000)
                long_form = post(rooms[0],long_source,"form")
                self.assertEqual(long_form["summary"],long_title)
                long_view = publication(long_source)[0]
                self.assertIn("request_id",long_view["previous"])
                # Real bare forms can share the same short version/name prefix.
                # The remaining full source must still choose its own receipt.
                bare = []
                for name in bare_names:
                    tool = api(dict(action="describe",**target,tool=name,version=version))["item"]
                    self.assertNotIn("form_source",tool)
                    bare.append(f"form:{tool['version']}:{tool['name']}")
                self.assertEqual(bare[0][:80],bare[1][:80])
                first = post(rooms[0],bare[0],"form")
                first_view = publication(bare[0])[0]
                second = post(rooms[0],bare[1],"form")
                second_view = publication(bare[1])[0]
                self.assertEqual(publication(bare[0])[0],first_view)
                self.assertNotEqual(first_view["previous"]["request_id"],second_view["previous"]["request_id"])
                self.assertEqual(publication(long_source)[0],long_view)
                shared = client.shared(destination(rooms[0]),events=[long_form["event"],first["event"],second["event"]])["items"]
                self.assertEqual({c["event"] for c in shared},{long_form["event"],first["event"],second["event"]})
                self.assertEqual(next(c["summary"] for c in shared if c["event"]==long_form["event"]),long_title)

                # Keep the ordinary exact receipt bounded behind distinct
                # current long-label cards. The source prefix must not grow
                # with their multibyte caption.
                short_view,short_work=publication()
                retain(rooms[0],long_form["event"],6000)
                found,large_work=publication()
                self.assertEqual(found,short_view)
                self.assertLess(large_work,short_work+100)
                self.assertEqual(publication(bare[0])[0],first_view)
                self.assertEqual(publication(bare[1])[0],second_view)
                with w.db() as db:
                    count = db.execute("SELECT count(*) FROM org_app_cards WHERE app!=''").fetchone()[0]
                    size = db.execute("SELECT pg_relation_size('org_app_publication')").fetchone()[0]
                    self.assertLess(size,360*count+65536)
                    definition = dict(indexes(db))["org_app_publication"]
                    self.assertIn("substr(source, 1, 80)",definition)
                # A burst of publications of the *same* source must also
                # retain an ordered seek, with or without fresh planner
                # statistics. Revalidate the raw source before limiting.
                from studio.agent_store import digest
                with w.db() as db:
                    example = db.execute("""SELECT max(event) FROM org_app_cards
                        WHERE thread=%s AND source=%s""", (destination(rooms[0])["thread"],REQ)).fetchone()[0]
                before_repeat, small_repeat = publication()
                # Keep a genuine older snapshot while publications update
                # the same room projection. The exact receipt and original
                # work bounds must hold even while old versions cannot prune.
                import psycopg
                from psycopg.conninfo import make_conninfo
                with w.db() as db:
                    schema = db.execute("SELECT current_schema()").fetchone()[0]
                dsn = make_conninfo(w.workspace.pool.fixture_dsn,options="-csearch_path="+schema)
                with psycopg.connect(dsn) as held:
                    held.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    held_count = held.execute("SELECT n FROM org_discussion_rooms WHERE thread=%s",
                        (destination(rooms[0])["thread"],)).fetchone()
                    self.assertIsNotNone(held_count)
                    retain(rooms[0],example,12000)
                    with w.db() as db:
                        last, earlier = [r[0] for r in db.execute("""SELECT event FROM org_app_cards
                            WHERE thread=%s AND source=%s ORDER BY event DESC LIMIT 2""",
                            (destination(rooms[0])["thread"],REQ))]
                    repeat, repeated_work = publication()
                    self.assertNotEqual(repeat["post_id"],before_repeat["post_id"])
                    self.assertEqual(repeat["post_id"],digest(["publication",repeat["stamp"],last]))
                    self.assertLess(repeated_work,small_repeat+100)
                    with w.db(write=True) as db:
                        db.execute("ANALYZE org_app_cards")
                    self.assertEqual(publication()[0],repeat)
                    self.assertLess(publication()[1],small_repeat+100)
                    # An invalid more recent source never hides its valid
                    # predecessor, even if the index can stop at the first key.
                    with w.db(write=True) as db:
                        db.execute("UPDATE org_events SET body=%s WHERE id=%s",("Changed source.",last))
                    recovered, rejected_work = publication()
                    self.assertEqual(recovered["post_id"],digest(["publication",recovered["stamp"],earlier]))
                    self.assertLess(rejected_work,small_repeat+100)
                    self.assertEqual(held.execute("SELECT n FROM org_discussion_rooms WHERE thread=%s",
                        (destination(rooms[0])["thread"],)).fetchone(),held_count)
                after_release, released_work = publication()
                self.assertEqual(after_release,recovered)
                self.assertLess(released_work,small_repeat+100)
                self.assertEqual(len(calls),1)
            service.swarm.org_api_request.assert_not_called()


class AppChatRefresh(Refresh,TestCase):
    pass
