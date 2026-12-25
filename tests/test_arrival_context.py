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
from tests import seeded_roster


WORK = dict(action="worklog")
INDEX = dict(action="conversations", query="")
ANSWER = "The build needs another check."


class Context(TestCase):
    def setUp(self):
        self.t = tasks.Tasks()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        self.p = self.t.p
        self.p.service.swarm.model_provider = "local"
        self.aster, self.ada, self.bob, self.dan = [
            Client(c.agent, self.p.exchange) for c in (self.t.aster, self.t.ada, self.t.bob, self.t.dan)]
        self.b, self.d = self.bob.sync()["actor"], self.dan.sync()["actor"]
        self.key = f"peer:{self.t.key}"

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
        self.p._large_chart_backend()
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
        seeded_roster.init(self.p.path, self.p.now)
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
            self.assertFalse(db.execute("SELECT 1 FROM org_events e WHERE e.id IN (?,?)"+org_chat.replay_filter(db),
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
            self.assertFalse(db.execute("SELECT 1 FROM org_delivery WHERE event_id=?", (event,)).fetchone())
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
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body=?", (ANSWER,)).fetchone())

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
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE body=?", (ANSWER,)).fetchone()[0], 1)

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
        historical_sessions.install(db)
        notice = store.event(db, now, self.b, "session", "A task", "Requested a check.")
        turn = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
            VALUES(?,1,?,?,'test','completed')""", (self.b,now,now+100)).lastrowid
        note = store.remember(db, now, "owner", "personal", store.member(db,self.b), "core",
                              "Finding", "Packaging needs help.", "Reviewed")
        job = db.execute("""INSERT INTO org_sessions(turn,actor,sector,model,nonce,epoch,revision,title,kind,
            brief,helpers,cents,created,updated,state,event_id,note)
            VALUES(?,?,'engineering','test','test',1,1,'A task','research','Check',0,5,?,?,
                   'completed',?,?)""", (turn,self.b,now,now,notice,note)).lastrowid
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
        seeded_roster.init(self.p.path, self.p.now)
        self.assertRaises(ValueError, self.call, self.aster, "deliver", pending)
        with self.p.db() as db:
            history = org_chat.history(db, self.p.now, "dm:coordinator", owner=True)
            self.assertEqual(sum(bool(m.get("held")) for m in history["items"]), 2)
            self.assertNotIn(ANSWER, str(history))

    def test_project_body_withdrawal_holds_details_but_not_a_titles_only_reply(self):
        lead = self.ada.sync()["actor"]
        with self.p.db() as db:
            job, note = self.evidence(db)
            project = org_projects.apply(db, store.member(db,lead), self.p.now,
                dict(action="create", id=0, title="Build", body="Packaging needs help.",
                     status="active", lead_id=self.b))
            entry = db.execute("SELECT id FROM org_project_updates WHERE project_id=?", (project,)).fetchone()[0]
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
