"""Exact chat receipts in a disposable local workspace. No provider or server."""
from unittest import TestCase

from tests import historical_work_receipts
from studio import org_chat as chat, org_chat_cleanup, org_knowledge, org_projects, org_replies
from studio import org_store as store, org_task_threads as threads
from tests.native_pg_fixture import native_workspace, reopen_workspace


NOW = 1800000000
PAIR = "pair:auxpow:protocol"
DM = "dm:auxpow"
TASK = "peer:23"


class TaskThreads(TestCase):
    def setUp(self):
        self.path = self.enterContext(native_workspace("demo",now=NOW))
        self._db_scope = None
        self.reopen()
        self.addCleanup(self._close_db)

    def _close_db(self):
        if self._db_scope is not None:
            self._db_scope.__exit__(None,None,None)
            self._db_scope=None

    def reopen(self):
        if self._db_scope is not None:
            self._close_db()
            self.path=reopen_workspace(self,self.path)
            self.addCleanup(self._close_db)
        self._db_scope=store.database(self.path,write=True)
        self.db=self._db_scope.__enter__()

    def send(self, body="The release sample passed.", **fields):
        return store.event(self.db,NOW,"protocol","handoff","Example",body,peer="auxpow",**fields)

    def dm(self, body="Can you check that result?", **fields):
        return store.event(self.db,NOW,"owner","message","Request",body,peer="auxpow",**fields)

    def bind(self, event, actor="owner", thread=PAIR, key=TASK):
        return threads.bind(self.db,NOW,actor,key,thread,event)

    def items(self, actor="owner", key=TASK):
        return threads.linked(self.db,NOW,actor,key)["items"]

    def ids(self, *args, **kwargs):
        return [item["id"] for item in self.items(*args,**kwargs)]

    def keys(self, events, actor="owner", thread=PAIR):
        return threads.keys(self.db,NOW,actor,thread,events)

    def group(self):
        room = chat.change(self.db,NOW,dict(action="create_group",members=["auxpow","protocol"],
                                             title="Review group"))["group_id"]
        event = chat.post(self.db,NOW,dict(group_id=room,revision=1,body="Use the latest sample."))["event_id"]
        return room,"group:"+str(room),event

    def work(self):
        return self.db.execute("""INSERT INTO org_work(member_id,version,created_at,kind,title,body,sources)
            VALUES('protocol',1,%s,'brief','Evidence','Keep the draft private.','[]') RETURNING id""",(NOW,)).fetchone()[0]

    def project(self, work=None):
        return historical_work_receipts.seed_project_update(self.db,store.member(self.db,"protocol"),NOW,
            dict(action="create",id=0,title="Evidence",body="Review this work.",status="active",lead_id="auxpow"),
            work_id=work)


    def test_restart_is_idempotent_without_copying_a_private_body(self):
        event = self.send()
        other = self.send()
        self.assertEqual(self.keys([event,other]),{})
        self.assertFalse(self.db.execute("SELECT 1 FROM org_task_threads").fetchone())
        first = self.bind(event,"protocol")
        self.assertEqual(self.bind(event,"protocol"),first)
        self.assertEqual(first,dict(key=TASK,thread=PAIR,event=event,linked=True))
        self.reopen()
        self.assertEqual(self.ids(),[event])
        self.assertEqual(self.keys([other,event]),{event:[TASK]})
        self.assertNotIn("sample",str(tuple(self.db.execute("SELECT * FROM org_task_threads").fetchone())))
        self.db.execute("UPDATE org_events SET body='Corrected observation.' WHERE id=%s",(event,))
        self.assertEqual(self.items()[0]["body"],"Corrected observation.")

    def test_author_or_owner_can_unlink_but_other_participant_cannot(self):
        event = self.send()
        self.bind(event,"auxpow")
        with self.assertRaises(store.Conflict):
            threads.unbind(self.db,NOW,"protocol",TASK,PAIR,event)
        for actor in ("auxpow","owner"):
            self.bind(event,"auxpow")
            for _ in range(2):
                self.assertFalse(threads.unbind(self.db,NOW,actor,TASK,PAIR,event)["linked"])
            self.assertFalse(self.ids())
            self.assertFalse(self.keys([event]))

    def test_coordinator_reads_safe_team_messages_but_cannot_bind_for_colleagues(self):
        event = self.send()
        private = self.send("Confidential. Keep this to yourself.")
        for key in (event,private):
            self.bind(key)
        self.assertEqual(self.ids(),[private,event])
        for actor in ("coordinator","auxpow","protocol"):
            self.assertEqual(self.ids(actor),[event])
            self.assertEqual(self.keys([event,private],actor),{event:[TASK]})
        for outsider in ("marketing","coordinator","nonexistent"):
            with self.assertRaises(store.Conflict):
                self.bind(event,outsider)
        self.assertFalse(self.ids("marketing"))
        self.db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='protocol'",(NOW,))
        self.assertFalse(self.ids("protocol"))

    def test_owner_dm_never_enters_another_members_view(self):
        event = self.dm()
        self.bind(event,"auxpow",DM)
        for actor in ("owner","auxpow"):
            self.assertEqual(self.ids(actor),[event])
        for actor in ("protocol","coordinator"):
            with self.assertRaises(store.Conflict):
                self.bind(event,actor,DM)
            self.assertFalse(self.ids(actor))
            self.assertFalse(self.keys([event],actor,DM))
        self.db.execute("INSERT INTO org_private_exchanges VALUES(%s)",(event,))
        self.assertFalse(self.ids("auxpow"))
        self.assertEqual(self.ids(),[event])

    def test_current_group_membership_required_after_rejoin(self):
        room,thread,event = self.group()
        self.bind(event,"auxpow",thread)
        self.assertEqual(self.ids("protocol"),[event])
        for action,version in (("remove_group",1),("add_group",2)):
            chat.change(self.db,NOW,dict(action=action,revision=version,group_id=room,members=["protocol"]))
            self.assertFalse(self.ids("protocol"))
            with self.assertRaises(store.Conflict):
                self.bind(event,"protocol",thread)
        self.assertEqual(self.ids(),[event])
        self.assertEqual(self.ids("auxpow"),[event])
        self.assertEqual(self.ids("coordinator"),[event])

    def test_trash_hides_both_directions_and_restore_rechecks_membership(self):
        room,thread,event = self.group()
        self.bind(event,"owner",thread)
        org_chat_cleanup._trash(self.db,NOW,"batch",[room],[event])
        self.assertFalse(self.ids())
        self.assertFalse(self.keys([event],thread=thread))
        with self.assertRaises(store.Conflict):
            self.bind(event,"owner","trash:"+thread)
        org_chat_cleanup._restore(self.db,"batch")
        self.assertEqual(self.ids(),[event])
        self.assertEqual(self.keys([event],"auxpow",thread),{event:[TASK]})

    def test_misaddressed_inferred_simulated_and_nonchat_never_link(self):
        inferred,simulated = [self.send() for _ in range(2)]
        for event in (inferred,simulated):
            self.bind(event)
        self.db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=%s",(inferred,))
        self.db.execute("INSERT INTO org_simulated_events VALUES(%s)",(simulated,))
        unknown = store.event(self.db,NOW,"protocol","progress","Internal","No chat ID.")
        for event in (inferred,simulated,unknown,999):
            with self.assertRaises(store.Conflict):
                self.bind(event)
        self.assertFalse(self.keys([inferred,simulated,unknown]))
        self.assertFalse(self.ids())
        current = self.send()
        with self.assertRaises(store.Conflict):
            self.bind(current,thread=DM)
        self.bind(current)
        self.assertFalse(self.keys([current],thread=DM))
        self.db.execute("UPDATE org_chat_log SET thread='pair:auxpow:marketing' WHERE event_id=%s",(current,))
        self.assertFalse(self.ids())

    def test_bad_keys_and_event_types(self):
        event = self.send()
        for key in (None,True,"peer:0","project:01","work:1x","case:-1","job:9223372036854775808","billing:1"):
            with self.assertRaises(ValueError):
                self.bind(event,key=key)
        for value in (False,True,0,1.0,"1",2**63):
            with self.assertRaises(ValueError):
                self.bind(value)
        with self.assertRaises(ValueError):
            threads.linked(self.db,NOW,"owner",TASK,before=True)

    def test_cursor_filters_invisible_rows_without_shifting_under_new_traffic(self):
        events = [self.send(str(i)) for i in range(threads.PAGE+3)]
        for event in events:
            self.bind(event)
        self.db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=%s",(events[-1],))
        first = threads.linked(self.db,NOW,"owner",TASK)
        self.assertEqual(len(first["items"]),threads.PAGE)
        self.assertEqual(first["before"],first["items"][-1]["id"])
        self.bind(self.send())
        last = threads.linked(self.db,NOW,"owner",TASK,before=first["before"])
        self.assertEqual(last["before"],0)
        self.assertEqual([i["id"] for i in first["items"]+last["items"]],events[-2::-1])

    def test_current_decision_routes_reply_by_id_without_owner_dm_leak(self):
        work = self.work()
        task = f"work:{work}"
        question = store.event(self.db,NOW,"protocol","owner","Review","Approve the draft?",
                               attention=True,work_id=work)
        direction = store.event(self.db,NOW,"owner","decision","Direction","Proceed with review.",
                                peer="protocol",reply_to=question,work_id=work)
        handoff = self.send()
        answer = store.event(self.db,NOW,"auxpow","handoff","Answer","I checked.",peer="protocol",
                             reply_to=handoff)
        org_replies._save(self.db,handoff,"auxpow",None,{"event":direction})
        self.db.execute("UPDATE org_chat_routes SET answer=%s WHERE event=%s",(answer,handoff))
        unrelated = self.dm()
        self.assertEqual(self.ids(key=task),[answer,handoff,direction,question])
        self.assertEqual(self.keys([direction,unrelated],thread="dm:protocol"),{direction:[task]})
        self.assertEqual(self.keys([handoff,answer]),{handoff:[task],answer:[task]})
        self.assertNotIn(question,self.ids("coordinator",task))
        self.assertNotIn(question,self.ids("auxpow",task))
        self.assertFalse(self.db.execute("SELECT 1 FROM org_task_threads").fetchone())

    def test_attached_brief_uses_exact_submission_and_handoff_pins(self):
        work = self.work()
        project = self.project(work)
        item,task = f"work:{work}",f"project:{project}"
        handoff = self.send(work_id=work)
        unrelated = self.send()
        self.assertEqual(set(self.keys([handoff,unrelated])[handoff]),{item,task})
        self.assertEqual(self.ids(key=task),[handoff])
        self.assertEqual(self.ids(key=item),[handoff])
        self.assertNotIn(unrelated,self.keys([unrelated]))
        self.db.execute("UPDATE org_attachment_pins SET version=version+1 WHERE kind='update'")
        self.assertFalse(self.ids(key=task))
        self.assertEqual(self.ids(key=item),[handoff])
        self.db.execute("DELETE FROM org_attachment_pins WHERE kind='handoff'")
        self.assertFalse(self.ids(key=item))
        self.assertFalse(self.keys([handoff]))

    def test_reply_to_assignment_does_not_turn_notification_into_chat(self):
        project = self.project()
        task = f"project:{project}"
        assignment = self.db.execute("SELECT assignment_id FROM org_projects WHERE id=%s",(project,)).fetchone()[0]
        reply = store.event(self.db,NOW,"auxpow","handoff","Assigned","I can take that.",
                              peer="protocol",reply_to=assignment)
        self.send("I can take that.")
        self.assertEqual(self.ids(key=task),[reply])
        self.assertEqual(self.keys([assignment,reply]),{reply:[task]})
        self.db.execute("INSERT INTO org_simulated_events VALUES(%s)",(assignment,))
        self.assertFalse(self.ids(key=task))

    def test_confirmed_owner_decision_work_and_its_question(self):
        work = self.work()
        task = f"work:{work}"
        question = store.event(self.db,NOW,"protocol","owner","Review","Approve the draft?",
                               attention=True,work_id=work)
        answer = store.event(self.db,NOW,"owner","decision","Direction","Proceed with review.",
                             peer="protocol",reply_to=question,work_id=work)
        self.assertEqual(self.ids(key=task),[answer,question])
        self.assertEqual(self.keys([question],thread="dm:protocol"),{question:[task]})
        self.db.execute("UPDATE org_events SET work_id=NULL WHERE id=%s",(question,))
        self.assertFalse(self.ids(key=task))


    def test_report_without_a_receipt_does_not_link_work(self):
        work = self.work()
        task = f"work:{work}"
        # Match the actual author and prove the answer is visible in this DM.
        question = store.event(self.db,NOW,"owner","message","Request","Please send it.",peer="protocol")
        report = store.event(self.db,NOW,"protocol","progress","Example","Here it is.",work_id=work)
        chat.answer(self.db,"protocol",report,[dict(id=question,body="Please send it.")])
        page = chat.history(self.db,NOW,"dm:protocol",owner=True)
        self.assertEqual({m["id"]:m["answers"] for m in page["items"]}, {question:[],report:[question]})
        self.assertFalse(self.ids(key=task))
        self.assertFalse(self.keys([report,question],thread="dm:protocol"))

    def test_decision_and_question_link_survive_explicit_unbind(self):
        work = self.work()
        task,thread = f"work:{work}","dm:protocol"
        question = store.event(self.db,NOW,"protocol","owner","Review","Approve the draft?",
                               attention=True,work_id=work)
        answer = store.event(self.db,NOW,"owner","decision","Direction","Proceed with review.",
                             peer="protocol",reply_to=question,work_id=work)
        self.assertEqual(self.ids(key=task),[answer,question])
        self.assertFalse(self.items(key=task)[0]["explicit"])
        self.bind(answer,thread=thread,key=task)
        self.assertTrue(self.items(key=task)[0]["explicit"])
        threads.unbind(self.db,NOW,"owner",task,thread,answer)
        self.assertFalse(self.items(key=task)[0]["explicit"])
        self.assertEqual(self.keys([answer,question],thread=thread),{answer:[task],question:[task]})
        self.db.execute("INSERT INTO org_simulated_work VALUES(%s)",(work,))
        self.assertFalse(self.ids(key=task))

    def test_corrected_owner_message_never_replayed_as_current_to_a_member(self):
        event = self.dm("The Cypress budget is 0.25 SYS.")
        self.bind(event,thread=DM)
        self.assertEqual(self.ids("auxpow"),[event])
        amended=self.dm("The Cypress budget is 0.12 SYS.",reply_to=event)
        from studio import org_chat_sources
        org_chat_sources.add(self.db,NOW,"owner",amended,event)
        self.reopen()
        self.assertEqual(self.ids("auxpow"),[event])  # retained discussion, not live evidence
        self.assertEqual(self.items("auxpow")[0]["superseded_by"],amended)
        self.assertEqual(self.keys([event],"auxpow",DM),{event:[TASK]})
        with self.assertRaises(store.Conflict):
            self.bind(event,"auxpow",DM,key="peer:24")

    def test_owner_submission_links_seek_only_the_selected_work(self):
        from studio import org_worklog
        from tests.native_pg_metrics import trace_statements

        work = self.work()
        self.project(work)
        other = self.work()
        historical_work_receipts.seed_project_update(self.db,store.member(self.db,"protocol"),NOW,
            dict(action="create",id=0,title="Unrelated evidence",body="Review separate work.",status="active",lead_id="auxpow"),
            work_id=other)
        def evidence(ident):
            question = store.event(self.db,NOW,"protocol","owner","Review","Approve this draft?",
                                   attention=True,work_id=ident)
            answer = store.event(self.db,NOW,"owner","decision","Direction","Proceed with review.",
                                 peer="protocol",reply_to=question,work_id=ident)
            handoff = self.send(work_id=ident)
            return [handoff,answer,question]
        expected = evidence(work)
        evidence(other)
        selector = dict(item=f"work:{work}")
        with trace_statements() as queries:
            page = org_worklog.View(self.db,NOW,"owner").read(selector)["links"]
        self.assertEqual([m["id"] for m in page["items"]],expected)
        self.assertEqual(page["before"],0)
        anchor, = [q for q in queries if "WITH anchors(task,origin,work)" in q]
        self.assertIn("d.work_id=%(work)s",anchor)
        self.assertIn("a.work_id=%(work)s",anchor)
        self.assertNotIn("org_project_updates",anchor)
        with self.assertRaises(store.Conflict):
            org_worklog.View(self.db,NOW,"protocol").read(selector)
