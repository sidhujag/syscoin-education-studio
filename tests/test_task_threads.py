"""Exact chat receipts in a disposable local workspace. No provider or server."""
from tests import historical_session_fixture as historical_sessions
from tests import historical_hosted_receipts as archived
from unittest import TestCase

from studio import org_chat as chat, org_chat_cleanup, org_knowledge, org_projects, org_replies
from studio import org_coding, org_research, org_review_links, org_sessions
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
        return org_projects.apply(self.db,store.member(self.db,"protocol"),NOW,
            dict(action="create",id=0,title="Evidence",body="Review this work.",status="active",lead_id="auxpow"),
            work_id=work)

    def session(self):
        db = self.db
        historical_sessions.install(db,include_workflow=False)
        notice = store.event(db,NOW,"auxpow","session","A task","Requested a check.")
        turn = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
            VALUES('auxpow',1,%s,%s,'test','completed') RETURNING id""",(NOW,NOW+100)).fetchone()[0]
        note = store.remember(db,NOW,"owner","personal",store.member(db,"auxpow"),"core",
                              "Finding","The sample passed.","Reviewed")
        job = db.execute("""INSERT INTO org_sessions(turn,actor,sector,model,nonce,epoch,revision,title,kind,
            brief,helpers,cents,created,updated,state,event_id,note)
            VALUES(%s,'auxpow','protocol','test','test',1,1,'A task','research','Check',0,5,%s,%s,
                   'completed',%s,%s) RETURNING id""",(turn,NOW,NOW,notice,note)).fetchone()[0]
        return job,note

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
        org_chat_cleanup._trash(self.db,NOW,"batch",[room],[event],{})
        self.assertFalse(self.ids())
        self.assertFalse(self.keys([event],thread=thread))
        with self.assertRaises(store.Conflict):
            self.bind(event,"owner","trash:"+thread)
        org_chat_cleanup._restore(self.db,"batch")
        self.assertEqual(self.ids(),[event])
        self.assertEqual(self.keys([event],"auxpow",thread),{event:[TASK]})

    def test_misaddressed_inferred_held_simulated_and_nonchat_never_link(self):
        inferred,held,simulated = [self.send() for _ in range(3)]
        for event in (inferred,held,simulated):
            self.bind(event)
        self.db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=%s",(inferred,))
        self.db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(held,NOW+120))
        self.db.execute("INSERT INTO org_simulated_events VALUES(%s)",(simulated,))
        unknown = store.event(self.db,NOW,"protocol","progress","Internal","No chat ID.")
        for event in (inferred,held,simulated,unknown,999):
            with self.assertRaises(store.Conflict):
                self.bind(event)
        self.assertFalse(self.keys([inferred,held,simulated,unknown]))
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

    def test_steering_routes_reply_by_id_without_owner_dm_leak(self):
        job,_ = self.session()
        task = f"session:{job}"
        question = self.dm()
        self.db.execute("INSERT INTO org_steers(event,job,nonce,state) VALUES(%s,%s,'a','queued')",
                        (question,job))
        handoff = self.send()
        answer = store.event(self.db,NOW,"auxpow","handoff","Answer","I checked.",peer="protocol",
                             reply_to=handoff)
        org_replies._save(self.db,handoff,"auxpow",None,{"event":question})
        self.db.execute("UPDATE org_chat_routes SET answer=%s WHERE event=%s",(answer,handoff))
        unrelated = self.dm()
        self.assertEqual(self.ids(key=task),[answer,handoff,question])
        self.assertEqual(self.keys([question,unrelated],thread=DM),{question:[task]})
        self.assertEqual(self.keys([handoff,answer]),{handoff:[task],answer:[task]})
        self.assertNotIn(question,self.ids("coordinator",task))
        self.assertNotIn(question,self.ids("protocol",task))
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
        self.db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(assignment,NOW+60))
        self.assertFalse(self.ids(key=task))
        self.db.execute("DELETE FROM org_held_events WHERE event_id=%s",(assignment,))
        self.db.execute("INSERT INTO org_simulated_events VALUES(%s)",(assignment,))
        self.assertFalse(self.ids(key=task))

    def test_joint_brief_tracks_both_roles_and_drops_returned_draft(self):
        engineering,marketing = self.work(),self.work()
        project = self.project(marketing)
        task = f"project:{project}"
        self.db.execute("""INSERT INTO org_briefs_workflow
            (project_id,track,phase,engineering_work,marketing_work) VALUES(%s,'joint','owner',%s,%s)""",
            (project,engineering,marketing))
        first,second = self.send(work_id=engineering),self.send(work_id=marketing)
        self.assertEqual(self.ids(key=task),[second,first])
        self.db.execute("UPDATE org_briefs_workflow SET prior_marketing=marketing_work,marketing_work=NULL")
        self.assertEqual(self.ids(key=task),[first])
        self.assertEqual(self.keys([second]),{second:[f"work:{marketing}"]})
        self.db.execute("UPDATE org_briefs_workflow SET phase='archived'")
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

    def test_research_session_requires_current_scope_revision(self):
        job,_ = self.session()
        # Explicit retained task declaration for the archived source-link
        # reader; do not start the hosted Quality workflow.
        self.db.execute("""CREATE TABLE org_task_tests(
            job BIGINT PRIMARY KEY REFERENCES org_sessions(id), targets TEXT NOT NULL,
            evidence TEXT NOT NULL DEFAULT '[]')""")
        data = org_research._create(self.db,NOW,store.member(self.db,"auxpow"),"Client check",
                                    "Compare client Red.","Give the version.",["Red"],rule=None)
        scope = data["scope_id"]
        task = f"research:{scope}"
        self.db.execute("INSERT INTO org_task_tests(job,targets) VALUES(%s,'[]')",(job,))
        self.db.execute("INSERT INTO org_research_tasks VALUES(%s,%s,1,'[]','[]')",(job,scope))
        event = self.send()
        org_review_links.bind(self.db,event,[job])
        self.assertEqual(self.ids(key=task),[event])
        self.assertEqual(set(self.keys([event])[event]),{task,f"session:{job}"})
        self.db.execute("UPDATE org_research_scopes SET revision=2 WHERE id=%s",(scope,))
        self.assertFalse(self.ids(key=task))
        self.assertEqual(self.keys([event]),{event:[f"session:{job}"]})

    def test_engineering_failure_reply_requires_the_recorded_event(self):
        # Retained failed engineering job, not a new hosted assignment.
        case = self.db.execute("""INSERT INTO org_cases(revision,lead_id,title,criteria,next_action,due_at,
            call_budget,remaining_calls,status,created_at,updated_at)
            VALUES(1,'engineering','Test a patch','Check','Review',%s,2,0,'unanswered',%s,%s) RETURNING id""",
            (NOW+100,NOW,NOW)).fetchone()[0]
        notice = store.event(self.db,NOW,"rpc","case","Build failed","No binary.")
        job = self.db.execute("""INSERT INTO org_coding(case_id,revision,lead,engineer_id,epoch,repo,
            registration,base,target,branch,description,submit_pr,request_id,status,detail,updated_at,
            failure_event_id) VALUES(%s,1,'engineering','rpc',1,'demo','dev','base','target','test',
            'Test a patch',0,'test','failed','No binary.',%s,%s) RETURNING id""",(case,NOW,notice)).fetchone()[0]
        task = f"job:{job}"
        reply = store.event(self.db,NOW,"rpc","handoff","Build failed","I will recheck the logs.",
                            peer="engineering",reply_to=notice)
        self.assertEqual(self.ids(key=task),[reply])
        self.assertEqual(self.keys([reply],thread="pair:engineering:rpc"),{reply:[task]})
        self.db.execute("UPDATE org_coding SET failure_event_id=NULL")
        self.assertFalse(self.ids(key=task))

    def test_owner_attachment_and_answer_link_survive_explicit_unbind(self):
        work = self.work()
        task = f"work:{work}"
        question = self.dm()
        report = store.event(self.db,NOW,"auxpow","progress","Example","Here it is.",work_id=work)
        chat.answer(self.db,"auxpow",report,[dict(id=question,body="Please send it.")])
        self.assertFalse(self.ids(key=task))  # Legacy auto-attachment of an unrelated deliverable.
        archived.link_update(self.db,report,work)
        self.assertEqual(self.ids(key=task),[report,question])
        self.assertFalse(self.items(key=task)[0]["explicit"])
        self.bind(report,thread=DM,key=task)
        self.assertTrue(self.items(key=task)[0]["explicit"])
        threads.unbind(self.db,NOW,"owner",task,DM,report)
        self.assertFalse(self.items(key=task)[0]["explicit"])
        self.assertEqual(self.keys([report,question],thread=DM),{report:[task],question:[task]})
        self.db.execute("INSERT INTO org_simulated_work VALUES(%s)",(work,))
        self.assertFalse(self.ids(key=task))

    def test_withdrawal_invalidates_explicit_and_review_derived_edges(self):
        job,note = self.session()
        event = self.send()
        org_review_links.bind(self.db,event,[job])
        self.bind(event)
        self.assertEqual(set(self.keys([event])[event]),{TASK,f"session:{job}"})
        self.assertEqual(self.ids(),[event])
        org_knowledge.withdraw(self.db,note,now=NOW)
        self.reopen()
        self.assertFalse(self.ids())
        self.assertFalse(self.ids(key=f"session:{job}"))
        self.assertFalse(self.keys([event]))
        with self.assertRaises(store.Conflict):
            self.bind(event)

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
