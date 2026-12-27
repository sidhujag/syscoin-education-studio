"""A visible historical post is not itself a still-active request."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, agent_models
from studio.agent_store import digest
from studio import org_people_view, org_replies, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests import test_org_people_chat as chat
from tests.native_pg_fixture import reopen_workspace


class Replies(TestCase):
    def setUp(self):
        self.h = h = setup_fixture(self,chat.HumanChat())
        h.t.private_model()
        former = h.add(h.room, 2, "Ren White", "ren@example.org")
        self.root = h.post("Retained package details.", actor=former, revision=3)["event_id"]
        h.change(h.room, 3, action="remove", id=former)

    def tag(self, *, owner=False, revision=4, parent=None):
        h = self.h
        data = dict(body="@Leo Grey Which builds are ready?", revision=revision,
                    reply_to=parent or self.root)
        if owner:
            return h.t.owner("group_message", group_id=h.room, **data)
        return h.post(request="check", **data)

    def confirm(self, owner):
        h = self.h
        with h.p.db() as db:
            self.assertEqual(org_people_view.verify_reply(db,h.p.now,h.actor,h.room,self.root),self.root)
        post = self.tag(owner=owner)
        self.assertEqual(post["responders"],[h.t.member])
        offer, = h.poll()
        self.assertEqual(offer["id"],post["event_id"])
        with patch.object(agent_models,"complete",return_value=("Both builds are ready.",(11,5))) as model:
            self.assertEqual(h.t.cold_wake(),"completed")
            self.assertEqual(h.t.cold_wake(),"idle")
            model.assert_called_once()
            prompt = model.call_args.args[1]
        self.assertIn("Which builds are ready?",prompt)
        for private in ("Retained package details.", "Ren White", "ren@example.org"):
            self.assertNotIn(private,str(offer))
            self.assertNotIn(private,prompt)
        self.assertEqual(h.t.history(h.thread)[-1]["reply_to"],post["event_id"])
        with h.p.db() as db:
            self.assertFalse(org_replies.pending(db,h.p.now,actor=h.t.member))

    def test_new_request_by_person_under_departed_authors_post(self):
        self.confirm(False)

    def test_new_request_by_owner_under_departed_authors_post(self):
        self.confirm(True)

    def test_departure_of_the_actual_requester_still_retires_the_question(self):
        h = self.h
        event = self.tag()["event_id"]
        self.assertEqual([m["id"] for m in h.poll()],[event])
        h.change(h.room,4,action="remove",id=h.actor)
        with patch.object(agent_models,"complete") as model:
            self.assertEqual(h.t.cold_wake(),"idle")
            model.assert_not_called()
        self.assertRaises(ValueError,mail.deliver,h.t.a,event,"Old answer.",h.p.exchange)

    def test_ancestor_held_during_inference_blocks_the_reply_at_restart(self):
        h = self.h
        parent = h.post("Following up.",request="follow",revision=4,reply_to=self.root)["event_id"]
        event = self.tag(parent=parent)["event_id"]
        self.assertEqual([m["id"] for m in h.poll()],[event])
        def withdraw(*args,**kwargs):
            with h.p.db() as db:
                db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(self.root,h.p.now+60))
            return "Do not deliver.",(11,5)
        with patch.object(agent_models,"complete",side_effect=withdraw) as model:
            self.assertEqual(h.t.cold_wake(),"held")
            self.assertEqual(h.t.cold_wake(),"idle")
            model.assert_called_once()
        self.assertRaises(ValueError,mail.deliver,h.t.a,event,"Old answer.",h.p.exchange)
        self.assertNotIn("Do not deliver.",str(h.t.history(h.thread)))
        with h.p.db() as db:
            self.assertFalse(org_replies.pending(db,h.p.now,actor=h.t.member))

    def test_inaccessible_branch_cannot_create_a_phantom_recipient(self):
        h = self.h
        h.t.owner("remove_group",group_id=h.room,revision=4,members=[h.t.member])
        h.t.owner("add_group",group_id=h.room,revision=5,members=[h.t.member])
        for owner in (False,True):
            with self.subTest(owner=owner), self.assertRaisesRegex(store.Conflict,"new channel post") as caught:
                self.tag(owner=owner,revision=6)
            self.assertNotIn("Ren",str(caught.exception))
        self.assertFalse(h.post("Ordinary update",request="news",revision=6,reply_to=self.root)["responders"])
        self.assertEqual(h.poll(),[])
        with h.p.db() as db:
            self.assertFalse(org_replies.pending(db,h.p.now,actor=h.t.member))
        self.assertEqual(len(h.t.history(h.thread)),2)
        direct = h.post("@Leo Grey Are we ready?",request="check",revision=6)
        self.assertEqual([m["id"] for m in h.poll()],[direct["event_id"]])

    def test_exact_thread_retry_proves_refusal_or_recovers_original_commit(self):
        h=self.h
        committed=self.tag()
        h.t.owner("remove_group",group_id=h.room,revision=4,members=[h.t.member])
        h.t.owner("add_group",group_id=h.room,revision=5,members=[h.t.member])
        # Receipt lookup precedes the now-inaccessible branch and old membership.
        self.assertEqual(self.tag(),committed)
        body="@Leo Grey Another question?"
        for _ in range(2):
            with self.assertRaises(org_replies.ThreadUnavailable):
                h.post(body,request="retry-thread",revision=6,reply_to=self.root)
        with h.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_people_posts WHERE actor=%s AND request=%s",
                                        (h.actor,"retry-thread")).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body=%s",(body,)).fetchone())
        self.assertEqual(h.poll(),[])
        new=h.post(body,request="new-channel-message",revision=6)
        self.assertEqual([m["id"] for m in h.poll()],[new["event_id"]])

    def test_owner_can_post_an_ordinary_reply_but_cannot_partially_assign(self):
        h = self.h
        h.t.owner("remove_group",group_id=h.room,revision=4,members=[h.t.member])
        h.t.owner("add_group",group_id=h.room,revision=5,members=[h.t.member])
        args = dict(group_id=h.room,revision=6,reply_to=self.root)
        with self.assertRaisesRegex(store.Conflict,"new channel post"):
            h.t.owner("group_message",body="@Aster and @Leo Grey, check this.",**args)
        with h.p.db() as db:
            self.assertFalse(org_replies.pending(db,h.p.now))
        saved = h.t.owner("group_message",body="Leo Grey, are the builds ready?",**args)
        self.assertNotIn(h.t.member,saved.get("responders",[]))
        self.assertEqual(h.t.history(h.thread)[-1]["id"],saved["event_id"])

    def test_receipt_replay_is_bound_to_the_same_visible_parent(self):
        h = self.h
        event = self.tag()["event_id"]
        offer, = h.poll()
        body = "Both passed."
        sent = mail.deliver(h.t.a,event,body,h.p.exchange)["result"]
        query = dict(delivered=event,checksum=digest(dict(event=event,source=offer["source"],body=body)))
        def receipt():
            return agent_arrival.call(h.t.a,"poll",query,h.p.exchange)["result"]["event"]
        h.t.activity.drain()
        h.p.path = h.p.service.swarm.db_path = reopen_workspace(self,h.p.path)
        if hasattr(h.p.service,"pool"):
            h.p.service.pool = h.p.path.pool
        self.assertEqual(receipt(),sent["event"])
        self.assertEqual(mail.deliver(h.t.a,event,body,h.p.exchange)["result"],sent)
        with h.p.db() as db:
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(self.root,h.p.now+60))
        self.assertEqual(receipt(),0)
        self.assertRaises(ValueError,mail.deliver,h.t.a,event,body,h.p.exchange)


class Withdrawal(TestCase):
    def test_superseded_evidence_retires_descendant_and_route(self):
        from studio import org_review_links
        from tests import test_org_people_view as view, test_cloud_direct_review as archived
        case = archived.DirectReview()
        self.addCleanup(case.doCleanups)
        case.setUp()
        now = case.f.now+5
        with store.database(case.f.path,write=True) as db:
            room = view.create(db,"Checks")
            root = view.post(db,room,"Use the approved result. "+archived.FACT,now=now)
            org_review_links.bind(db,root,{case.job})
            self.assertEqual({job for _,job,_ in org_review_links.links(db,[root])},{case.job})
            child = view.post(db,room,"Compare the versions.",parent=root,now=now)
            question = view.post(db,room,"@Aster Is that current?",parent=child,now=now)
            unrelated = view.post(db,room,"Check the release calendar.",now=now)
            current = view.post(db,room,"@Aster Is the calendar current?",parent=unrelated,now=now)
            self.assertEqual({r["event"] for r in org_replies.pending(db,now,actor="coordinator")},
                             {root,child,question,unrelated,current})
        case.withdraw()
        case.f.restart()
        with store.database(case.f.path) as db:
            self.assertEqual({r["event"] for r in org_replies.pending(db,now,actor="coordinator")},
                             {unrelated,current})
            self.assertEqual(org_review_links.hidden(db,[root,unrelated]),{root})
        case.f.request.assert_not_called()


class Transport(TestCase):
    def setUp(self):
        import time
        from studio import org_chat, org_people, org_people_chat
        from tests import test_cloud_portal_stream as portal
        self.web = w = portal.Stream()
        self.addCleanup(w.doCleanups)
        w.setUp()
        now = int(time.time())
        with store.database(w.service.swarm.db_path,write=True) as db:
            self.room = room = org_chat.change(db,now,dict(action="create_group",title="Checks",
                members=["coordinator","engineering"]))["group_id"]
            self.sam = org_people.change(db,now,dict(group_id=room,action="add",revision=1,
                name="Sam Green",email="sam@example.org"),owner="owner@example.org")["id"]
            self.root = org_people_chat.post(db,now,self.sam,dict(group_id=room,revision=2,
                body="Private old thread.",request_id="first"))["event_id"]
            for n,action in enumerate(("remove_group","add_group"),start=2):
                org_chat.change(db,now,dict(group_id=room,action=action,revision=n,members=["coordinator"]))
            self.version = store.settings(db)["version"]

    def compare(self, person):
        from contextlib import asynccontextmanager
        from dataclasses import replace
        from studio import cloud_updates
        w = self.web
        op = "channel-post" if person else "group-message"
        body = dict(group_id=self.room, revision=4, request_id="tag", reply_to=self.root,
                    body="@Aster, are these builds ready?")
        if person:
            w.user = replace(w.user,role="participant",email=self.sam)
        else:
            body.update(version=self.version)

        @asynccontextmanager
        async def listen(service,member):
            self.assertEqual(member,self.sam if person else None)
            async with w.listen(service,None) as updates:
                yield updates

        with patch.object(cloud_updates,"listen",listen), w.ready() as ws:
            for number,payload in enumerate((body,dict(body,revision=3)),start=1):
                reply = w.client.post("/api/studio?op="+op,headers=w.http,json=payload)
                self.assertEqual(reply.status_code,409,reply.text)
                self.assertEqual(w.request(ws,number,op,409,body=payload),reply.json())
                if number == 1:
                    self.assertEqual(reply.json(),dict(code="thread_unavailable",
                        error="Start a new channel post to reach the tagged agents. "
                              "This thread is unavailable to one or more of them."))
                elif person:
                    self.assertEqual(reply.json(),dict(code="audience_changed",
                        error="Membership changed. Check the recipients and try again."))
                else:
                    self.assertEqual(reply.json(),dict(error="The workspace changed. Refresh before trying again."))
            body.pop("reply_to")
            self.assertEqual(w.request(ws,3,op,body=body)["responders"],["coordinator"])

    def test_person_http_and_socket(self):
        self.compare(True)

    def test_owner_http_and_socket(self):
        self.compare(False)
