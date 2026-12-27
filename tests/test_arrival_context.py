"""Signed private owner lookups on an independent team, with no model or network."""
from tests import historical_session_fixture as historical_sessions
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import agent_arrival, agent_arrival_mail as mail, organization, org_chat
from studio import org_knowledge, org_meet_chat, org_project_sources, org_projects, org_review_links, org_sessions
from studio import org_personal, org_store as store
from studio.agent import Agent
from studio.agent_resources import Client
from studio.agent_store import digest, encode
from tests import test_peer_tasks as tasks
from tests.test_peer_records import need, recipe
from tests.native_pg_fixture import reopen_workspace
from tests.borrowed_fixture import setup_fixture
from tests.native_signed_checks import measured as native_measure, schema as native_schema, unvalidated_fks


WORK = dict(action="worklog")
INDEX = dict(action="conversations", query="")
ANSWER = "The build needs another check."


class Context(TestCase):
    def setUp(self):
        self.t = setup_fixture(self,tasks.Tasks())
        self.p = self.t.p
        self.p.service.swarm.model_provider = "local"
        self.aster, self.ada, self.bob, self.dan = [
            Client(c.agent, self.p.exchange) for c in (self.t.aster, self.t.ada, self.t.bob, self.t.dan)]
        self.b, self.d = self.bob.sync()["actor"], self.dan.sync()["actor"]
        self.key = f"peer:{self.t.key}"

    def restart(self):
        workspace=reopen_workspace(self,self.p.path)
        self.p.path=self.p.service.swarm.db_path=workspace
        self.p.service.pool=workspace.pool

    def owner(self, action, **fields):
        with self.p.db() as db:
            version = store.settings(db)["version"]
        return organization.act(self.p.service.swarm, dict(action=action, version=version,
            request_id=uuid4().hex, **fields), now=self.p.now)

    def call(self, client, action, data):
        return agent_arrival.call(client.agent, action, data, self.p.exchange)["result"]

    def request(self, client, event):
        inbox = self.call(client, "poll", {})["messages"]
        return dict(event=event, source=next(m["source"] for m in inbox if m["id"] == event))

    def ask(self, client, body="Which build still needs help?"):
        event = self.owner("message", member_id=client.sync()["actor"], body=body)["event_id"]
        return self.request(client, event)

    def read(self, client, source, lookup):
        request = dict(source, lookup=lookup)
        result = self.call(client, "poll", request)
        self.assertEqual(set(result), {"page","check"})
        self.assertEqual(result["check"], digest([source["source"], lookup, result["page"]]))
        return result["page"], dict(request, check=result["check"], body=ANSWER)

    def pair(self):
        with self.p.db() as db:
            event = store.event(db, self.p.now, self.b, "handoff", "Build", "Packaging needs help.", peer=self.d)
        return org_chat.pair(self.b, self.d), event

    def test_private_manager_worklog_can_select_existing_member_and_page_filters(self):
        target=self.t.post(self.t.bob,need(audience="team"))
        key=f"peer:{target}"
        for index in range(17):
            self.p.now+=1
            self.t.post(self.t.dan,dict(need(),title=f"Other public task {index}"))
        first=self.ada.worklog()
        self.assertNotIn(key,{item["key"] for item in first["items"]})
        self.assertTrue(first["before"])
        source=self.ask(self.ada,"What is your report currently working on?")
        filtered=dict(WORK,member=self.b,before="")
        older=dict(WORK,member="",before=first["before"])
        detail=dict(WORK,item=key,before=0,linked_before=0,outputs_before=0)
        for lookup in (filtered,older,detail):
            page,reply=self.read(self.ada,source,lookup)
            expected=self.ada.resource(lookup)
            expected.pop("now",None)
            self.assertEqual(page,expected)
            if "items" in page:
                self.assertIn(key,{item["key"] for item in page["items"]})
            else:
                self.assertEqual(page["card"]["key"],key)
        outside=self.ask(self.dan)
        page,_=self.read(self.dan,outside,filtered)
        self.assertNotIn(key,{item["key"] for item in page["items"]})
        self.assertRaises(ValueError,self.read,self.dan,outside,detail)
        _,reply=self.read(self.ada,source,filtered)
        self.assertRaises(ValueError,self.call,self.ada,"deliver",dict(reply,lookup=older))
        self.bob.withdraw(target,grant=self.bob.sync()["grant"],operation="withdraw-report-task")
        self.assertRaises(ValueError,self.call,self.ada,"deliver",reply)
        fresh,reply=self.read(self.ada,source,filtered)
        self.assertNotIn(key,{item["key"] for item in fresh["items"]})
        self.call(self.ada,"deliver",reply)

    def test_worklog_delay_lost_delivery_and_restart_leave_one_private_answer(self):
        source = self.ask(self.bob)
        expected = self.bob.worklog()
        expected.pop("now")
        page, reply = self.read(self.bob, source, WORK)
        self.assertEqual(page, expected)
        self.p.now += 30
        self.assertEqual(self.read(self.bob, source, WORK), (page, reply))
        self.assertEqual(self.request(self.bob, source["event"]), source)
        def lose(packet):
            self.p.exchange(packet)
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            agent_arrival.call(self.bob.agent, "deliver", reply, lose)
        self.restart()
        reopened = Client(Agent(self.bob.agent.path), self.p.exchange)
        sent = self.call(reopened, "deliver", reply)
        self.assertEqual(sent["state"], "delivered")
        self.assertRaises(ValueError, self.call, reopened, "deliver", dict(reply, body="New text."))
        self.assertRaises(ValueError, self.call, reopened, "poll", dict(source, lookup=WORK))
        with self.p.db() as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT report,message FROM org_chat_answers")],
                             [(sent["event"], source["event"])])
            self.assertEqual({r[0] for r in db.execute("SELECT event FROM org_private_exchanges")},
                             {sent["event"], source["event"]})
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_events e WHERE e.id IN (%s,%s)"+org_chat.replay_filter(db),
                                        (sent["event"], source["event"])).fetchone())

    def test_owner_wording_is_bound_to_the_current_dm_and_never_opens_a_source(self):
        with self.p.db() as db:
            store.event(db, self.p.now, self.b, "handoff", "Review",
                        "Confidential rehearsal for Indigo.", peer=self.d)
            isolated = store.event(db, self.p.now, self.b, "handoff", "Review",
                                   "Saffron rehearsal.", peer=self.d)
            org_personal.isolate(db, isolated, {})
        first = self.ask(self.aster, "How did our confidential rehearsal go?")
        second = self.ask(self.aster, "What else did you find?")
        page, reply = self.read(self.aster, first, INDEX)
        self.assertEqual(page["items"], [])
        _, other = self.read(self.aster, second, INDEX)
        answer = "I found no result for our confidential rehearsal."
        self.assertRaises(ValueError, self.call, self.aster, "deliver", dict(other, body=answer, check=reply["check"]))
        sent = self.call(self.aster, "deliver", dict(reply, body=answer))
        self.assertEqual(self.request(self.aster, second["event"]), second)
        with self.p.db() as db:
            self.assertEqual({r[0] for r in db.execute("SELECT event FROM org_private_exchanges")},
                             {isolated, first["event"], sent["event"]})
        spanish = self.ask(self.bob, "¿Quién revisa la presentación privada?")
        _, reply = self.read(self.bob, spanish, WORK)
        self.call(self.bob, "deliver", dict(reply, body="Reviso la presentación privada."))

    def test_deliberate_private_answer_is_not_a_keyword_permission_check(self):
        source = self.ask(self.bob, "Check the private build.")
        _, reply = self.read(self.bob, source, WORK)
        for extra in ("A join1_ invitation", "api_key="+"x"*32):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.call(self.bob, "deliver", dict(reply, body=extra))
        self.assertEqual(self.request(self.bob, source["event"]), source)
        self.call(self.bob, "deliver", dict(reply, body="See Project #2. Ask name@example.test."))

    def test_only_coordinator_can_review_unrelated_pairs_groups_or_the_index(self):
        thread, event = self.pair()
        room = self.owner("create_group", title="Build check", members=[self.b,self.d])["group_id"]
        self.owner("group_message", group_id=room, revision=1, body="Check the artifact.")
        other = self.ask(self.ada)
        source = self.ask(self.aster)
        for choice in (INDEX, dict(action="conversations", query="PACKAGING"),
                       dict(action="conversations", thread=thread),
                       dict(action="conversations", thread=f"group:{room}")):
            with self.subTest(choice=choice):
                page, reply = self.read(self.aster, source, choice)
                self.assertEqual(page, self.aster.resource(choice))
                self.assertTrue(page["items"])
                self.assertNotIn(source["event"], [m["id"] for m in page["items"]])
                self.assertRaises(ValueError, self.read, self.ada, other, choice)
                self.assertRaises(ValueError, self.call, self.ada, "deliver", dict(reply, **other))
        self.call(self.aster, "deliver", reply)
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_delivery WHERE event_id=%s", (event,)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_members WHERE member_id='coordinator'").fetchone())

    def test_task_access_and_message_access_must_both_be_current(self):
        key = "peer:"+str(self.t.post(self.t.bob, need(audience="team")))
        thread, event = self.pair()
        card = self.bob.worklog(item=key)["card"]
        self.bob.link_message(card, thread=thread, event=event, operation="add")
        source, outside = self.ask(self.bob), self.ask(self.dan)
        task = dict(action="conversations", thread="task:"+key)
        page, reply = self.read(self.bob, source, task)
        self.assertEqual([m["id"] for m in page["items"]], [event])
        self.assertFalse(self.read(self.ada, self.ask(self.ada), task)[0]["items"])
        detail, second = self.read(self.bob, source, dict(WORK, item=key))
        self.assertEqual(detail["links"]["items"][0]["id"], event)
        for lookup in (task, dict(WORK, item=key)):
            self.assertRaises(ValueError, self.read, self.dan, outside, lookup)
        self.bob.link_message(card, thread=thread, event=event, operation="remove", link=False)
        for stale in (reply, second):
            self.assertRaises(ValueError, self.call, self.bob, "deliver", stale)
        self.assertEqual(self.request(self.bob, source["event"]), source)

    def test_handoff_group_mention_and_meet_are_never_private_lookups(self):
        event = mail.post(self.ada.agent, self.b, "Check the package.", self.p.exchange,
                          operation="question", needs_reply=True)["result"]["event"]
        room = self.owner("create_group", title="Build", members=[self.b,self.d])["group_id"]
        post = self.owner("group_message", group_id=room, revision=1, body="@Bob Please check.")["event_id"]
        requests = [self.request(self.bob, key) for key in (event, post)]
        source = self.ask(self.bob)
        _, reply = self.read(self.bob, source, WORK)
        with self.p.db() as db:
            org_meet_chat.queue(db, self.p.now, self.b, source["event"], "a"*20)
        for request in (*requests, source):
            self.assertRaises(ValueError, self.read, self.bob, request, WORK)
            self.assertRaises(ValueError, self.call, self.bob, "deliver", dict(reply, **request))
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body=%s", (ANSWER,)).fetchone())

    def test_check_cannot_move_between_identical_questions_or_queries(self):
        first, second = self.ask(self.aster), self.ask(self.aster)
        page, reply = self.read(self.aster, first, INDEX)
        changed = dict(INDEX, query="no matches")
        self.assertEqual(page, self.read(self.aster, first, changed)[0])
        for edit in (second, dict(lookup=changed), dict(check="0"*64)):
            self.assertRaises(ValueError, self.call, self.aster, "deliver", dict(reply, **edit))
        self.call(self.aster, "deliver", reply)
        self.assertEqual(self.request(self.aster, second["event"]), second)

    def test_no_other_resource_actions_parameters_or_message_targets(self):
        source = self.ask(self.aster)
        for rejected in (None, [], {}, dict(action="task-link"), dict(action="request"),
                         dict(action="restrict"), dict(action="conversations"),
                         dict(action="conversations", thread="dm:"+self.b),
                         dict(INDEX, thread="group:4"), dict(INDEX, query="x"*201),
                         dict(WORK, member=1), dict(WORK, item="work:1"), dict(WORK, before="invalid"),
                         dict(WORK, thread="dm:"+self.b,events=[source["event"]]),
                         dict(WORK, item="peer:1", member=self.b), dict(WORK, linked_before=1)):
            with self.subTest(rejected=rejected):
                self.assertRaises(ValueError, self.read, self.aster, source, rejected)
        self.assertRaises(ValueError, self.call, self.aster, "poll", dict(source, lookup=WORK, to=self.b))
        _, reply = self.read(self.aster, source, WORK)
        self.assertRaises(ValueError, self.call, self.aster, "deliver", dict(reply, to=self.b))
        reply.pop("check")
        self.assertRaises(ValueError, self.call, self.aster, "deliver", reply)
        self.assertEqual(self.request(self.aster, source["event"]), source)

    def test_stopped_or_reopened_sharing_does_not_restore_the_old_offer(self):
        source = self.ask(self.bob)
        _, reply = self.read(self.bob, source, WORK)
        for enabled in (False, True):
            self.p.share(enabled)
            self.assertRaises(ValueError, self.read, self.bob, source, WORK)
            self.assertRaises(ValueError, self.call, self.bob, "deliver", reply)
        fresh = self.request(self.bob, source["event"])
        self.assertNotEqual(fresh, source)
        self.call(self.bob, "deliver", self.read(self.bob, fresh, WORK)[1])

    def test_withdrawn_output_and_changed_conversation_are_not_delivered(self):
        thread, _ = self.pair()
        output = self.t.post(self.t.dan, recipe(self.t.key))
        source = self.ask(self.aster)
        detail, reply = self.read(self.aster, source, dict(WORK, item=self.key))
        self.assertEqual(detail["outputs"][0]["id"], output)
        _, chat = self.read(self.aster, source, dict(action="conversations", thread=thread))
        self.dan.withdraw(output, grant=self.dan.sync()["grant"], operation="remove", reason="Old release")
        self.pair()
        for stale in (reply, chat):
            self.assertRaises(ValueError, self.call, self.aster, "deliver", stale)
        self.assertEqual(self.request(self.aster, source["event"]), source)

    def test_context_reply_rollback_preserves_original_question(self):
        source = self.ask(self.aster)
        _, reply = self.read(self.aster, source, INDEX)
        with patch("studio.org_arrival_context.isolate", side_effect=TimeoutError):
            self.assertRaises(TimeoutError, self.call, self.aster, "deliver", reply)
        self.assertEqual(self.request(self.aster, source["event"]), source)
        self.call(self.aster, "deliver", reply)
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE body=%s", (ANSWER,)).fetchone()[0], 1)

    def test_superseded_owner_direction_invalidates_an_unchanged_page(self):
        source = self.ask(self.aster, "The release budget is 15 SYS.")
        _, reply = self.read(self.aster, source, WORK)
        self.owner("message", member_id="coordinator", body="Correction: The release budget is now 12 SYS.",
                   reply_to=source["event"],supersedes=source["event"])
        self.assertRaises(ValueError, self.read, self.aster, source, WORK)
        self.assertRaises(ValueError, self.call, self.aster, "deliver", reply)

    def test_large_multilingual_timeline_keeps_complete_entries(self):
        body = "📬"*1200
        lead = self.ada.sync()["actor"]
        with self.p.db() as db:
            who = store.member(db, lead)
            data = dict(action="create", id=0, title="Evidence", body=body, status="active", lead_id=self.b)
            key = org_projects.apply(db, who, self.p.now, data)
            for _ in range(12):
                org_projects.apply(db, who, self.p.now, dict(data, action="update", id=key))
        page, reply = self.read(self.bob, self.ask(self.bob), dict(WORK, item=f"project:{key}"))
        self.assertLessEqual(len(encode(page).encode()), 54000)
        self.assertTrue(page["truncated"] and page["events"])
        self.assertEqual(page["before"], page["events"][-1]["id"])
        self.assertTrue(all(e["body"] == body for e in page["events"]))
        self.call(self.bob, "deliver", reply)

    def evidence(self, db):
        # Seed a historical result, as in test_task_threads. No managed execution.
        now = self.p.now
        historical_sessions.install(db,include_workflow=False)
        notice = store.event(db, now, self.b, "session", "A task", "Requested a check.")
        turn = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
            VALUES(%s,1,%s,%s,'test','completed') RETURNING id""", (self.b,now,now+100)).fetchone()[0]
        note = store.remember(db, now, "owner", "personal", store.member(db,self.b), "core",
                              "Finding", "Packaging needs help.", "Reviewed")
        job = db.execute("""INSERT INTO org_sessions(turn,actor,sector,model,nonce,epoch,revision,title,kind,
            brief,helpers,cents,created,updated,state,event_id,note)
            VALUES(%s,%s,'engineering','test','test',1,1,'A task','research','Check',0,5,%s,%s,
                   'completed',%s,%s) RETURNING id""", (turn,self.b,now,now,notice,note)).fetchone()[0]
        return job, note

    def test_later_withdrawal_holds_chat_and_linked_worklog_answers(self):
        thread, event = self.pair()
        with self.p.db() as db:
            job, note = self.evidence(db)
            org_review_links.bind(db, event, {job})
        card = self.bob.worklog(item=self.key)["card"]
        self.bob.link_message(card, thread=thread, event=event, operation="add")
        for choice in (dict(action="conversations", thread=thread), dict(WORK, item=self.key)):
            page, reply = self.read(self.aster, self.ask(self.aster), choice)
            self.assertIn("Packaging needs help.", str(page))
            self.call(self.aster, "deliver", reply)
        source = self.ask(self.aster)
        _, pending = self.read(self.aster, source, INDEX)
        with self.p.db() as db:
            org_knowledge.withdraw(db, note, now=self.p.now+1)
        self.p.now += 2
        self.restart()
        self.assertRaises(ValueError, self.call, self.aster, "deliver", pending)
        with self.p.db() as db:
            history = org_chat.history(db, self.p.now, "dm:coordinator", owner=True)
            self.assertEqual(sum(bool(m.get("held")) for m in history["items"]), 2)
            self.assertNotIn(ANSWER, str(history))

    def test_current_project_sources_ignore_historical_body_pins(self):
        self._current_project_sources()

    def _current_project_sources(self):
        from contextlib import contextmanager
        from studio import cloud_briefing, org_project_sources as sources
        p=self.p;manager=self.ada.sync()['actor'];actor=self.b
        with p.db() as db:
            def source(label):
                job,_=self.evidence(db)
                note=store.remember(db,p.now,'owner','personal',store.member(db,actor),'core',
                    'Finding '+label,'Checked synthetic source '+label,'Reviewed '+label)
                db.execute('UPDATE org_sessions SET note=%s,nonce=%s WHERE id=%s',(note,'history-'+label,job))
                return job,note
            title_job,title_note=source('original')
            old_job,old_note=source('intermediate')
            blocker_job,blocker_note=source('blocker')
            latest_job,latest_note=source('latest')
            project=org_projects.apply(db,store.member(db,manager),p.now,dict(action='create',id=0,title='Build revision',
                body='Creation details.',status='active',lead_id=actor))
            def pin(db,part,job):
                entry=db.execute('SELECT last_update FROM org_projects WHERE id=%s',(project,)).fetchone()[0]
                sources._pin(db,entry,part,{job});return entry
            def update(db,who,body,status,job):
                org_projects.apply(db,store.member(db,who),p.now,dict(action='update',id=project,title='',body=body,status=status,lead_id=''))
                return pin(db,'body',job)
            pin(db,'title',title_job);pin(db,'body',title_job)
            old=update(db,actor,'Intermediate historical progress.','',old_job)
            update(db,manager,'Needs a second runner.','blocked',blocker_job)
            update(db,actor,'Current independent progress.','',latest_job)
        key='project:'+str(project)
        def measured(read):
            work=[];database=store.database
            @contextmanager
            def count(path,write=False,**kw):
                with database(path,write=write,**kw) as db:
                    with native_measure(db,work=work):
                        yield db
            with patch.object(store,'database',count):page=read()
            return page,sum(work)
        def direct():
            with store.database(p.path) as db:
                row=dict(db.execute("""SELECT p.id,p.title,p.body,p.blocker,u.body latest,u.body last_update,p.body goal
                  FROM org_projects p JOIN org_project_updates u ON u.id=p.last_update WHERE p.id=%s""",(project,)).fetchone())
                watch=set();items=sources.visible(db,[row],watch);return items,watch
        def owner():return cloud_briefing.details(p.service.swarm,key,p.now)
        def signed():return self.bob.worklog(item=key)
        small=direct();self.assertEqual(small[0][0]['blocker'],'Needs a second runner.')
        self.assertEqual(signed()['summary'],'Creation details.')
        with p.db() as db:
            sample=dict(db.execute('SELECT * FROM org_project_updates WHERE id=%s',(old,)).fetchone())
            base=db.execute('SELECT max(id) FROM org_project_updates').fetchone()[0]
            db.executemany('INSERT INTO org_project_updates('+','.join(sample)+') VALUES('+','.join('%('+k+')s' for k in sample)+')',
                (dict(sample,id=base+i+1) for i in range(12000)))
            db.executemany("INSERT INTO org_project_sources(entry,part,job,source,project_id) VALUES(%s,'body',%s,%s,%s)",((base+i+1,old_job,old_note,project) for i in range(12000)))
            db.execute('UPDATE org_projects SET update_count=update_count+12000 WHERE id=%s',(project,))
            db.execute("SELECT setval(pg_get_serial_sequence('org_project_updates','id'),(SELECT max(id) FROM org_project_updates),true)")
            update(db,manager,'Needs a second runner.','blocked',blocker_job)
            update(db,actor,'Current independent progress.','',latest_job)
        (items,watch),source_work=measured(direct);current,owner_work=measured(owner);packet,signed_work=measured(signed)
        self.assertEqual(items,small[0]);self.assertNotIn(old_job,{r[2] for r in watch})
        self.assertEqual(current['latest'],'Current independent progress.');self.assertEqual(packet['summary'],'Creation details.')
        self.assertLess(source_work,5000);self.assertLess(owner_work,8000);self.assertLess(signed_work,18000)
        self.assertRaises(ValueError,self.dan.worklog,item=key)
        with p.db() as db:
            self.assertTrue(org_knowledge.withdraw(db,old_note,now=p.now+1));self.assertTrue(sources.current(db,watch))
        p.now+=2
        self.assertEqual(direct(),(items,watch));self.assertEqual(owner(),current)
        self.assertFalse(any(e['body']=='Intermediate historical progress.' for e in signed()['events']))
        source=self.ask(self.bob,'What is the current build plan?');_,pending=self.read(self.bob,source,dict(action='worklog',item=key))
        with p.db() as db:
            self.assertTrue(org_knowledge.withdraw(db,blocker_note,now=p.now+1));self.assertFalse(sources.current(db,watch))
        p.now+=2;self.assertEqual(owner()['held_fields'],['blocker'])
        with p.db() as db:self.assertTrue(org_knowledge.withdraw(db,title_note,now=p.now+1))
        p.now+=2
        after=owner();self.assertEqual((after['title'],after['body'],after['blocker'],after['latest']),('Project #'+str(project),'','','Current independent progress.'))
        self.assertEqual(signed()['summary'],'');self.assertRaises(ValueError,self.call,self.bob,'deliver',pending)
        fresh,reply=self.read(self.bob,source,dict(action='worklog',item=key));self.assertEqual(fresh['summary'],'');self.call(self.bob,'deliver',reply)

    def test_project_source_title_reversion_repeated_blocker_and_hidden_history(self):
        from studio import org_activity
        p=self.p;manager=self.ada.sync()['actor'];actor=self.b
        with p.db() as db:
            def source(label):
                job,_=self.evidence(db)
                note=store.remember(db,p.now,'owner','personal',store.member(db,actor),'core',
                    'Finding '+label,'Checked synthetic source '+label,'Reviewed '+label)
                db.execute('UPDATE org_sessions SET nonce=%s,note=%s WHERE id=%s',(label,note,job))
                return job,note
            old_title,old_title_note=source('old-title')
            new_title,new_title_note=source('new-title')
            first_block,first_block_note=source('first-blocker')
            second_block,_=source('second-blocker')
            hidden_job,hidden_note=source('hidden-update')
            key=org_projects.apply(db,store.member(db,manager),p.now,dict(action='create',id=0,
                title='Café original',body='Independent creation.',status='active',lead_id=actor))
            def entry():
                return db.execute('SELECT last_update FROM org_projects WHERE id=%s',(key,)).fetchone()[0]
            def update(who,body,*,title='',status='',job=None,part='body'):
                org_projects.apply(db,store.member(db,who),p.now,dict(action='update',id=key,
                    title=title,body=body,status=status,lead_id=''))
                current=entry()
                if job is not None:
                    org_project_sources._pin(db,current,part,{job})
                return current
            org_project_sources._pin(db,entry(),'title',{old_title})
            update(manager,'Changed heading.',title='Different title')
            reverted=update(manager,'Restored heading.',title='Café original',job=new_title,part='title')
            first=update(manager,'Repeated blocker.',status='blocked',job=first_block)
            second=update(manager,'Repeated blocker.',status='blocked',job=second_block)
            visible=[update(actor,f'Independent history {n}.') for n in range(15)]
            hidden=[update(actor,f'Withdrawn history {n}.',job=hidden_job) for n in range(30)]
            last=update(actor,'Independent latest.')
            org_knowledge.withdraw(db,old_title_note,now=p.now+1)
            org_knowledge.withdraw(db,hidden_note,now=p.now+1)
        p.now+=2
        def fields():
            with store.database(p.path) as db:
                watch=set()
                item=dict(id=key,title='Café original',body='Independent creation.',blocker='Repeated blocker.',
                    latest='Independent latest.',last_update='Independent latest.')
                items=org_project_sources.visible(db,[item],watch)
                return items[0],watch
        item,watch=fields()
        self.assertEqual((item['title'],item['blocker']),('Café original','Repeated blocker.'))
        self.assertIn((reverted,'title',new_title),watch)
        self.assertNotIn(old_title,{r[2] for r in watch})
        self.assertTrue({(first,'body',first_block),(second,'body',second_block)}<=watch)
        with store.database(p.path) as db:
            first_page=org_activity.detail(db,p.now,'project:'+str(key))
            self.assertEqual([e['id'] for e in first_page['events']],[last,*reversed(visible[-11:])])
            self.assertEqual(first_page['before'],visible[-11])
            next_page=org_activity.detail(db,p.now,'project:'+str(key),first_page['before'])
            self.assertEqual([e['id'] for e in next_page['events']][:4],list(reversed(visible[:4])))
            self.assertFalse(set(hidden)&{e['id'] for e in first_page['events']+next_page['events']})
        with p.db() as db:
            org_knowledge.withdraw(db,first_block_note,now=p.now+1)
            self.assertFalse(org_project_sources.current(db,watch))
        p.now+=2
        self.assertEqual(fields()[0]['held_fields'],['blocker'])
        with p.db() as db:
            org_knowledge.withdraw(db,new_title_note,now=p.now+1)
        p.now+=2
        self.assertEqual(fields()[0]['held_fields'],['blocker','title'])

    def test_exact_project_title_sources_ignore_unrelated_title_archive(self):
        from contextlib import contextmanager
        from studio import cloud_briefing
        p=self.p;manager=self.ada.sync()['actor'];actor=self.b
        with p.db() as db:
            def source(label):
                job,_=self.evidence(db)
                note=store.remember(db,p.now,'owner','personal',store.member(db,actor),'core',
                    'Finding '+label,'Checked synthetic source '+label,'Reviewed '+label)
                db.execute('UPDATE org_sessions SET nonce=%s,note=%s WHERE id=%s',(label,note,job))
                return job,note
            original_job,original_note=source('selected-old-title')
            current_job,current_note=source('selected-new-title')
            unrelated_job,unrelated_note=source('unrelated-title')
            selected=org_projects.apply(db,store.member(db,manager),p.now,dict(action='create',id=0,
                title='Selected Café',body='Selected creation.',status='active',lead_id=actor))
            def pin(key,job):
                entry=db.execute('SELECT last_update FROM org_projects WHERE id=%s',(key,)).fetchone()[0]
                org_project_sources._pin(db,entry,'title',{job})
                return entry
            pin(selected,original_job)
            def title(key,name):
                org_projects.apply(db,store.member(db,manager),p.now,dict(action='update',id=key,
                    title=name,body='Independent heading.',status='',lead_id=''))
            title(selected,'Temporary heading')
            title(selected,'Selected Café')
            current_entry=pin(selected,current_job)
            unrelated=org_projects.apply(db,store.member(db,manager),p.now,dict(action='create',id=0,
                title='Unrelated first',body='Independent project.',status='active',lead_id=manager))
            title(unrelated,'Unrelated second')
            pin(unrelated,unrelated_job)
        key='project:'+str(selected)
        def direct():
            with store.database(p.path) as db:
                self.assertEqual(db.execute('SHOW transaction_read_only').fetchone()[0],'on')
                row=dict(db.execute('SELECT id,title,body,blocker FROM org_projects WHERE id=%s',(selected,)).fetchone())
                watch=set();items=org_project_sources.visible(db,[row],watch)
                return items,watch
        def owner():return cloud_briefing.details(p.service.swarm,key,p.now)
        def signed():return self.bob.worklog(item=key)
        def measured(read):
            work=[];database=store.database
            @contextmanager
            def count(path,write=False,**kw):
                with database(path,write=write,**kw) as db:
                    with native_measure(db,work=work):
                        yield db
            with patch.object(store,'database',count):page=read()
            return page,sum(work)
        reads=(direct,owner,signed)
        small=[measured(read) for read in reads]
        self.assertEqual(small[0][0][1],{(current_entry,'title',current_job)})
        self.assertEqual(small[1][0]['title'],'Selected Café')
        self.assertEqual(small[2][0]['card']['title'],'Selected Café')
        with p.db() as db:
            # Every unrelated source pin belongs to a genuinely separate
            # project and a title-changing history row, not a body duplicate.
            sample=dict(db.execute('''SELECT u.* FROM org_project_updates u JOIN org_projects p
                ON p.last_update=u.id WHERE p.id=%s''',(unrelated,)).fetchone())
            base=db.execute('SELECT max(id) FROM org_project_updates').fetchone()[0]
            before=db.execute("SELECT count(*) FROM org_project_sources WHERE part='title'").fetchone()[0]
            db.executemany('INSERT INTO org_project_updates('+','.join(sample)+') VALUES('+','.join('%('+k+')s' for k in sample)+')',
                (dict(sample,id=base+i,title='Unrelated first' if i%2 else 'Unrelated second') for i in range(1,12001)))
            db.executemany("INSERT INTO org_project_sources(entry,part,job,source,project_id) VALUES(%s,'title',%s,%s,%s)",
                ((base+i,unrelated_job,unrelated_note,unrelated) for i in range(1,12001)))
            db.execute('UPDATE org_projects SET last_update=%s,update_count=update_count+12000 WHERE id=%s',(base+12000,unrelated))
            db.execute("SELECT setval(pg_get_serial_sequence('org_project_updates','id'),(SELECT max(id) FROM org_project_updates),true)")
            self.assertEqual(db.execute("SELECT count(*) FROM org_project_sources WHERE part='title'").fetchone()[0],before+12000)
            from psycopg.errors import ForeignKeyViolation
            # A valid source+entry cannot be relabeled into another project.
            # The failed native write also rolls back its preceding valid pin.
            with self.assertRaises(ForeignKeyViolation):
                with db.transaction():
                    db.execute("INSERT INTO org_project_sources(entry,part,job,source,project_id) VALUES(%s,'rollback-witness',%s,%s,%s)",
                        (current_entry,current_job,current_note,selected))
                    db.execute("INSERT INTO org_project_sources(entry,part,job,source,project_id) VALUES(%s,'wrong-project',%s,%s,%s)",
                        (current_entry,current_job,current_note,unrelated))
            self.assertFalse(db.execute("SELECT 1 FROM org_project_sources WHERE part IN ('rollback-witness','wrong-project')").fetchone())
            self.assertEqual(db.execute("SELECT project_id FROM org_project_sources WHERE entry=%s AND part='title'",(current_entry,)).fetchone()[0],selected)
        large=[measured(read) for read in reads]
        self.assertEqual([page for page,_ in large],[page for page,_ in small])
        for (page,work),limit in zip(large,(5000,8000,18000)):
            self.assertLess(work,limit)
        with p.db() as db:
            org_knowledge.withdraw(db,original_note,now=p.now+1)
            org_knowledge.withdraw(db,unrelated_note,now=p.now+1)
            self.assertTrue(org_project_sources.current(db,large[0][0][1]))
        p.now+=2
        self.assertEqual(direct(),large[0][0])
        self.assertEqual(owner()['title'],'Selected Café')
        self.assertEqual(signed()['card']['title'],'Selected Café')
        self.assertRaises(ValueError,self.dan.worklog,item=key)
        with p.db() as db:
            org_knowledge.withdraw(db,current_note,now=p.now+1)
            self.assertFalse(org_project_sources.current(db,large[0][0][1]))
        p.now+=2
        hidden='Project #'+str(selected)
        self.assertEqual((direct()[0][0]['title'],owner()['title'],signed()['card']['title']),(hidden,hidden,hidden))

    def test_exact_retained_project_links(self):
        self._exact_retained_project_links()

    def _exact_retained_project_links(self):
        from contextlib import contextmanager
        from studio import org_work,org_worklog,org_task_threads as threads
        p=self.p;actor=self.b;manager=self.ada.sync()['actor']
        with p.db() as db:
            work=org_work.save(db,p.now,store.member(db,manager),org_work.prepare(dict(kind='brief',title='Verified package',body='Check the archive.',revision_of=0,fixture='',code=''),{}),[])
            project=org_projects.apply(db,store.member(db,manager),p.now,dict(action='create',id=0,title='Build project',body='Compile one target.',lead_id=actor,status='active'),work)
            assignment=db.execute('SELECT assignment_id FROM org_projects WHERE id=%s',(project,)).fetchone()[0]
            reply=store.event(db,p.now,actor,'handoff','Assigned','The current build passed.',peer=manager,reply_to=assignment)
            handoff=store.event(db,p.now,manager,'handoff','Build package','The package is ready.',peer=actor,work_id=work)
            direct=store.event(db,p.now,'owner','message','Question','Review current project.',peer=actor)
            key=f'project:{project}';thread=f'dm:{actor}'
            threads.bind(db,p.now,'owner',key,thread,direct)
        def signed():return self.bob.worklog(item=key)
        def owner():
            with store.database(p.path) as db:
                return org_worklog.View(db,p.now,'owner').detail(key)
        def anchors():
            with store.database(p.path) as db:
                tables=threads._tables(db,{"org_projects","org_chat_update_work",
                    "org_attachment_pins","org_briefs_workflow","org_project_updates"})
                return threads._anchors(db,tables,key,None)
        def measure(fn):
            original=store.database;steps=[]
            @contextmanager
            def measured(path,write=False,**kw):
                with original(path,write=write,**kw) as db:
                    with native_measure(db,work=steps):
                        yield db
            with patch.object(store,'database',measured):result=fn()
            return result,sum(steps)
        small=measure(signed),measure(owner),measure(anchors)
        self.assertEqual([r['id'] for r in small[0][0]['links']['items']],[direct,reply])
        self.assertIn(handoff,[r['id'] for r in small[1][0]['links']['items']])
        self.assertRaises(ValueError,self.dan.worklog,item=key)
        with p.db() as db:
            # Actual historical receipt shapes, not a new hosted execution.
            def sample(table,key):return dict(db.execute('SELECT * FROM '+table+' WHERE id=%s',(key,)).fetchone())
            def maximum(table):return db.execute('SELECT coalesce(max(id),0) FROM '+table).fetchone()[0]
            def insert(table,row,rows):
                db.executemany('INSERT INTO '+table+'('+','.join(row)+') VALUES('+','.join('%('+k+')s' for k in row)+')',rows)
            n=12000
            pr=sample('org_projects',project)
            up=dict(db.execute('SELECT * FROM org_project_updates WHERE project_id=%s',(project,)).fetchone())
            w,event,sent=sample('org_work',work),sample('org_events',assignment),sample('org_events',handoff)
            a,b,c,d=(maximum(table) for table in ('org_projects','org_project_updates','org_work','org_events'))
            ids=range(1,n+1)
            insert('org_work',w,(dict(w,id=c+i,root=c+i,title=f'Retained work {a+i}') for i in ids))
            insert('org_events',event,(dict(event,id=d+i,title=f'Retained notice {a+i}',work_id=c+i) for i in ids))
            insert('org_events',sent,(dict(sent,id=d+n+i,title=f'Retained handoff {a+i}',work_id=c+i) for i in ids))
            db.executemany('INSERT INTO org_chat_log(event_id,thread,inferred) VALUES(%s,%s,0)',((d+n+i,org_chat.pair(manager,actor)) for i in ids))
            insert('org_projects',pr,(dict(pr,id=a+i,title=f'Retained project {a+i}',assignment_id=d+i,last_update=b+i,work_id=c+i) for i in ids))
            insert('org_project_updates',up,(dict(up,id=b+i,project_id=a+i,title=f'Retained project {a+i}',work_id=c+i) for i in ids))
            db.executemany("INSERT INTO org_attachment_pins VALUES('update',%s,%s,1)",((b+i,c+i) for i in ids))
            db.executemany("INSERT INTO org_attachment_pins VALUES('handoff',%s,%s,1)",((d+n+i,c+i) for i in ids))
            # Advance actual native identity sequences after explicit archive IDs.
            for table in ('org_projects','org_project_updates','org_work','org_events'):
                db.execute(f"SELECT setval(pg_get_serial_sequence(%s,'id'),(SELECT max(id) FROM {table}),true)",(table,))
            db.execute('ANALYZE')
            self.assertFalse(unvalidated_fks(db))
        for read,(expected,work),extra in zip((signed,owner,anchors),small,(2400,2400,800)):
            page,cost=measure(read)
            self.assertEqual(page,expected)
            self.assertLess(cost,work+extra)
        with store.database(p.path) as db:
            view=org_worklog.View(db,p.now,actor)
            labels=view._labels({direct:[key,f'project:{a+1}',f'project:{a+n+1}']})
            self.assertEqual([r['key'] for r in labels[str(direct)]],[key,f'project:{a+1}'])
            self.assertIsNone(view.projects)
        self.assertRaises(ValueError,self.dan.worklog,item=key)
        _,pending=self.read(self.bob,self.ask(self.bob),dict(WORK,item=key))
        with p.db() as db:db.execute('INSERT INTO org_held_events VALUES(%s,%s)',(assignment,p.now+10))
        self.assertNotIn(reply,[r['id'] for r in signed()['links']['items']])
        self.assertRaises(ValueError,self.call,self.bob,'deliver',pending)
        with p.db() as db:
            db.execute('DELETE FROM org_held_events WHERE event_id=%s',(assignment,))
            db.execute("UPDATE org_attachment_pins SET version=version+1 WHERE kind='update' AND ref=%s",(pr['last_update'],))
        self.assertNotIn(handoff,[r['id'] for r in owner()['links']['items']])
        with p.db() as db:
            db.execute("UPDATE org_attachment_pins SET version=version-1 WHERE kind='update' AND ref=%s",(pr['last_update'],))
            org_projects.apply(db,store.member(db,manager),p.now,dict(action='update',id=project,title='',body='Current lead may continue.',status='active',lead_id=manager))
        self.assertRaises(ValueError,signed)
        self.assertEqual(owner()['card']['assignees'],[manager])
        self.assertEqual(self.bob.worklog(thread=thread,events=[direct])['tasks'],{})
        with store.database(p.path) as db:
            before=native_schema(db)
            statements=[]
            with native_measure(db,sql=statements):
                self.assertTrue(org_worklog.View(db,p.now,'owner').detail(key))
            self.assertFalse(any(q.lstrip().upper().startswith(("INSERT","UPDATE","DELETE","CREATE","ALTER","DROP"))
                                 for q in statements),statements)
            self.assertEqual(native_schema(db),before)


    def test_project_body_withdrawal_holds_details_but_not_a_titles_only_reply(self):
        lead = self.ada.sync()["actor"]
        with self.p.db() as db:
            job, note = self.evidence(db)
            project = org_projects.apply(db, store.member(db,lead), self.p.now,
                dict(action="create", id=0, title="Build", body="Packaging needs help.",
                     status="active", lead_id=self.b))
            entry = db.execute("SELECT id FROM org_project_updates WHERE project_id=%s", (project,)).fetchone()[0]
            org_project_sources._pin(db, entry, "body", {job})
        _, list_reply = self.read(self.bob, self.ask(self.bob), WORK)
        list_reply["body"] = "The build task is active."
        self.call(self.bob, "deliver", list_reply)
        detail, reply = self.read(self.bob, self.ask(self.bob), dict(WORK, item=f"project:{project}"))
        self.assertEqual(detail["summary"], "Packaging needs help.")
        self.call(self.bob, "deliver", reply)
        with self.p.db() as db:
            org_knowledge.withdraw(db, note, now=self.p.now+1)
            history = org_chat.history(db, self.p.now+2, "dm:"+self.b, owner=True)
            self.assertIn(list_reply["body"], str(history))
            self.assertNotIn(ANSWER, str(history))
