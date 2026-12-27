"""The coordinator can read the team chat index without joining or delivering anything."""
import json
from unittest import TestCase
from unittest.mock import Mock

from studio import org_chat, org_chat_cleanup, org_lineage
from studio import org_peer_dialogue as dialogue, org_personal, org_store as store
from tests import historical_workspace_fixture as fixture


PAIR = "pair:engineering:rpc"
SUMMARY = "A second packaging check would help."
PRIVATE = "Release planning is waiting on the build."
ASK = "Which team needs another check?"


class Workspace(TestCase):
    def setUp(self):
        f = self.f = fixture.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=%s,review_at=0",f.now+86400)
        f.update("UPDATE org_minds SET next_at=0 WHERE id='coordinator'")
        with store.database(f.path,write=True) as db:
            self.msg = store.event(db,f.now,"rpc","handoff","Release notes",PRIVATE,peer="engineering")
            self.room = org_chat.change(db,f.now,dict(action="create_group",title="Package review",
                                        members=["engineering","rpc"]))["group_id"]
            self.post = org_chat.post(db,f.now,dict(group_id=self.room,revision=1,
                                      body="We need a second check."),actor="engineering")["event_id"]
            self.thread = "group:"+str(self.room)

    def read(self, actor="coordinator", **data):
        with store.database(self.f.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            return dialogue.read(db,actor,self.f.now,dict(action="conversations",**data))

    def trash(self):
        with store.database(self.f.path,write=True) as db:
            org_chat_cleanup._trash(db,self.f.now,"gone",[self.room],[self.post],{})


class CoordinatorRead(Workspace):
    def test_newest_per_thread_search_original_authorship_without_reading(self):
        f = self.f
        with store.database(f.path,write=True) as db:
            reply = store.event(db,f.now,"engineering","coach","Siguiente paso",
                                "Review the versión.",peer="rpc",notify=True)
            owner = org_chat.post(db,f.now,dict(group_id=self.room,revision=1,
                                  body="Thanks to both teams."))["event_id"]
        f.restart()
        seen = f.rows("SELECT * FROM org_chat_members ORDER BY member_id")
        page = self.read()
        self.assertEqual([r["id"] for r in page["items"]],[owner,reply])
        self.assertEqual(page["items"][0]["name"],"Owner")
        self.assertEqual(page["items"][0]["title"],"Package review")
        direct = self.read(thread=PAIR)["items"]
        self.assertEqual([r["sender"] for r in direct],["engineering","rpc"])
        self.assertEqual(direct[1],dict(thread=PAIR,title="Mika Soren · Nyx Feld",id=self.msg,
                         at=fixture.NOW,sender="rpc",name="Nyx Feld",text=PRIVATE,subject="Release notes"))
        for q in ("VERSIO\u0301N","Siguiente","Mika Soren"):
            self.assertEqual(self.read(query=q)["items"][0]["id"],reply)
        self.assertEqual(self.read(query="release planning")["items"],direct[1:])
        self.assertEqual(self.read(query="package review")["items"],page["items"][:1])
        self.assertEqual(self.read(query="%")["items"],[])
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=%s",reply)[0],1)
        self.assertFalse(f.rows("SELECT * FROM org_chat_seen"))
        self.assertFalse(f.rows("SELECT * FROM org_chat_members WHERE member_id='coordinator'"))
        self.assertEqual(seen,f.rows("SELECT * FROM org_chat_members ORDER BY member_id"))

    def test_pages_have_no_duplicate_threads_or_skipped_messages(self):
        f = self.f
        with store.database(f.path,write=True) as db:
            people = [r[0] for r in db.execute("SELECT id FROM org_members ORDER BY id LIMIT 11")]
            for person in people:
                for i in range(2):
                    store.event(db,f.now,"rpc","handoff","Volunteer review",f"Check {i}.",peer=person)
            ids = [self.msg]+[store.event(db,f.now,"engineering","recognize","Results",
                                f"Check {i}.",peer="rpc") for i in range(17)]
        def pages(thread=""):
            items = []
            cursor = 0
            while True:
                page = self.read(thread=thread,before=cursor)
                self.assertLessEqual(len(page["items"]),8)
                items.extend(page["items"])
                if not page["before"]:
                    return items
                self.assertEqual(page["before"],items[-1]["id"])
                self.assertTrue(cursor==0 or page["before"]<cursor)
                cursor = page["before"]
        self.assertEqual([i["id"] for i in pages(PAIR)],list(reversed(ids)))
        all_threads = [i["thread"] for i in pages()]
        self.assertEqual(len(all_threads),13)
        self.assertEqual(len(set(all_threads)),13)

    def test_exclude_private_inferred_unsafe_held_and_cleanup_even_before_a_match(self):
        f = self.f
        f.ask("rpc","PRIVATE OWNER DM")
        with store.database(f.path,write=True) as db:
            def mail(body,title="Message"):
                return store.event(db,f.now,"rpc","handoff",title,body,peer="engineering")
            mail("My login code is 502671.")
            mail("See the attached figures.","My password is unsafe.")
            mail("Keep this confidential.")
            mail("Please ask editor@example.test.")
            store.event(db,f.now+1,"rpc","coach","Future","Not sent yet.",peer="engineering")
            guessed = mail("Historic match.")
            db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=%s",(guessed,))
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(mail("Practice."),))
            org_personal.isolate(db,mail("Private label."),{})
            from studio import org_coordination
            self.assertTrue(org_coordination.integrated(db))
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(mail("Expired study."),f.now+1))
        self.assertEqual([i["id"] for i in self.read(thread=PAIR)["items"]],[self.msg])
        self.assertNotIn("PRIVATE OWNER DM",str(self.read()))
        self.trash()
        self.assertEqual(self.read(thread=self.thread)["items"],[])
        self.assertEqual([i["id"] for i in self.read()["items"]],[self.msg])

    def test_nonempty_review_links_keep_exact_withdrawal_filter(self):
        from tests.historical_session_fixture import seed_completed
        from studio import org_knowledge, org_review_links
        f=self.f
        self.assertEqual([r["id"] for r in self.read(thread=PAIR)["items"]],[self.msg])
        with store.database(f.path,write=True) as db:
            job,note=seed_completed(db,f.now,"rpc","Verified packaging result.")
            linked=store.event(db,f.now,"rpc","handoff","Reviewed result","Additional packaging check.",peer="engineering")
            org_review_links.bind(db,linked,{job})
        self.assertEqual([r["id"] for r in self.read(thread=PAIR)["items"]],[linked,self.msg])
        self.assertEqual([r["id"] for r in self.read(query="additional packaging")["items"]],[linked])
        with store.database(f.path,write=True) as db:
            org_knowledge.withdraw(db,note,now=f.now+1)
        self.assertEqual([r["id"] for r in self.read(thread=PAIR)["items"]],[self.msg])
        self.assertEqual(self.read(query="additional packaging")["items"],[])
        f.request.assert_not_called()

    def test_actor_thread_and_cursor_validation(self):
        for actor in ("owner","rpc","engineering","studio",""):
            with self.subTest(actor=actor),self.assertRaises(store.Conflict):
                self.read(actor)
        for data in (dict(member="coordinator"),dict(before=True),dict(before=-1),dict(before=2**63),
                     dict(thread="dm:engineering"),dict(thread="group:0"),dict(thread="group:-1"),
                     dict(thread="pair:owner:rpc"),dict(thread="pair:rpc:engineering"),dict(thread="pair:rpc:rpc"),
                     dict(query=["check"]),dict(query="x"*201)):
            with self.subTest(data=data),self.assertRaises(ValueError):
                self.read(**data)
        self.f.update("INSERT INTO org_reading(member_id) VALUES('coordinator')")
        with self.assertRaises(store.Conflict):
            self.read()


    def test_only_private_coordinator_work_can_request_a_page(self):
        f = self.f
        with store.database(f.path) as db:
            def attempt(actor,query="@conversations",**extra):
                who = store.member(db,actor)
                inputs = org_lineage.Inputs()
                context = dict(you={"id":actor},**extra)
                dialogue.offer(db,who,context,inputs,f.now)
                return dialogue.lookup(db,who,query,context,inputs,f.now)
            for key in ("group_request","decision_request","team_result","group_review","public",
                        "open_checks","huddle","voice_request","voice_followup","coaching_request",
                        "team_check","calendar_changes","quality_inbox","simulation","reading_project"):
                with self.subTest(key=key):
                    self.assertEqual(attempt("coordinator",**{key:{"source":"Studio call"}}),{})
            for actor in ("engineering","rpc"):
                self.assertEqual(attempt(actor),{})
            for query in ("@conversations:dm:rpc","@conversations:pair:owner:rpc","@conversations:group:0"):
                self.assertEqual(attempt("coordinator",query),{})
            self.assertEqual(attempt("coordinator",messages=[dict(id=3832,sender="owner",kind="message",body=ASK)]),
                             {})
            who=store.member(db,"coordinator")
            self.assertEqual(dialogue.lookup(db,who,"@conversations",None,org_lineage.Inputs(),f.now),{})
            self.assertEqual(dialogue.lookup(db,who,"@conversations",{"you":{"id":"coordinator"}},org_lineage.Inputs(),f.now),{})
            page = attempt("coordinator","@conversations:before:"+str(self.post))["conversations"]
            self.assertEqual([r["id"] for r in page["items"]],[self.msg])

    def test_live_queued_question_is_not_a_private_management_request(self):
        f = self.f
        with store.database(f.path,write=True) as db:
            from studio import org_meet_chat
            event = store.event(db,f.now,"owner","message","Owner question",ASK,peer="coordinator",notify=True)
            ctx = dict(you={"id":"coordinator"},
                       messages=[dict(id=event,sender="owner",kind="message",body=ASK)])
            def request():
                inputs = org_lineage.Inputs()
                who = store.member(db,"coordinator")
                dialogue.offer(db,who,ctx,inputs,f.now)
                return dialogue.lookup(db,who,"@conversations",ctx,inputs,f.now)
            self.assertIn("conversations",request())
            org_meet_chat.queue(db,f.now,"coordinator",event,"a"*20)
            self.assertEqual(request(),{})
