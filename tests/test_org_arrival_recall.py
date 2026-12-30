"""Signed, exact Studio sources on private owner mail. All placements are local fixtures."""
from unittest import TestCase
from unittest.mock import call, patch

from studio import agent_arrival, agent_arrival_mail as mail, agent_history
from studio import org_agent_history, org_chat, org_knowledge, org_meet_chat, org_personal
from studio import org_review_links, org_store as store
from studio.agent import Agent
from studio.agent_store import digest
from tests.borrowed_fixture import setup_fixture
from tests import test_arrival_context as context, test_arrival_semantic as semantic
from tests.native_signed_checks import measured


class Recall(TestCase):
    def setUp(self):
        self.f = setup_fixture(self,context.Context())
        self.p, self.bob = self.f.p, self.f.bob

    def ask(self, text="Which build still needs help?"):
        return self.f.ask(self.bob, text)

    def recall(self, source, ids, client=None):
        data = dict(source, recall=ids)
        view = self.f.call(client or self.bob, "poll", data)
        self.assertEqual(set(view), {"items", "check"})
        self.assertEqual(view["check"], digest([source["source"], ids, view["items"]]))
        return view["items"], dict(data, recall_check=view["check"], body=context.ANSWER)

    def deliver(self, reply):
        return self.f.call(self.bob, "deliver", reply)["event"]

    def receipt(self, reply, client=None):
        data = dict(receipt=reply["event"], checksum=digest(reply))
        result = self.f.call(client or self.bob, "poll", data)
        if result["event"]:
            self.assertEqual(set(result),{"event","observation"})
            observation=result["observation"]
            self.assertEqual((observation["id"],observation["reply_to"],observation["thread"],observation["sender"],observation["text"]),
                             (result["event"],reply["event"],"dm:"+self.f.b,self.f.b,reply["body"]))
        else:
            self.assertEqual(result,{"event":0})
        return result["event"]

    def test_repeated_owner_questions_keep_their_original_sources_but_not_derived_answers(self):
        first = self.ask("Track the Arm build.")
        initial, reply = self.recall(first, [first["event"]])
        self.assertEqual(initial[0]["text"], "Track the Arm build.")
        sent = self.deliver(dict(reply, body="I will track it."))
        second = self.ask("What did we agree to track?")
        ids = [sent, second["event"], first["event"]]
        items, reply = self.recall(second, ids)
        self.assertEqual([i["id"] for i in items], ids)
        self.assertEqual(items[2:], initial)
        page = self.f.call(self.bob, "history", agent_history.selector(person="owner"))
        earlier = items[1]["earlier"]
        self.assertEqual([i["id"] for i in earlier], [first["event"], sent])
        self.assertEqual(items[1]["earlier_check"], digest(earlier))
        current = {k:v for k,v in items[1].items() if k not in ("earlier", "earlier_check")}
        self.assertEqual([current, items[0], items[2]], page["items"])
        derived = self.deliver(dict(reply, body="We agreed to track Arm."))
        self.f.restart()
        third = self.ask("Who was following that?")
        again, reply = self.recall(third, [derived, *ids, third["event"]])
        self.assertEqual(again[:-1], [items[0], dict(current, earlier_check=digest(earlier)), items[2]])
        last = self.deliver(reply)
        with self.p.db() as db:
            self.assertEqual({r[0] for r in db.execute("SELECT event FROM org_private_exchanges")},
                             {derived, last})
            self.assertIn("We agreed to track Arm.", str(org_chat.history(
                db, self.p.now, "dm:" + self.f.b, owner=True)))

    def test_exact_signed_recall_seeks_known_messages_not_every_current_peer(self):
        prior=self.ask("Keep the fixture label.")
        sent=self.deliver(dict(prior,body="The fixture label is saved."))
        note=mail.post(self.f.ada.agent,self.f.b,"Packaging is ready.",self.p.exchange,
                       operation="note",needs_reply=False)["result"]["event"]
        room=self.f.owner("create_group",title="Fixture discussion",members=[self.f.b,self.f.d])["group_id"]
        group=self.f.owner("group_message",group_id=room,revision=1,body="Fixture result.")["event_id"]
        other=self.f.ask(self.f.dan,"Separate private topic.")["event"]
        current=self.ask("Check the fixture label.")
        ids=[note,current["event"],group,sent,prior["event"],other]
        before=self.recall(current,ids)
        self.assertEqual([item["id"] for item in before[0]],ids[:-1])

        def sample():
            with store.database(self.p.path) as db:
                actor=self.f.b
                params=dict(placed=org_agent_history._placement(db,self.p.now,actor),now=self.p.now,
                            search=False,actor=actor,direct="dm:"+actor,thread="",direction="both",
                            author="",before=2**63-1,exclude=0,ids=store.compact(ids))
                names=org_agent_history._names(db)
                work=[]
                with measured(db,work=work):
                    rows=[dict(row) for row in org_agent_history._candidates(db,params,names)]
                return rows,sum(work)
        small=sample()
        with self.p.db() as db:
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,active,created_at,retired_at,reason)
                SELECT %s,parent_id,sector,rank,%s,role,region,personality,interests,active,
                       created_at,retired_at,reason FROM org_members WHERE id=%s""",
                ((f"recall-peer-{i}",f"Synthetic recall peer {i}",self.f.d) for i in range(12000)))
        large=sample()
        self.assertEqual(large[0],small[0])
        self.assertLessEqual(large[1],small[1]+30)
        self.assertEqual(self.recall(current,ids),before)

    def test_exact_ids_preserve_order_past_the_first_page_and_reject_invalid_lists(self):
        events = []
        with self.p.db() as db:
            for number in range(15):
                events.append(store.event(db, self.p.now, self.f.b, "handoff", "Build",
                                          f"Result {number}", peer=self.f.d))
        source = self.ask()
        ids = events[:8][::-1]
        items, reply = self.recall(source, ids)
        self.assertEqual([item["id"] for item in items], ids)
        future = self.ask("Any changes?")["event"]
        for bad in ([], [True], [False], [0], [-1], [1.0], [str(ids[0])], [ids[0]] * 2,
                    [[ids[0]]], {}, None, events[:9], [future], [2**63]):
            with self.subTest(bad=bad):
                self.assertRaises(ValueError, self.recall, source, bad)
                self.assertRaises(ValueError, self.deliver, dict(reply, recall=bad))
        self.assertRaises(ValueError, self.deliver, dict(reply, recall=ids[::-1]))
        self.assertRaises(ValueError, self.deliver, dict(reply, recall_check="0"*64))
        for missing in ("recall", "recall_check"):
            self.assertRaises(ValueError, self.deliver, {k:v for k,v in reply.items() if k != missing})
        self.assertRaises(ValueError, self.f.call, self.bob, "poll", dict(source, recall=ids, lookup=context.WORK))
        self.assertRaises(ValueError, self.deliver, dict(reply, memory="Local thoughts."))
        self.deliver(reply)

    def test_other_participants_isolated_sensitive_and_held_events_are_omitted(self):
        f = self.f
        other = f.ask(f.dan, "Different recipient.")["event"]
        earlier = self.ask("Show the saved label.")
        with self.p.db() as db:
            answer = store.event(db, self.p.now, f.b, "personal_account", "Directory", "Marigold.")
            org_chat.answer(db, f.b, answer, [dict(id=earlier["event"], body="Show the saved label.")])
            def post(text):
                return store.event(db, self.p.now, f.b, "handoff", "Build", text, peer=f.d)
            isolated, held, sensitive = post("Hidden."), post("Waiting."), post("Email me@example.test.")
            org_personal.isolate(db, isolated, {})
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)", (held, self.p.now+60))
        source = self.ask()
        hidden = [other, earlier["event"], answer, isolated, held, sensitive]
        self.assertEqual(self.recall(source, hidden)[0], [])
        self.assertEqual(self.recall(source, [*hidden, source["event"]])[0],
                         self.recall(source, [source["event"]])[0])
        _, pair = f.pair()
        manager = f.ask(f.aster)
        self.assertEqual(self.recall(manager, [pair, other], f.aster)[0], [])

    def test_peer_group_meet_and_wrong_seat_cannot_use_owner_recall(self):
        f = self.f
        peer = mail.post(f.ada.agent, f.b, "Check this.", self.p.exchange,
                         operation="question", needs_reply=True)["result"]["event"]
        room = f.owner("create_group", title="Build", members=[f.b, f.d])["group_id"]
        post = f.owner("group_message", group_id=room, revision=1, body="@Bob Please check.")["event_id"]
        requests = [f.request(self.bob, key) for key in (peer, post)]
        source = self.ask()
        _, reply = self.recall(source, [peer])
        self.assertRaises(ValueError, self.recall, source, [peer], f.dan)
        self.assertRaises(ValueError, f.call, f.dan, "deliver", reply)
        with self.p.db() as db:
            org_meet_chat.queue(db, self.p.now, f.b, source["event"], "a"*20)
        for request in (*requests, source):
            self.assertRaises(ValueError, self.recall, request, [peer])
            self.assertRaises(ValueError, self.deliver, dict(reply, **request))

    def test_correcting_the_original_during_delivery_also_invalidates_its_answer(self):
        old = self.ask("The Cypress budget is 0.250 SYS.")
        answer = self.deliver(dict(old, body="Cypress has 0.250 SYS."))
        source = self.ask("How much do we have?")
        ids = [answer, old["event"]]
        items, reply = self.recall(source, ids)
        self.assertEqual(len(items), 2)
        def correct(packet):
            self.f.owner("message", member_id=self.f.b, body="Use 0.125 SYS instead.", reply_to=old["event"],supersedes=old["event"])
            return self.p.exchange(packet)
        self.assertRaises(ValueError, agent_arrival.call, self.bob.agent, "deliver", reply, correct)
        self.f.restart()
        raw=self.recall(source,ids)[0]
        self.assertEqual(raw[0]["superseded_sources"],[old["event"]])
        self.assertIn("superseded_by",raw[1])
        self.assertRaises(ValueError, self.deliver, reply)
        self.assertEqual(self.f.request(self.bob, source["event"]), source)

    def test_rejoining_a_group_cannot_restore_prior_anchor(self):
        f = self.f
        room = f.owner("create_group", title="Build", members=[f.b, f.d])["group_id"]
        post = f.owner("group_message", group_id=room, revision=1, body="Packaging passed.")["event_id"]
        source = self.ask()
        items, reply = self.recall(source, [post])
        self.assertEqual(items[0]["thread"], f"group:{room}")
        for action, revision in (("remove_group", 1), ("add_group", 2)):
            f.owner(action, members=[f.b], group_id=room, revision=revision)
            self.assertEqual(self.recall(source, [post])[0], [])
            self.assertRaises(ValueError, self.deliver, reply)
        self.assertEqual(f.request(self.bob, source["event"]), source)

    def test_withdrawal_holds_only_the_dependent_reply_and_rejects_a_pending_send(self):
        _, event = self.f.pair()
        with self.p.db() as db:
            job, note = self.f.evidence(db)
            org_review_links.bind(db, event, {job})
        source = self.ask()
        _, reply = self.recall(source, [event])
        answer = self.deliver(reply)
        self.assertEqual(self.receipt(reply), answer)
        follow = self.ask("What do you recommend?")
        _, pending = self.recall(follow, [event, source["event"]])
        with self.p.db() as db:
            org_knowledge.withdraw(db, note, now=self.p.now+1)
        self.p.now += 2
        self.f.restart()
        self.assertEqual(self.receipt(reply), 0)
        for data in (reply, pending):
            self.assertRaises(ValueError, self.deliver, data)
        items, _ = self.recall(follow, [event, source["event"], answer])
        self.assertEqual([item["id"] for item in items], [source["event"]])
        with self.p.db() as db:
            self.assertIn(answer, org_review_links.hidden(db, [answer]))
            self.assertNotIn(reply["body"], str(org_chat.history(db, self.p.now, "dm:"+self.f.b, owner=True)))

    def test_stale_source_and_actual_credentials_never_close_a_different_question(self):
        _, event = self.f.pair()
        source, other = self.ask(), self.ask()
        _, reply = self.recall(source, [event])
        self.assertRaises(ValueError, self.deliver, dict(reply, **other))
        for text in ("api_key="+"x"*32,"A join1_ invitation"):
            self.assertRaises(ValueError, self.deliver, dict(reply, body=text))
        self.assertEqual(self.f.request(self.bob, source["event"]), source)
        self.f.owner("message", member_id=self.f.b, reply_to=source["event"],supersedes=source["event"],
                     body="Correction: Check the Lime release instead.")
        self.assertRaises(ValueError, self.deliver, reply)
        self.assertEqual(self.f.request(self.bob, other["event"]), other)
        _, fresh=self.recall(other,[event])
        self.deliver(dict(fresh,body="See Work #3. Try bob@example.test."))

    def test_group_title_withdrawal_reaches_the_reply_even_with_a_separate_worklog_lookup(self):
        f = self.f
        room = f.owner("create_group", title="Orchid release", members=[f.b, f.d])["group_id"]
        first, later = [f.owner("group_message", group_id=room, revision=1, body=text)["event_id"]
                        for text in ("Review the bundle.", "All checks passed.")]
        with self.p.db() as db:
            job, note = f.evidence(db)
            org_review_links.bind(db, first, {job})
            db.execute("CREATE TABLE org_group_titles(room BIGINT,event BIGINT,job BIGINT)")
            db.execute("INSERT INTO org_group_titles VALUES(%s,%s,%s)", (room, first, job))
        source = self.ask()
        items, reply = self.recall(source, [later])
        self.assertEqual(items[0]["title"], "Orchid release")
        _, work = f.read(self.bob, source, context.WORK)
        event = self.deliver({**reply, **work})
        with self.p.db() as db:
            org_knowledge.withdraw(db, note, now=self.p.now+1)
            self.assertIn(event, org_review_links.hidden(db, [event]))

    def test_paused_blind_or_departed_seat_cannot_read_or_complete(self):
        source = self.ask()
        ids = [source["event"]]
        _, reply = self.recall(source, ids)
        def denied():
            self.assertRaises(ValueError, self.recall, source, ids)
            self.assertRaises(ValueError, self.deliver, reply)
        self.p.share(False)
        denied()
        self.p.share(True)
        denied()
        source = self.f.request(self.bob, source["event"])
        _, reply = self.recall(source, ids)
        with self.p.db() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)", (self.f.b,))
        denied()
        with self.p.db() as db:
            db.execute("DELETE FROM org_reading WHERE member_id=%s", (self.f.b,))
        self.f.call(self.bob, "leave", {})
        denied()

    def test_changed_role_blocks_old_recall_including_the_new_message(self):
        from tests.independent_fixtures import current
        source=self.ask()
        _,reply=self.recall(source,[source["event"]])
        # The original receipt binds assignment ancestry. A new signed role
        # requires a fresh source before even the same message can be read.
        view=self.p.preview()
        plan=current(view["packet"])
        with self.p.db() as db:
            name=store.member(db,self.f.b)["name"]
        plan[name]["role"]="Independent verifier"
        self.assertEqual(self.p.call(dict(action="apply",grant=view["grant"],stamp=view["stamp"],
            operation="changed-role",plan=dict(placements=list(plan.values()))))["changed"],1)
        self.assertRaises(ValueError,self.recall,source,[source["event"]])
        self.assertRaises(ValueError,self.deliver,reply)
        fresh=self.f.request(self.bob,source["event"])
        self.assertNotEqual(source,fresh)
        self.deliver(dict(fresh,body="I can check that."))

    def test_rollback_and_lost_success_receipt_are_idempotent_after_reopen(self):
        _, event = self.f.pair()
        source = self.ask()
        _, reply = self.recall(source, [event])
        with patch("studio.org_arrival_context.isolate", side_effect=TimeoutError):
            self.assertRaises(TimeoutError, self.deliver, reply)
        self.assertEqual(self.f.request(self.bob, source["event"]), source)
        def lose(packet):
            self.p.exchange(packet)
            raise TimeoutError
        self.assertRaises(TimeoutError, agent_arrival.call, self.bob.agent, "deliver", reply, lose)
        self.f.restart()
        agent = Agent(self.bob.agent.path)
        data = dict(receipt=reply["event"], checksum=digest(reply))
        receipt = agent_arrival.call(agent, "poll", data, self.p.exchange)["result"]
        result = agent_arrival.call(agent, "deliver", reply, self.p.exchange)["result"]
        self.assertEqual(receipt, {"event":result["event"],"observation":result["observation"]})
        self.assertEqual(self.deliver(reply), result["event"])
        self.assertRaises(ValueError, self.deliver, dict(source, body=reply["body"]))
        with self.p.db() as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT report,message FROM org_chat_answers")],
                             [(result["event"], source["event"])])

    def test_receipt_is_a_read_only_exact_match_even_when_the_lookup_is_isolated(self):
        source = self.ask()
        _, reply = self.f.read(self.bob, source, context.WORK)
        self.assertEqual(self.receipt(reply), 0)
        with self.p.db() as db:
            self.assertTrue(db.table_exists("org_arrival_mail"))
            self.assertFalse(db.execute("SELECT 1 FROM org_arrival_mail").fetchone())
        self.assertEqual(self.f.request(self.bob, source["event"]), source)
        sent = self.deliver(reply)
        follow = self.ask("Was it checked?")
        self.assertEqual(self.recall(follow, [source["event"], sent])[0], [])
        self.assertEqual(self.receipt(reply), sent)
        self.assertEqual(self.receipt(dict(reply, body="A different answer.")), 0)
        self.assertEqual(self.receipt(dict(reply, **follow)), 0)
        self.assertEqual(self.receipt(reply, self.f.ada), 0)
        data=dict(delivered=reply["event"],checksum=digest(reply))
        confirmed=self.f.call(self.bob,"poll",data)
        self.assertEqual((confirmed["event"],confirmed["observation"]["text"]),(sent,reply["body"]))
        self.assertEqual(self.f.call(self.f.ada,"poll",data),{"event":0})
        self.assertEqual(self.f.call(self.bob,"poll",dict(data,checksum="0"*64)),{"event":0})
        for event in (0, -1, True, "1"):
            self.assertRaises(ValueError, self.f.call, self.bob, "poll",
                              dict(receipt=event, checksum=digest(reply)))
        self.assertEqual(self.f.request(self.bob, follow["event"]), follow)
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_answers").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_mail").fetchone()[0], 1)
            db.execute("UPDATE org_chat_log SET thread='trash:old' WHERE event_id=%s", (sent,))
        self.assertEqual(self.receipt(reply), 0)

    def test_receipt_confirms_only_the_exact_current_authored_peer_reply(self):
        f = self.f
        peer = mail.post(f.ada.agent, f.b, "Check this.", self.p.exchange,
                         operation="question", needs_reply=True)["result"]["event"]
        reply = dict(f.request(self.bob, peer), body="Looking into that.")
        delivered = f.call(self.bob, "deliver", reply)
        data = dict(receipt=peer, checksum=digest(reply))
        result = f.call(self.bob, "poll", data)
        self.assertEqual(set(result), {"event", "observation"})
        self.assertGreater(result["event"], peer)
        self.assertEqual(result["event"], delivered["event"])
        item = result["observation"]
        self.assertEqual(item, delivered["observation"])
        self.assertEqual((item["id"], item["reply_to"], item["thread"], item["sender"], item["kind"], item["text"]),
                         (result["event"], peer, org_chat.pair(f.b, f.ada.sync()["actor"]), f.b, "handoff", reply["body"]))
        self.assertEqual(f.call(self.bob, "poll", dict(data, checksum="0"*64)), {"event":0})
        self.assertEqual(f.call(f.ada, "poll", data), {"event":0})

    def test_receipt_confirms_only_the_exact_current_authored_group_reply(self):
        f = self.f
        room = f.owner("create_group", title="Build", members=[f.b, f.d])["group_id"]
        group = f.owner("group_message", group_id=room, revision=1, body="@Bob Please check.")["event_id"]
        reply = dict(f.request(self.bob, group), body="Looking into that.")
        delivered = f.call(self.bob, "deliver", reply)
        answer = delivered["event"]
        self.assertGreater(answer, group)
        data = dict(receipt=group, checksum=digest(reply))
        result = f.call(self.bob, "poll", data)
        self.assertEqual(set(result), {"event", "observation"})
        self.assertEqual(result["event"], answer)
        observation = result["observation"]
        self.assertEqual((observation["id"], observation["reply_to"], observation["thread"],
                          observation["sender"], observation["kind"], observation["text"]),
                         (answer, group, f"group:{room}", f.b, "group", reply["body"]))
        self.assertEqual(delivered["observation"], observation)
        self.assertEqual(f.call(self.bob, "poll", data), result)
        self.assertEqual(f.call(self.bob, "poll", dict(data, checksum="0"*64)), {"event":0})
        self.assertEqual(f.call(f.dan, "poll", data), {"event":0})
        f.owner("remove_group", group_id=room, revision=1, members=[f.b])
        self.assertEqual(f.call(self.bob, "poll", data), {"event":0})
        f.owner("add_group", group_id=room, revision=2, members=[f.b])
        self.assertEqual(f.call(self.bob, "poll", data), {"event":0})

    def test_receipt_respects_busy_paused_and_superseded_mail(self):
        source = self.ask("The Cypress budget is 0.250 SYS.")
        reply = dict(source, body="Cypress has 0.250 SYS.")
        answer = self.deliver(reply)
        self.assertEqual(self.receipt(reply), answer)
        with self.p.db() as db:
            db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(%s,0,%s,%s,'local','preparing')""", (self.f.b, self.p.now, self.p.now+5))
        self.assertEqual(self.receipt(reply), 0)
        self.p.now += 6
        self.assertEqual(self.receipt(reply), answer)
        self.p.share(False)
        self.assertEqual(self.receipt(reply), answer)
        self.p.share(True)
        self.f.owner("message", member_id=self.f.b, body="Use 0.125 SYS instead.", reply_to=source["event"],supersedes=source["event"])
        self.assertEqual(self.receipt(reply), 0)


class Combined(TestCase):
    def test_room_loss_between_vector_preflight_and_commit_prevents_delivery(self):
        s = setup_fixture(self,semantic.Semantic())
        f = s.f
        room = f.owner("create_group", title="Orchid", members=[f.b, f.d])["group_id"]
        post = f.owner("group_message", group_id=room, revision=1, body="Tests passed.")["event_id"]
        source = f.ask(s.bob)
        view = f.call(s.bob, "poll", dict(source, recall=[post]))
        _, reply = f.read(s.bob, source, agent_history.selector(semantic.TOPIC))
        reply.update(recall=[post], recall_check=view["check"])
        def revoke(query):
            f.owner("remove_group", members=[f.b], group_id=room, revision=1)
            return semantic.VECTOR
        s.index.query.side_effect = revoke
        self.assertRaises(ValueError, f.call, s.bob, "deliver", reply)
        self.assertEqual(s.index.query.call_args_list, [call(semantic.TOPIC)]*2)
        self.assertEqual(f.request(s.bob, source["event"]), source)

    def test_unchanged_search_and_exact_recall_revalidate_independently(self):
        s = setup_fixture(self,semantic.Semantic())
        f = s.f
        _, event = f.pair()
        source = f.ask(s.bob)
        data = dict(source, recall=[event, source["event"]])
        view = f.call(s.bob, "poll", data)
        self.assertEqual(len(view["items"]), 2)
        s.index.query.assert_not_called()
        page, reply = f.read(s.bob, source, agent_history.selector(semantic.TOPIC))
        s.check_notes(page["library"])
        reply.update(recall=data["recall"], recall_check=view["check"])
        for edit in (dict(recall_check="0"*64), dict(recall=[]), dict(check="0"*64)):
            self.assertRaises(ValueError, f.call, s.bob, "deliver", dict(reply, **edit))
        receipt = f.call(s.bob, "deliver", reply)
        self.assertEqual(f.call(s.bob, "deliver", reply), receipt)
        self.assertEqual(s.index.query.call_args_list, [call(semantic.TOPIC)]*3)
        with s.p.db() as db:
            self.assertEqual({r[0] for r in db.execute("SELECT event FROM org_private_exchanges")},
                             {source["event"], receipt["event"]})
