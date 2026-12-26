"""Owner-facing review and team discussion against a fresh shared workspace."""
import time
from tests import historical_hosted_receipts as archived
from unittest import TestCase

from tests import test_vercel_http as web
from studio import org_chat, org_store


class Briefing(TestCase):
    setUp,open,cold,identity,login = (web.VercelHTTP.setUp,web.VercelHTTP.open,web.VercelHTTP.cold,
                                     web.VercelHTTP.identity,web.VercelHTTP.login)

    def test_no_viewer_or_anonymous_access(self):
        for expected in (401,403):
            if expected==403:
                self.login("reader")
            for query in ("briefing","briefing&item=project:1","briefing&item=case:1",
                          "briefing&kind=archived","conversation&member=dm:coordinator","inbox","cleanup"):
                self.assertEqual(self.client.get(web.API+query).status_code,expected)
            for action in ("group","group-message","seen","cleanup"):
                self.assertEqual(self.client.post(web.API+action,json={}).status_code,expected)

    def test_only_real_owner_messages_replies_and_tags_notify(self):
        self.login()
        now=int(time.time())
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            room=org_chat.change(db,now,dict(action="create_group",members=[self.engineering,self.marketing],title="Design"))["group_id"]
            def send(body,actor=None,**kwargs):
                return org_chat.post(db,now,dict(group_id=room,revision=1,body=body,**kwargs),actor=actor or self.engineering)["event_id"]
            event=send("What shipped?",actor="owner")
            send("For the team")
            send("Do not count jane@owner.test")
            self.assertFalse(org_chat.owner_tag("@ownership"))
            send("¿@Owner, listo para revisar?")
            latest=send("The design",actor=self.marketing,reply_to=event)
            org_store.event(db,now,self.marketing,"owner","Private","Personal detail")
            org_store.event(db,now,self.marketing,"handoff","Internal","Another topic",peer=self.engineering)
        page=self.client.get(web.API+"inbox")
        self.assertEqual(page.status_code,200,page.text)
        self.assertNotIn("Personal detail",page.text)
        self.assertEqual(page.json()["unread"],3)
        self.assertEqual([r["count"] for r in page.json()["latest"]],[1,2])
        seen=dict(thread="group:"+str(room),through=latest)
        for client in (self.client,self.cold(self.client)):
            self.assertEqual(client.post(web.API+"seen",json=seen).status_code,200)
            self.assertEqual(client.get(web.API+"inbox").json()["unread"],1)

    def test_owner_keeps_project_and_private_message_across_restarts(self):
        self.login()
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            db.execute("""INSERT INTO org_projects(proposer_id,manager_id,lead_id,title,body,status,created_at,updated_at)
                VALUES('coordinator','coordinator','coordinator','New developer guide','Hidden detail','active',1,1)""")
        first=self.client.get(web.API+"briefing")
        self.assertEqual(first.status_code,200,first.text)
        self.assertEqual(first.json()["items"][0]["title"],"New developer guide")
        self.assertNotIn("Hidden detail",first.text)
        detail=self.client.get(web.API+"briefing&item=project:1")
        self.assertEqual(detail.status_code,200,detail.text)
        self.assertEqual(detail.json()["body"],"Hidden detail")
        version=self.client.get(web.API+"settings").json()["version"]
        sent=self.client.post(web.API+"message",json=dict(member_id="coordinator",version=version,
                   request_id="ask-guide",body="What is left for the developer guide?"))
        self.assertEqual(sent.status_code,200,sent.text)
        client=self.cold(self.client)
        brief=client.get(web.API+"briefing").json()
        self.assertEqual(brief["threads"][0]["thread"],"dm:coordinator")
        self.assertNotIn("developer guide",client.get(web.API+"snapshot").text)
        self.assertIn("What is left",client.get(web.API+"conversation&member=dm:coordinator").text)

    def test_project_and_case_have_separate_read_only_details(self):
        self.login()
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            db.execute("""INSERT INTO org_projects(proposer_id,manager_id,lead_id,title,body,status,created_at,updated_at)
                VALUES('coordinator','coordinator',%s,'Guide','Plain language','blocked',1,2)""",(self.engineering,))
            db.execute("""INSERT INTO org_project_updates(project_id,member_id,kind,title,body,status,manager_id,lead_id,created_at)
                VALUES(1,%s,'update','Guide','Missing example','blocked','coordinator',%s,2)""",(self.engineering,self.engineering))
            db.execute("UPDATE org_projects SET last_update=1,blocker='Needs a writer'")
            db.execute("""INSERT INTO org_cases(id,revision,lead_id,title,criteria,next_action,due_at,
                call_budget,remaining_calls,status,created_at,updated_at,draft) VALUES(
                1,1,%s,'Guide','Two examples','Confirm wording',20,5,5,'unanswered',1,1,'internal draft')""",(self.engineering,))
        url=web.API+"briefing&item="
        result=self.client.get(url+"project:1").json()
        self.assertEqual((result["body"],result["latest"],result["blocker"]),
                         ("Plain language","Missing example","Needs a writer"))
        case=self.cold(self.client).get(url+"case:1")
        self.assertEqual(case.json()["criteria"],"Two examples")
        self.assertNotIn("internal draft",case.text)
        self.assertNotIn("Plain language",case.text)
        for key in ("other:1","project:0","case:1&kind=dm","case:1&item=project:1"):
            self.assertEqual(self.client.get(url+key).status_code,400)
        self.assertEqual(self.client.get(url+"project:2").status_code,409)
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            from studio import org_coordination
            key=archived.brief(db,3,dict(track="engineering",title="Held brief",body="Owner-only instructions."))["project_id"]
            db.execute("INSERT INTO org_brief_links(family,ref,project_id) VALUES('update',1,%s)",(key,))
            org_coordination.owner_review(db,4,dict(project_id=key,
                revision=org_coordination.brief(db,key)["revision"],decision="archive"))
        self.assertEqual(self.client.get(url+"project:1").status_code,409)
        self.assertNotIn("Missing example",self.client.get(url+"project:1").text)

    def test_owner_cleanup_exposes_only_generic_archive_and_trash(self):
        self.login()
        now=int(time.time())
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            room=org_chat.change(db,now,dict(action="create_group",members=["coordinator",self.marketing],
                                title="Inbox readiness"),actor=self.engineering)["group_id"]
            body="Ask each report if they want an individual inbox."
            message=org_chat.post(db,now,dict(group_id=room,revision=1,body=body),
                                 actor=self.engineering,opening=True)["event_id"]
        before=self.client.get(web.API+"conversation&member=group:"+str(room)).json()
        page=self.client.get(web.API+"cleanup")
        self.assertEqual(page.status_code,200,page.text)
        self.assertFalse({"items","reminders","digest"}&page.json().keys())
        self.assertNotIn(body,page.text)
        result=self.client.post(web.API+"cleanup",json=dict(digest="old",selected=["group:"+str(room)]))
        self.assertEqual(result.status_code,400,result.text)
        after=self.cold(self.client).get(web.API+"conversation&member=group:"+str(room)).json()
        self.assertEqual(before,after)
        with org_store.database(self.service.swarm.db_path) as db:
            self.assertEqual(db.execute("SELECT thread FROM org_chat_log WHERE event_id=%s",(message,)).fetchone()[0],
                             "group:"+str(room))

    def test_quiet_selection_replays_and_the_next_post_reopens_the_group(self):
        self.login()
        now=int(time.time())
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            g=org_chat.change(db,now-5000,dict(action="create_group",members=["coordinator",self.marketing],
                               title="Announcement"),actor=self.engineering)["group_id"]
            org_chat.post(db,now-4999,dict(group_id=g,revision=1,body="For information only."),
                          actor=self.engineering,opening=True,passive=True)
        client=self.client
        item,=client.get(web.API+"cleanup").json()["quiet"]
        version=client.get(web.API+"snapshot").json()["version"]
        data=dict(version=version,request_id="clean-once",action="archive_quiet",selected=[item["key"]])
        for session in (client,self.cold(client)):
            result=session.post(web.API+"group",json=data)
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.json()["archived"],1)
            self.assertFalse(session.get(web.API+"briefing&kind=group").json()["threads"])
            self.assertEqual(session.get(web.API+"briefing&kind=archived").json()["archived_groups"],1)
        status=client.get(web.API+"conversation&member=group:1").json()["group"]["status"]
        self.assertTrue(status["archived"])
        self.assertEqual(client.post(web.API+"group-message",json=dict(group_id=g,revision=1,
            version=version,request_id="new-post",body="Any updates?")).status_code,200)
        self.assertEqual(client.get(web.API+"briefing").json()["archived_groups"],0)
        self.assertEqual(client.post(web.API+"group",json=dict(action="restore_group",group_id=g,
            version=version,request_id="old-restore",checkpoint=status["checkpoint"])).status_code,409)

    def test_group_membership_fences_and_exact_replays(self):
        self.login()
        path=self.service.swarm.db_path
        with org_store.database(path,write=True) as db:
            members=[r[0] for r in db.execute("SELECT id FROM org_members WHERE active=1 LIMIT 3")]
            org_chat.change(db,int(time.time()),dict(action="create_group",members=members[:2],title="Engineering review"))
        url=web.API+"conversation&member=group:1"
        first=self.client.get(url)
        self.assertEqual(first.status_code,200,first.text)
        group=first.json()["group"]
        self.assertEqual(sorted(group["members"]),sorted(members[:2]))
        version=self.client.get(web.API+"settings").json()["version"]
        payload=dict(request_id="our-review",group_id=1,version=version,revision=group["revision"],body="Which patch?")
        for client in (self.client,self.cold(self.client)):
            posted=client.post(web.API+"group-message",json=payload)
            self.assertEqual(posted.status_code,200,posted.text)
        self.assertEqual(len(self.client.get(url).json()["items"]),1)
        with org_store.database(path,write=True) as db:
            org_chat.change(db,int(time.time()),dict(action="add_group",members=members[2:],
                                                    group_id=1,revision=group["revision"]))
        payload.update(request_id="old-roster",version=self.client.get(web.API+"settings").json()["version"])
        self.assertEqual(self.client.post(web.API+"group-message",json=payload).status_code,409)
        self.assertEqual(len(self.client.get(url).json()["items"]),1)
        last=self.client.get(web.API+"briefing").json()["threads"][0]
        self.assertEqual(last["title"],"Engineering review")
        self.assertEqual(last["revision"],group["revision"]+1)

    def test_filter_crosses_the_first_page_and_includes_empty_groups(self):
        self.login()
        path=self.service.swarm.db_path
        with org_store.database(path,write=True) as db:
            org_store.event(db,1,self.marketing,"handoff","Reply","Wednesday",peer=self.engineering)
            for n in range(131):
                org_chat.change(db,n+2,dict(action="create_group",title=f"Test group {n}",members=[self.marketing,self.engineering]))
        self.assertTrue(self.client.get(web.API+"briefing").json()["more_threads"])
        first=self.client.get(web.API+"briefing&kind=group").json()
        last=self.client.get(web.API+"briefing&kind=group&page=2").json()
        self.assertFalse(last["more_threads"])
        self.assertEqual([r["title"] for r in first["threads"]+last["threads"]],
                         [f"Test group {n}" for n in reversed(range(131))])
        between=self.client.get(web.API+"briefing&kind=pair").json()
        self.assertEqual([r["preview"] for r in between["threads"]],["Wednesday"])
        for cursor in ("kind=agent","page=0","page=bad","page=2&page=3"):
            self.assertEqual(self.client.get(web.API+"briefing&"+cursor).status_code,400)

    def test_message_media_is_atomic_scoped_and_retryable_after_restart(self):
        from base64 import b64encode
        from uuid import uuid4
        from studio import agent_arrival, agent_messages, cloud_media
        self.login()
        agents=self.fixture.agents
        for role in ("coordinator","engineering"):
            agent_messages.poll(agents[role],agents[role].transport,media_previews=True)
        v=self.client.get(web.API+"settings").json()["version"]
        key=str(uuid4())
        jpeg=b"\xff\xd8\xfffixture\xff\xd9"
        part=b"\x89PNG\r\n\x1a\n"+b"a"*(cloud_media.CHUNK-8)
        def enc(b):
            return b64encode(b).decode()
        first=dict(id=key,part=0,mime="image/png",size=len(part)+5,preview=enc(jpeg),data=enc(part))
        last=dict(id=key,part=1,data=enc(b"bytes"))
        message=dict(member_id="coordinator",version=v,request_id="photo",body="Check this.",media=[key])
        for wrong in [dict(first,mime="image/svg+xml"),dict(first,preview=enc(b"<p>"))]:
            self.assertEqual(self.client.post(web.API+"upload",json=wrong).status_code,400)
        for client in (self.client,self.cold(self.client)):
            self.assertTrue(client.post(web.API+"upload",json=first).is_success)
        self.assertFalse(self.client.post(web.API+"upload",json=dict(first,data=enc(part[:-1]+b"b"))).is_success)
        self.assertEqual(self.client.post(web.API+"message",json=message).status_code,400)
        self.assertFalse(self.client.get(web.DM).json()["items"])
        self.assertTrue(self.client.post(web.API+"upload",json=last).is_success)
        sent=self.client.post(web.API+"message",json=message)
        self.assertTrue(sent.is_success,sent.text)
        cold=self.cold(self.client)
        self.assertEqual(cold.post(web.API+"message",json=message).json(),sent.json())
        self.assertTrue(cold.post(web.API+"upload",json=last).is_success)
        self.assertFalse(cold.post(web.API+"message",json=dict(message,request_id="reuse")).is_success)
        rows=cold.get(web.DM).json()["items"]
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["media"],[dict(id=key,mime="image/png",size=len(part)+5)])
        read=dict(id=key,event_id=rows[0]["id"],part=0)
        for idx,p in enumerate((jpeg,part,b"bytes"),-1):
            self.assertEqual(cold.post(web.API+"media",json=dict(read,part=idx)).json(),{"data":enc(p)})
        self.assertFalse(cold.post(web.API+"media",json=dict(read,event_id=read["event_id"]+1)).is_success)
        self.assertNotIn(key,cold.get(web.API+"snapshot").text+cold.get(web.API+"briefing").text)
        # Read and validate actual preview authority through the current signed
        # SDK mailbox, never a retired centrally composed model prompt.
        owner=agents["coordinator"]
        other=agents["engineering"]
        msg,=owner.inbox()["result"]["messages"]
        self.assertEqual((msg["id"],msg["body"]),(rows[0]["id"],"Check this."))
        self.assertEqual(msg["media"][0]["slot"],0)
        request=dict(event=msg["id"],source=msg["source"],preview=0)
        reply=agent_arrival.call(owner,"poll",request,owner.transport)["result"]
        self.assertEqual(reply["preview"],enc(jpeg))
        self.assertFalse(other.inbox()["result"]["messages"])
        with self.assertRaises(ValueError):
            agent_arrival.call(other,"poll",request,other.transport)
        reader=self.open()
        self.login("reader",reader)
        remove=dict(event_id=read["event_id"],id=key,confirm=True)
        for op,body in (("upload",first),("media",read),("group",{}),("remove-media",remove)):
            self.assertEqual(reader.post(web.API+op,json=body).status_code,403)

        for wrong in [dict(remove,confirm=False),dict(remove,event_id=remove["event_id"]+2)]:
            self.assertEqual(cold.post(web.API+"remove-media",json=wrong).status_code,400)
        self.assertTrue(cold.get(web.API+"settings").json()["media"]["bytes"])
        for _ in range(2):
            self.assertTrue(cold.post(web.API+"remove-media",json=remove).is_success)
        self.assertEqual(cold.post(web.API+"message",json=message).json(),sent.json())
        self.assertFalse(cold.post(web.API+"upload",json=first).is_success)
        self.assertFalse(cold.post(web.API+"media",json=read).is_success)
        self.assertNotIn("media",cold.get(web.DM).json()["items"][0])
        self.assertEqual(cold.get(web.API+"settings").json()["media"]["bytes"],0)
        with self.service.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT count(*) FROM studio_media_chunk").fetchone()[0],0)
        # A dropped final chunk can be retried with the same ID after expiry.
        other=str(uuid4())
        self.assertTrue(cold.post(web.API+"upload",json=dict(first,id=other)).is_success)
        with self.service.pool.connection() as pg:
            pg.execute("UPDATE studio_media SET created=now()-interval '25 hours' WHERE id=%s",(other,))
        self.assertEqual(cold.post(web.API+"upload",json=dict(last,id=other)).json()["code"],"expired")
        for part in (first,last):
            self.assertTrue(cold.post(web.API+"upload",json=dict(part,id=other)).is_success)

    def test_groups_teams_versioned_replies_and_new_joiner_boundary(self):
        from studio import cloud_assembly, sdk
        from tests.independent_fixtures import current, place
        # Add a genuinely signed subordinate beneath the current Engineering
        # Lead. This tests real recursive team expansion rather than old IDs.
        f=self.fixture
        child=sdk.Client.create(f.root/"developer",f.transport)
        team=cloud_assembly.status(f.owner)
        invite=cloud_assembly.change(f.owner,dict(action="invite",batch=team["batch"]),authorize=lambda:True)["invitation"]
        self.assertEqual(child.join(invite,dict(name="Developer",role="Review",region="Global",
            qualifications="Synthetic fixture",introduction="Review the source."))["state"],"submitted")
        founder=f.agents["coordinator"]
        offer=founder.work.placements();packet=offer["packet"]
        by={r["name"]:r["application"] for r in packet["applications"]}
        plan=list(current(packet).values())+[place(by["Developer"],manager=by["Engineering Lead"],sector="engineering",role="Review")]
        founder.work.place(offer,dict(placements=plan),operation="developer-placement")
        developer=child.status()["member"]
        self.login()
        def send(op, request, status=200, **fields):
            version=self.client.get(web.API+"settings").json()["version"]
            message=dict(request_id=request,version=version,**fields)
            reply=self.client.post(web.API+op,json=message)
            self.assertEqual(reply.status_code,status,reply.text)
            if status==200:
                self.assertEqual(self.cold(self.client).post(web.API+op,json=message).json(),reply.json())
            return reply.json()
        g=send("group","create",action="create_group",title="Design",members=[],teams=[self.engineering])
        key=g["group_id"]
        url=web.API+"conversation&member=group:"+str(key)
        roster=self.client.get(url).json()["group"]
        self.assertIn(self.engineering,roster["members"])
        self.assertIn(developer,roster["members"])
        a=send("group-message","a",group_id=key,revision=1,body="Prior text 🙂")["event_id"]
        dm=send("message","dm",member_id="coordinator",body="Different chat")["event_id"]
        send("group-message","x",409,group_id=key,revision=1,body="No",reply_to=dm)
        send("message","y",409,member_id="coordinator",body="No",reply_to=a)
        send("group","add",action="add_group",group_id=key,revision=1,members=[self.marketing],teams=[])
        send("group","stale",409,action="remove_group",group_id=key,revision=1,members=[self.marketing],teams=[])
        send("group-message","b",group_id=key,revision=2,body="New text",reply_to=a)
        items=self.client.get(url).json()["items"]
        self.assertEqual(len(items),2)
        self.assertEqual(items[1]["reply"],dict(id=a,member_id="owner",body="Prior text 🙂"))
        send("message","dm2",member_id="coordinator",body="About this",reply_to=dm)
        # Signed, scoped event replay sees only the current member's private
        # and shared history, including the exact post-join boundary.
        events={role:f.agents[role].events(after=0)["events"] for role in ("coordinator","marketing","engineering")}
        self.assertIn(dm,[row["id"] for row in events["coordinator"]])
        self.assertNotIn(a,[row["id"] for row in events["marketing"]])
        self.assertNotIn("Prior text",str(events["marketing"]))
        self.assertIn(a,[row["id"] for row in child.events(after=0)["events"]])
        self.assertNotIn(dm,[row["id"] for row in child.events(after=0)["events"]])
        send("group","remove",action="remove_group",group_id=key,revision=2,members=[self.marketing],teams=[])
        self.assertNotIn(self.marketing,self.client.get(url).json()["group"]["members"])
