"""The coordinator can read the team chat index without joining or delivering anything."""
import json
from unittest import TestCase
from unittest.mock import Mock

from studio import cloud_provider, cloud_tools, org_chat, org_chat_cleanup, org_lineage
from studio import org_peer_dialogue as dialogue, org_personal, org_store as store
from tests import test_org_runtime as fixture


PAIR = "pair:engineering:rpc"
SUMMARY = "A second packaging check would help."
PRIVATE = "Release planning is waiting on the build."
ASK = "Which team needs another check?"


class Workspace(TestCase):
    def setUp(self):
        f = self.f = fixture.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+86400)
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
            db.execute("PRAGMA query_only=ON")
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
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?",reply)[0],1)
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
            db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=?",(guessed,))
            db.execute("INSERT INTO org_simulated_events VALUES(?)",(mail("Practice."),))
            org_personal.isolate(db,mail("Private label."),{})
            from studio import org_coordination
            self.assertTrue(org_coordination.integrated(db))
            db.execute("INSERT INTO org_held_events VALUES(?,?)",(mail("Expired study."),f.now+1))
        self.assertEqual([i["id"] for i in self.read(thread=PAIR)["items"]],[self.msg])
        self.assertNotIn("PRIVATE OWNER DM",str(self.read()))
        self.trash()
        self.assertEqual(self.read(thread=self.thread)["items"],[])
        self.assertEqual([i["id"] for i in self.read()["items"]],[self.msg])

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


class HostedRead(Workspace):
    def use_lookup(self, *, query="@conversations", owner=True, before=None, during=None):
        f = self.f
        f.swarm.org_cloud_engineering = True
        if owner:
            self.question = f.ask("coordinator",ASK)
        def provider(*args,**options):
            self.assertEqual(args[2]["you"]["id"],"coordinator")
            if "continuation" not in options:
                self.assertNotIn(PRIVATE,str(args[2]))
                self.assertIn("@conversations",args[4])
                self.assertTrue(options["lookup"])
                options["before_send"]()
                return cloud_tools.Search(query,"search_chat",[]),fixture.USAGE
            self.page = options["continuation"][1]["conversations"]
            self.assertTrue(self.page["items"])
            f.now+=10
            return f.provider(*args,**options)
        request = Mock(spec=cloud_provider.Provider,side_effect=provider)
        request.routed.return_value = request
        f.swarm.org_api_request = request
        self.assertTrue(f.tick(report=SUMMARY,memory=SUMMARY,team_lesson=SUMMARY,focus=SUMMARY,
                               messages=[fixture.mail("engineering",SUMMARY),fixture.mail("owner",SUMMARY)],
                               deliverable=fixture.BRIEF,before=before,during=during))
        self.assertEqual(request.call_count,2)
        self.assertEqual(f.one("SELECT count(*) FROM org_work")[0],0)
        self.assertFalse(f.rows("SELECT * FROM org_notes WHERE body=?",SUMMARY))
        self.assertFalse(f.rows("SELECT * FROM org_minds WHERE focus=?",SUMMARY))
        self.assertFalse(f.rows("SELECT * FROM org_events WHERE peer_id='engineering' AND body=?",SUMMARY))

    def test_private_answer_is_not_forwarded_or_recalled_automatically(self):
        f = self.f
        self.use_lookup()
        self.assertEqual([i["id"] for i in self.page["items"]],[self.post,self.msg])
        self.assertEqual(f.usage()["calls"],2)
        f.restart()
        report = f.one("SELECT e.* FROM org_events e JOIN org_chat_answers a ON a.report=e.id WHERE a.message=?",
                      self.question)
        self.assertEqual(report["body"],SUMMARY)
        self.assertEqual({r[0] for r in f.rows("SELECT event FROM org_private_exchanges")},{self.question,report["id"]})
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE kind='owner_update'"))
        f.ask("coordinator","When is the demo?")
        f.tick(after=60)
        self.assertNotIn(SUMMARY,json.dumps(f.sent[-1]))
        self.assertNotIn(ASK,json.dumps(f.sent[-1]))

    def test_voluntary_private_recommendation_on_scheduled_check(self):
        self.use_lookup(owner=False,query="@conversations:"+PAIR+" Release")
        f = self.f
        self.assertEqual([i["id"] for i in self.page["items"]],[self.msg])
        self.assertEqual(f.usage()["calls"],2)
        event = f.one("""SELECT e.id,e.body FROM org_chat_log l JOIN org_events e ON l.event_id=e.id
                       WHERE l.thread='dm:coordinator' AND e.kind='owner_update'""")
        self.assertEqual(event["body"],SUMMARY)
        self.assertTrue(f.rows("SELECT 1 FROM org_private_exchanges WHERE event=?",event["id"]))
        self.assertFalse(f.rows("SELECT * FROM org_chat_answers"))

    def test_removal_after_lookup_interrupts_before_sending(self):
        self.use_lookup(query="@conversations:"+self.thread,before=self.trash)
        self.assertEqual(len(self.f.sent),0)
        self.assertFalse(self.f.rows("SELECT * FROM org_chat_answers"))
        self.assertEqual(self.f.one("SELECT unread FROM org_events WHERE id=?",self.question)[0],1)

    def test_removal_in_flight_blocks_reply(self):
        self.use_lookup(query="@conversations:"+self.thread,during=self.trash)
        self.assertEqual(len(self.f.sent),1)
        self.assertFalse(self.f.rows("SELECT * FROM org_chat_answers"))
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")

    def test_unrelated_room_cleanup_does_not_interrupt_selected_pair(self):
        self.use_lookup(query="@conversations:"+PAIR,during=self.trash)
        self.assertTrue(self.f.rows("SELECT 1 FROM org_chat_answers WHERE message=?",self.question))

    def test_only_private_coordinator_work_can_request_a_page(self):
        f = self.f
        with store.database(f.path) as db:
            def attempt(actor,query="@conversations",**extra):
                who = store.member(db,actor)
                inputs = org_lineage.Inputs()
                context = dict(you={"id":actor},**extra)
                dialogue.offer(db,who,context,inputs,f.now)
                return cloud_tools.search(db,who,query,None,inputs,[],f.now,context=context)
            for key in ("group_request","decision_request","team_result","group_review","public",
                        "open_checks","huddle","voice_request","voice_followup","coaching_request",
                        "team_check","calendar_changes","quality_inbox","simulation","reading_project"):
                with self.subTest(key=key):
                    self.assertEqual(attempt("coordinator",**{key:{"source":"Studio call"}}),{"matches":[]})
            for actor in ("engineering","rpc"):
                self.assertEqual(attempt(actor),{"matches":[]})
            for query in ("@conversations:dm:rpc","@conversations:pair:owner:rpc","@conversations:group:0"):
                self.assertEqual(attempt("coordinator",query),{"matches":[]})
            self.assertEqual(attempt("coordinator",messages=[dict(id=3832,sender="owner",kind="message",body=ASK)]),
                             {"matches":[]})
            self.assertEqual(cloud_tools.search(db,store.member(db,"coordinator"),"@conversations",None,
                             org_lineage.Inputs(),[],f.now),{"matches":[]})
            self.assertEqual(cloud_tools.search(db,store.member(db,"coordinator"),"@conversations",None,
                             org_lineage.Inputs(),[],f.now,context={"you":{"id":"coordinator"}}),{"matches":[]})
            self.assertEqual(cloud_tools.search(db,store.member(db,"coordinator"),"@conversations",None,
                             org_lineage.Inputs(),[],f.now,notes_only=True),[])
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
                return cloud_tools.search(db,who,"@conversations",None,inputs,[],f.now,context=ctx)
            self.assertIn("conversations",request())
            org_meet_chat.queue(db,f.now,"coordinator",event,"a"*20)
            self.assertEqual(request(),{"matches":[]})

    def reviewed(self):
        from studio import org_capacity, org_review_links, org_sessions
        from tests import test_org_quality as quality
        f = self.f
        f.swarm.org_parallelism = 2
        q = quality.Quality()
        with store.database(f.path,write=True) as db:
            org_capacity.start(db,2,f.now,deployment="",ceiling=2)
            q.configure(db,f.swarm.org_api_model)
            q.boss = store.member(db,quality.AUTHOR)["parent_id"]
            self.job = q.launch(db)
            self.source = q.finish(db,self.job)
            self.assertEqual(q.review(db,quality.vote(self.job)),"met")
            org_sessions.configure(db,f.now+10,dict(revision=1,daily=0),model=f.swarm.org_api_model,key_revision=1)
            org_review_links.bind(db,self.msg,{self.job})
        f.now+=60

    def correct(self):
        from studio import org_knowledge
        f = self.f
        f.now+=1
        with store.database(f.path,write=True) as db:
            org_knowledge.supersede(db,self.source,now=f.now,title="Correction",
                                    body="The check has changed.",source="Revised facts")

    def test_correction_is_checked_again_on_commit_even_if_message_text_is_unchanged(self):
        self.reviewed()
        self.use_lookup(query="@conversations:"+PAIR,during=self.correct)
        self.assertEqual([i["id"] for i in self.page["items"]],[self.msg])
        self.assertEqual(self.read(thread=PAIR)["items"],[])
        self.assertFalse(self.f.rows("SELECT * FROM org_chat_answers"))

    def test_subsequent_withdrawal_holds_the_answer_too(self):
        self.reviewed()
        self.use_lookup(query="@conversations:"+PAIR)
        self.correct()
        f = self.f
        f.restart()
        with store.database(f.path) as db:
            page = org_chat.history(db,f.now,"dm:coordinator",owner=True)
            self.assertTrue(page["items"][-1]["held"])
            self.assertNotIn(SUMMARY,str(page))
            self.assertFalse(dialogue.read(db,"coordinator",f.now,dict(action="conversations",thread=PAIR))["items"])

    def test_withdrawn_group_heading_is_not_read_from_an_unrelated_post(self):
        self.reviewed()
        from studio import org_review_links
        f = self.f
        with store.database(f.path,write=True) as db:
            org_review_links.bind(db,self.post,{self.job})
            db.execute("CREATE TABLE org_group_titles(room INTEGER,event INTEGER,job INTEGER)")
            db.execute("INSERT INTO org_group_titles VALUES(?,?,?)",(self.room,self.post,self.job))
            new = org_chat.post(db,f.now,dict(group_id=self.room,revision=1,body="Mark the new agenda."),
                                actor="rpc")["event_id"]
        self.assertEqual(self.read(thread=self.thread)["items"][0]["title"],"Package review")
        self.correct()
        page = self.read(thread=self.thread)
        self.assertEqual([r["id"] for r in page["items"]],[new])
        self.assertEqual(page["items"][0]["text"],"Mark the new agenda.")
        self.assertNotIn("Package review",str(page))


class Wire(TestCase):
    def test_provider_receives_only_explicit_results_and_no_other_owner_dm(self):
        from tests import test_cloud_context as wire
        from studio import org_dialogue, org_spoken
        p = wire.Packet()
        self.addCleanup(p.doCleanups)
        p.setUp()
        f = p.f
        with store.database(f.path,write=True) as db:
            store.event(db,f.now,"rpc","handoff","Release notes",PRIVATE,peer="engineering")
            store.event(db,f.now,"owner","message","Private","Private owner example.",peer="engineering")
            store.event(db,f.now,"rpc","coach","Private","I will ask title@example.test.",peer="engineering")
        p.lookup = "@conversations:"+PAIR
        first = p.turn(question=ASK)
        self.assertNotIn(PRIVATE,str(first))
        self.assertEqual(len(p.packets),2)
        result = json.loads(p.packets[-1]["input"][-1]["output"])
        self.assertEqual([r["text"] for r in result["conversations"]["items"]],[PRIVATE])
        self.assertNotIn("Private owner example",str(p.packets))
        self.assertNotIn("title@example",str(p.packets))
        with store.database(f.path) as db:
            page = org_chat.history(db,f.now,"dm:coordinator",owner=True)
            self.assertIn("Checking the example.",str(page))
            self.assertEqual(org_spoken.history(db,"coordinator",f.now),[])
            self.assertFalse(org_dialogue.rows(db,"coordinator",f.now,direct=True))
