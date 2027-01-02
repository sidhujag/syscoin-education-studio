"""Verified people in a real signed independent group, with synthetic accounts and inference."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, agent_models, org_chat, org_groups, org_people
from studio import org_people_chat as chat, org_people_view, org_replies, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture
from tests import test_agent_worker_mail as worker
from tests.native_signed_checks import reopen, unvalidated_fks


class HumanChat(TestCase):
    def setUp(self, name="Leo Grey"):
        t = self.t = setup_fixture(self,worker.IndependentMail())
        t.place(name=name)
        self.p = t.p
        self.room = self.create("Release review")
        self.thread = f"group:{self.room}"
        self.actor = self.add(self.room, 1)

    def create(self, title):
        return self.t.owner("create_group", title=title,
                            members=["coordinator", self.t.member])["group_id"]

    def change(self, room, version, **fields):
        with self.p.db() as db:
            data = dict(group_id=room, revision=version, **fields)
            return org_people.change(db, self.p.now, data, owner="owner@example.org")["id"]

    def add(self, room, version, name="Sam Miller", email="sam@example.org"):
        return self.change(room, version, action="add", email=email, name=name)

    def post(self, body="Progress update", request="first", *, actor=None, **fields):
        data = dict(group_id=self.room, revision=2, request_id=request, body=body)
        with self.p.db() as db:
            return chat.post(db, self.p.now, actor or self.actor, {**data, **fields})

    def poll(self):
        return mail.poll(self.t.a, self.p.exchange)["result"]["messages"]

    def test_exact_room_projection_does_not_load_other_joined_rooms(self):
        foreign=self.create("Foreign room")
        with self.p.db() as db:
            db.execute("""WITH rooms AS (
                INSERT INTO org_chat_groups(title,creator,created_at)
                SELECT 'Unrelated room '||i,'owner',%s FROM generate_series(1,1000) i
                RETURNING id)
                INSERT INTO org_people_channels(group_id,person,joined_after)
                SELECT id,%s,0 FROM rooms""",(self.p.now,self.actor))
            all_rooms=org_people.channels(db,self.actor)
            self.assertEqual(len(all_rooms),1001)
            expected=next(r for r in all_rooms if r["id"]==self.room)
            fetched=[]
            execute=db.execute
            def measure(query,params=None):
                result=execute(query,params)
                if "FROM org_people_channels c JOIN org_chat_groups g" in query:
                    rows=result.fetchall()
                    fetched.append((params,len(rows)))
                    return rows
                return result
            with patch.object(db,"execute",side_effect=measure):
                self.assertEqual(org_people.channels(db,self.actor,room=self.room),[expected])
                self.assertEqual(org_people.channels(db,self.actor,room=foreign),[])
                self.assertEqual(org_people_view._channel(db,self.actor,self.room),expected)
                self.assertRaises(PermissionError,org_people_view._channel,db,self.actor,foreign)
                sent=chat.post(db,self.p.now,self.actor,dict(group_id=self.room,revision=2,
                    body="@Leo Grey Check the report?",request_id="scoped-room"))
                self.assertEqual(sent["responders"],[self.t.member])
                self.assertEqual(org_people_view.verify_reply(db,self.p.now,self.actor,self.room,
                    sent["event_id"]),sent["event_id"])
            self.assertEqual(fetched,[((self.actor,self.room),1),((self.actor,foreign),0),
                ((self.actor,self.room),1),((self.actor,foreign),0),
                ((self.actor,self.room),1),((self.actor,self.room),1)])
            self.assertEqual(org_people.channels(db,self.actor),all_rooms)
        self.assertEqual([m["id"] for m in self.poll()],[sent["event_id"]])

    def test_signed_answer_to_verified_person_in_thread(self):
        root = self.post("Build log")["event_id"]
        sent = self.post("@Leo Grey Did the release pass?", "check", reply_to=root)
        self.assertEqual(sent["responders"], [self.t.member])
        event = sent["event_id"]
        msg, = self.poll()
        self.assertEqual((msg["id"], msg["sender"], msg["kind"], msg["revision"]),
                         (event, self.actor, "group", 2))
        self.assertEqual(msg["subject"], "Human participant: Sam Miller")
        self.assertNotIn("example.org", str(msg))
        self.t.private_model()
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          return_value=("Release passed.", (7, 3))) as model:
            self.assertEqual(self.t.wake(mail_tools=True), "completed")
            self.assertEqual(self.t.cold_wake(), "idle")
            self.assertEqual(model.call_count, 1)
            prompt = model.call_args.args[1]
            self.assertIn("Human participant: Sam Miller", prompt)
            self.assertIn("Everyone in this group", prompt)
            self.assertIn("no owner authority", prompt)
            self.assertNotIn("example.org", prompt)
            self.assertNotIn("Build log", prompt)
        self.assertFalse(any("lookup" in request["data"] for request in self.p.sent))
        with self.p.db() as db:
            page = org_chat.history(db, self.p.now, self.thread, owner=True, root=root)
            self.assertEqual(page["root"]["member_id"], self.actor)
            question, answer = page["items"]
            self.assertEqual((question["member_id"], question["reply_to"]), (self.actor, root))
            self.assertEqual((answer["member_id"], answer["reply_to"], answer["answers"]),
                             (self.t.member, event, [event]))
            self.assertEqual(org_chat.inbox(db, self.p.now)["unread"], 0)
            self.assertFalse(db.execute("SELECT 1 FROM org_members WHERE id=%s", (self.actor,)).fetchone())
            self.assertFalse(db.table_exists("org_turns"))
            self.assertFalse(org_replies.pending(db, self.p.now))
            self.assertFalse(unvalidated_fks(db))

    def test_signed_group_keeps_the_audience_warning_on_an_owner_tag(self):
        self.t.private_model()
        self.t.owner("group_message", group_id=self.room, revision=2, body="@Leo Grey Who checked?")
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          return_value=("I checked.", (5, 3))) as model:
            self.assertEqual(self.t.wake(), "completed")
            prompt = model.call_args.args[1]
            self.assertIn("includes human participants", prompt)
            self.assertNotIn("Sam Miller", prompt)
            self.assertNotIn("example.org", prompt)
        with self.p.db() as db:
            alert, = org_chat.inbox(db, self.p.now)["latest"]
            self.assertEqual((alert["thread"], alert["sender"], alert["kind"], alert["count"]),
                             (self.thread, self.t.member, "reply", 1))
            org_chat.seen(db, dict(thread=self.thread, through=alert["id"]))
            self.assertEqual(org_chat.inbox(db, self.p.now)["unread"], 0)

    def test_human_request_needs_independent_workers_private_route(self):
        self.t.private_model(private=False)
        event = self.post("@Leo Grey Progress?")["event_id"]
        with patch.object(agent_models, "complete") as model:
            self.assertEqual(self.t.wake(), "held")
            model.assert_not_called()
        self.assertEqual([m["id"] for m in self.poll()], [event])
        self.assertEqual(len(self.t.history(self.thread)), 1)

    def test_passive_and_human_tags_never_assign_an_agent(self):
        self.t.private_model()
        bodies = ["Leo Grey did the review.", "Who checked?", "Leo Grey — no reply needed.",
                  "@Sam Miller Is it ready?", "@owner Seen?"]
        for index, body in enumerate(bodies):
            self.assertEqual(self.post(body, str(index))["responders"], [])
        self.t.owner("group_message", group_id=self.room, revision=2, body="@Sam Miller Are you there?")
        with patch.object(agent_models, "complete") as model:
            self.assertEqual(self.t.cold_wake(), "idle")
            model.assert_not_called()
        self.assertEqual(self.poll(), [])
        self.assertEqual(len(self.t.history(self.thread)), len(bodies)+1)

    def test_current_agent_tag_attention_does_not_depend_on_message_words_or_selection(self):
        bodies = (
            'The old email says “no reply needed”. Can you confirm the new date?',
            'No reply needed.',
            'No hace falta responder, según el correo. ¿Puedes comprobar la fecha?',
            'For reference only. Please check the cited document.',
            'Please confirm the new date.',
        )
        expected=[]
        for index, body in enumerate(bodies):
            for selected in (False, True):
                fields={"mentions": [self.t.member]} if selected else {}
                text="@Leo Grey "+body
                request=f"attention-{index}-{selected}"
                receipt=self.post(text, request, **fields)
                self.assertEqual(receipt["responders"], [self.t.member])
                self.assertEqual(self.post(text, request, **fields), receipt)
                expected.append(receipt["event_id"])
        self.assertEqual([m["id"] for m in self.poll()], expected)
        for msg in self.poll():
            self.assertTrue(msg["can_acknowledge"])
            mail.deliver(self.t.a,msg["id"],"",self.p.exchange,source=msg["source"])
        self.assertEqual(self.poll(), [])
        self.assertEqual(len(self.t.history(self.thread)), len(expected))
        self.assertEqual(self.post('No reply needed. Can anyone confirm?', 'no-tag')["responders"], [])
        self.assertEqual(self.poll(), [])

    def test_lost_receipt_after_join_and_actor_scoped_retry(self):
        first = self.post("@Leo Grey Please check.")
        self.p.path = self.p.service.swarm.db_path = reopen(self.p.path)
        other = self.add(self.room, 2, "Jo Lane", "jo@example.org")
        self.assertEqual(self.post("@Leo Grey Please check."), first)
        with self.assertRaises(store.Conflict):
            self.post("Changed", revision=3)
        with self.assertRaises(store.Conflict):
            self.post("Old audience", "another")
        self.post("Another person", actor=other, revision=3)
        self.assertEqual([row["member_id"] for row in self.t.history(self.thread)], [self.actor, other])

    def test_human_and_agent_sharing_a_first_name(self):
        person = self.add(self.room, 2, "Leo Stone", "leo@example.org")
        self.assertEqual(self.post("@Leo Stone Did it work?", revision=3)["responders"], [])
        with self.assertRaises(ValueError):
            self.post("@Leo What about you?", "ambiguous", revision=3)
        self.change(self.room, 3, action="remove", id=person)
        # A stale former human tag cannot turn into a new request to Leo Grey.
        with self.assertRaises(ValueError):
            self.post("@Leo Stone Did it work?", "stale", revision=4)
        self.assertEqual(self.poll(), [])
        sent = self.post("@Leo Grey Can you check?", "agent", revision=4)
        self.assertEqual(sent["responders"], [self.t.member])

    def test_hot_reply_cannot_target_a_wider_audience(self):
        self.t.private_model()
        event = self.post("@Leo Grey Can we publish?")["event_id"]
        before, = self.poll()

        def complete(*args, **kwargs):
            self.newcomer = self.add(self.room, 2, "Jo Lane", "jo@example.org")
            return "Old audience", (4, 3)

        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          side_effect=complete) as model:
            self.assertEqual(self.t.wake(), "held")
            self.assertEqual(self.t.cold_wake(), "held")
            self.assertEqual(model.call_count, 1)
        after, = self.poll()
        self.assertEqual((after["id"], after["revision"]), (event, 3))
        self.assertNotEqual(before["source"], after["source"])
        self.assertEqual(len(self.t.history(self.thread)), 1)
        with self.assertRaises(ValueError):
            mail.deliver(self.t.a, event, "Follow-up by hand", self.p.exchange)
        with self.assertRaises(ValueError):
            mail.deliver(self.t.a, event, "Follow-up by hand", self.p.exchange,
                         source=before["source"])
        self.assertEqual(len(self.t.history(self.thread)), 1)
        # Even a separately authorized reply to this old question stays
        # outside the new participant's view of the group and its threads.
        mail.deliver(self.t.a, event, "Follow-up by hand", self.p.exchange,
                     source=after["source"])
        with self.p.db() as db:
            page = org_people_view.conversation(db, self.p.now, self.newcomer, self.room)
            self.assertEqual(page["items"], [])
            visible = org_people_view.conversation(db, self.p.now, self.actor, self.room)
            self.assertEqual(visible["items"][-1]["body"], "Follow-up by hand")

    def test_only_current_room_messages_after_join_can_be_quoted(self):
        old = self.post()["event_id"]
        other = self.create("Status")
        self.add(other, 1)
        cross = self.post("Other room", "other", group_id=other)["event_id"]
        guest = self.add(self.room, 2, "Jo Lane", "jo@example.org")
        dm = self.t.owner(body="Private message")["event_id"]
        held = self.post("Update", "update", revision=3)["event_id"]
        with self.p.db() as db:
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(held,))
        for target in (old, cross, dm, held):
            with self.subTest(target=target), self.assertRaises(store.Conflict):
                self.post(actor=guest, revision=3, reply_to=target)
        with self.assertRaises(store.Conflict):
            self.post(actor=guest, group_id=other)
        self.assertEqual(len(self.t.history(self.thread)), 2)

    def test_removal_and_rejoin_do_not_restore_prior_requests(self):
        other = self.create("Another group")
        self.assertEqual(self.add(other, 1), self.actor)
        old = self.post("@Leo Grey Please check.")["event_id"]
        self.assertEqual(len(self.poll()), 1)
        self.change(self.room, 2, action="remove", id=self.actor)
        self.assertEqual(self.poll(), [])
        with self.assertRaises(store.Conflict):
            self.post(revision=3)
        self.assertEqual(self.add(self.room, 3), self.actor)
        with self.assertRaises(store.Conflict):
            self.post("@Leo Grey Please check.")
        with self.assertRaises(store.Conflict):
            self.post("Reply", "reply", revision=4, reply_to=old)
        self.assertEqual(self.poll(), [])
        fresh = self.post("@Leo Grey Please check.", "new", revision=4)
        self.assertEqual([row["id"] for row in self.poll()], [fresh["event_id"]])

    def test_pending_human_stays_use_one_exact_batch_across_current_rooms(self):
        from tests.native_signed_checks import measured
        other=self.create("Independent second stay")
        self.assertEqual(self.add(other,1),self.actor)
        first=[]; second=[]
        for i in range(16):
            first.append(self.post(f"@Leo Grey First room {i}?",f"first-{i}")["event_id"])
            second.append(self.post(f"@Leo Grey Other room {i}?",f"other-{i}",group_id=other)["event_id"])
        def pending(expected, candidates=None):
            with store.database(self.p.path) as db:
                sql=[]
                with measured(db,sql=sql):
                    rows=org_replies.pending(db,self.p.now,actor=self.t.member,
                                             incoming_groups=True,events=candidates,committed=True)
                self.assertEqual([r["event"] for r in rows],expected)
                stays=[q for q in sql if "JOIN org_people_channels c ON l.thread='group:'||c.group_id" in q]
                self.assertEqual(len(stays),1)
                self.assertIn("jsonb_to_recordset",stays[0])
                self.assertTrue(all(r["sender"]==self.actor for r in rows))
        requested=sorted(first+second)
        pending(requested,requested)
        pending(requested)
        self.change(self.room,2,action="remove",id=self.actor)
        pending(second,requested)
        self.assertEqual(self.add(self.room,3),self.actor)
        fresh=self.post("@Leo Grey New current stay?", "fresh-batch",revision=4)["event_id"]
        # The same person's other room is still available; the previous
        # stay never becomes current merely by rejoining this room.
        pending(second+[fresh],requested+[fresh])
        pending(second+[fresh])
        self.assertEqual([m["id"] for m in self.poll()],second[:12])

    def test_human_stay_batch_does_not_expand_to_unrelated_current_rooms(self):
        from tests.native_signed_checks import measured
        other=self.create("Second current stay")
        self.assertEqual(self.add(other,1),self.actor)
        for i in range(30):
            room=self.create(f"Other current stay {i}")
            self.assertEqual(self.add(room,1),self.actor)
        unrelated=self.create("Unrelated retained history")
        sample=self.post("Selected current history", "sample-current")["event_id"]
        archived=self.t.owner("group_message", group_id=unrelated, revision=1,
                              body="Unrelated retained history")["event_id"]
        # Extend the real current event/room shapes without thousands of
        # signed writes. The actor has 32 current stays, but only two contain
        # selected events and the large unrelated archive is never selected.
        with self.p.db() as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            def history(source,count):
                return [r[0] for r in db.execute("""INSERT INTO org_events(member_id,kind,title,body,created_at)
                    SELECT member_id,kind,title,body,created_at FROM org_events,generate_series(1,%s::integer)
                    WHERE id=%s RETURNING id""",(count,source))]
            chosen=history(sample,700)
            db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",
                           ((event,f"group:{self.room if i%2==0 else other}") for i,event in enumerate(chosen)))
            archive=history(archived,12000)
            db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",
                           ((event,f"group:{unrelated}") for event in archive))
            db.execute("ANALYZE org_chat_log,org_people_channels")
        pairs=[(event,self.actor) for event in chosen+archive[:16]]
        with store.database(self.p.path) as db:
            sql,work,relations=[],[],{}
            with measured(db,sql=sql,work=work,relation_work=relations):
                actual=chat.current_many(db,pairs+pairs[:16])
            self.assertEqual(actual,{(event,self.actor) for event in chosen})
            self.assertEqual(len([q for q in sql if "jsonb_to_recordset" in q]),3)
            # Native executor event visits cannot grow with all unrelated
            # stays, even when the planner estimates a small batch.
            self.assertLessEqual(relations["org_chat_log"],2*len(pairs),relations)

    def test_archive_stops_unanswered_human_requests(self):
        self.post("@Leo Grey Please check.")
        self.assertEqual(len(self.poll()), 1)
        with self.p.db() as db:
            status = org_groups.groups(db, self.p.now)[self.room]["status"]
        self.t.owner("archive_group", group_id=self.room, checkpoint=status["checkpoint"])
        with self.assertRaises(store.Conflict):
            self.post("Another post", "another", revision=3)
        self.assertEqual(self.poll(), [])

    def active_channel(self, room):
        with self.p.db() as db:
            status = org_groups.groups(db, self.p.now)[room]["status"]
            self.assertFalse(status["concluded"])
            self.assertFalse(status["archived"])
            context = dict(review_due=True)
            manager = store.member(db, "coordinator")
            org_groups.attach(db, self.p.now, manager, context)
            self.assertNotIn(room, [op["group_id"] for op in context.get("group_review", ())
                                    if op["action"] == "archive_group"])
            self.assertRaises(store.Conflict, org_groups.dispatch, db, self.p.now, manager,
                              dict(action="archive_group", group_id=room), context)
            return status

    def test_owner_can_create_before_first_invitation_but_needs_a_recipient_to_post(self):
        room = self.t.owner("create_group", title="New room", members=[], teams=[])["group_id"]
        status = self.active_channel(room)
        self.assertIn("Ready to invite", status["reason"])
        with self.assertRaises(store.Conflict):
            self.t.owner("group_message", group_id=room, revision=1, body="No recipients.")
        guest = self.add(room, 1)
        sent = self.t.owner("group_message", group_id=room, revision=2, body="Hello?")
        self.assertFalse(sent.get("responders"))
        response = self.post("Hi!", group_id=room, reply_to=sent["event_id"])
        self.assertEqual(response["responders"], [])
        self.assertEqual(self.poll(), [])
        self.change(room, 2, action="remove", id=guest)
        with self.assertRaises(store.Conflict):
            self.t.owner("group_message", group_id=room, revision=3, body="No recipients.")
        with self.assertRaises(store.Conflict):
            self.post("Gone.", "gone", group_id=room, revision=3)

    def test_one_agent_initial_audience_is_an_owner_choice(self):
        room = self.t.owner("create_group", title="One agent", members=[self.t.member])["group_id"]
        sent = self.t.owner("group_message", group_id=room, revision=1, body="@Leo Grey Is this ready?")
        self.assertEqual(sent["responders"], [self.t.member])
        with self.p.db() as db:
            self.assertRaises(ValueError, org_chat.change, db, self.p.now,
                              dict(action="create_group", title="No recipients", members=[]),
                              actor="coordinator")

    def test_only_the_owner_can_archive_a_room_with_a_live_invitation(self):
        with self.p.db() as db:
            room = org_chat.change(db, self.p.now, dict(action="create_group", title="News",
                                   members=[self.t.member]), actor="coordinator")["group_id"]
            org_chat.post(db, self.p.now, dict(group_id=room, revision=1, body="For reference only."),
                          actor="coordinator", opening=True, passive=True)
            self.p.now += org_groups.STALE_AFTER
            old, = org_groups.quiet(db, self.p.now)
        guest = self.add(room, 1)
        with self.p.db() as db:
            self.assertEqual(org_groups.quiet(db, self.p.now), [])
            self.assertRaises(store.Conflict, org_groups.owner, db, self.p.now,
                              dict(action="archive_quiet", selected=[old["key"]]))
            context = dict(group_chats=[dict(id=room, title="News", posts=[], earlier=[])])
            org_groups.attach(db, self.p.now, store.member(db, "coordinator"), context)
            self.assertTrue(context["group_chats"][0]["human_participants"])
        status = self.active_channel(room)
        self.assertFalse(status["can_agree"])
        self.t.owner("archive_group", group_id=room, checkpoint=status["checkpoint"])
        with self.p.db() as db:
            archived = org_groups.groups(db, self.p.now)[room]["status"]
            self.assertEqual(org_people.people(db, room), [])
        self.t.owner("restore_group", group_id=room, checkpoint=archived["checkpoint"])
        with self.assertRaises(store.Conflict):
            self.post(actor=guest, group_id=room, revision=3)

    def check_last_agent(self, departure):
        self.t.owner("remove_group", group_id=self.room, revision=2, members=["coordinator"])
        if departure == "remove":
            self.t.owner("remove_group", group_id=self.room, revision=3, members=[self.t.member])
        elif departure == "retire":
            with self.p.db() as db:
                store.retire(db, self.p.now, store.member(db, self.t.member), "New role.", False, owner=True)
        else:
            self.assertEqual(agent_arrival.call(self.t.a, "leave", {}, self.p.exchange)["state"], "left")
        self.p.path = self.p.service.swarm.db_path = reopen(self.p.path)
        self.active_channel(self.room)
        first = self.post("When do we start?", revision=4)["event_id"]
        with self.assertRaises(store.Conflict):
            self.t.owner("group_message", group_id=self.room, revision=3, body="Old audience.")
        sent = self.t.owner("group_message", group_id=self.room, revision=4,
                            body="Tomorrow.", reply_to=first)
        self.assertFalse(sent.get("responders"))
        self.active_channel(self.room)
        with self.p.db() as db:
            page = org_people_view.conversation(db, self.p.now, self.actor, self.room, root=first)
            self.assertEqual([r["id"] for r in page["items"]], [sent["event_id"]])
            self.assertFalse(org_replies.pending(db, self.p.now))
            self.assertFalse(db.table_exists("org_turns"))

    def test_human_channel_survives_last_agent_removal(self):
        self.check_last_agent("remove")

    def test_human_channel_survives_last_agent_retirement(self):
        self.check_last_agent("retire")

    def test_human_channel_survives_last_signed_agent_leaving(self):
        self.check_last_agent("leave")

    def test_tight_shape_and_no_owner_actions(self):
        for fields in [dict(action="start"), dict(group_id=True), dict(revision=True),
                       dict(reply_to=False), dict(body=" "), dict(body="x"*1201),
                       dict(body="@Someone Else Hello"), dict(request_id="spaces here")]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.post(**fields)
        for actor in ["owner", self.t.member, "human-"+"0"*32]:
            with self.assertRaises(store.Conflict):
                self.post(actor=actor)
        self.assertEqual(self.t.history(self.thread), [])
        self.assertEqual(self.post("x"*1200)["responders"], [])


class LongerNameTag(TestCase):
    def test_removed_longer_name_does_not_assign_current_single_word_name(self):
        self._removed_longer_name("Leo", "Leo Stone")

    def test_removed_longer_name_does_not_assign_current_full_name(self):
        self._removed_longer_name("Leo Stone", "Leo Stone Jr.")

    def _removed_longer_name(self, name, former):
        f=setup_fixture(self,HumanChat(),name=name)
        person=f.add(f.room,2,former,"former@example.org")
        body=f"@{former} Can you check?"
        self.assertEqual(f.post(body,revision=3)["responders"],[])
        f.change(f.room,3,action="remove",id=person)
        with self.assertRaisesRegex(ValueError,"Tag a current member"):
            f.post(body,"stale",revision=4)
        self.assertEqual(f.poll(),[])
        self.assertEqual(len(f.t.history(f.thread)),1)
        with self.assertRaises(ValueError):
            f.post(body,"removed-id",revision=4,mentions=[person])
        self.assertEqual(f.poll(),[])
        direct=f.post(f"@{name} Can you check?","current",revision=4)
        self.assertEqual(direct["responders"],[f.t.member])
        selected=f.post(body,"selected",revision=4,mentions=[f.t.member])
        self.assertEqual(selected["responders"],[f.t.member])
        self.assertEqual(f.post(body,"selected",revision=4,mentions=[f.t.member]),selected)
        self.assertEqual([m["id"] for m in f.poll()],[direct["event_id"],selected["event_id"]])
