"""A private lesson can depend on both a live DM and an explicit history lookup."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_inference, agent_store
from tests import test_agent_mail_context as mail, test_agent_memory_mail as owner


class MixedMemory(TestCase):
    def exchange(self, body, lesson="", topic="compiler"):
        event = self.f.ask(body)
        self.f.model.return_value = owner.offer(f"Recorded {event}.", topic=topic, lesson=lesson)
        self.wake()
        return event

    def age(self, label, count=3):
        for i in range(count):
            self.exchange(f"Does the {label} package {i} pass?")

    def teach(self, *, direct=False, hide_recent=False, expose_recent=False):
        self.observatory = self.exchange("The observatory uses a sundial.")
        earlier = self.exchange("Case 03. The Orion memo names buttercup as the launch color.",
                                "Keep the case palette handy." if direct else "", topic="Case")
        self.age("first",0 if expose_recent else 3)
        if hide_recent:
            # Keep the unrelated first source outside the natural recent
            # view as well as the selected signed lookup. No model turn.
            action=self.f.f.owner
            room=action("create_group",title="Unrelated passive updates",members=["coordinator",self.f.f.member])["group_id"]
            for i in range(15):
                action("group_message",group_id=room,revision=1,body=f"Passive unrelated update {i}.")
        self.f.ask("Find the Orion memo in earlier history.")
        query = dict(query="Orion", person="owner", group="", direction="received", limit=5, before=0)
        self.f.model.side_effect = [owner.offer(query, action="history"),
                                    mail.decision("answer", "The color is buttercup.")]
        self.wake("ready")
        self.wake()
        self.f.model.side_effect = None
        learned = self.exchange("Case 12. The compiler uses the Magnolia target.",
                                "Ask about Olivine when comparing compiler traces.")
        self.assertIn("buttercup", str(self.f.model.call_args.args[1]))
        if hide_recent:
            self.assertNotIn("sundial",str(self.f.packet()))
        self.age("second",0 if expose_recent else 3)
        return earlier, learned

    def old_merge(self, actor, earlier):
        # Older workers retained the last of two stamps for the same event.
        # Keep the exact original parent records and simulate that merge.
        with actor.store(write=True) as db:
            def origins(topic):
                row = db.execute("SELECT origins FROM agent_insights WHERE topic=?", (topic,)).fetchone()
                return json.loads(row[0])

            lesson, pointer = origins("compiler"), origins("Studio conversation")
            self.assertNotEqual(lesson["events"][str(earlier)], pointer["events"][str(earlier)])
            lesson["events"].update(pointer["events"])
            db.execute("UPDATE agent_insights SET origins=? WHERE topic='compiler'",
                       (agent_store.encode(lesson),))


class Pointers(MixedMemory):
    def setUp(self):
        f = self.f = owner.OwnerMemory()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.wake = f.wake
        actor = f.c.actor
        with actor.store(write=True) as db:
            agent_inference.grant(db, actor.actor, route="llama:test", private=True, calls=20)

    def test_cold_mixed_lesson_reopens_each_source_only_as_originally_seen(self):
        earlier, learned = self.teach()
        current = self.exchange("What did we decide for the compiler?")
        self.assertCountEqual(self.f.c.requests("deliver")[-1]["recall"], [current, earlier, learned])
        reminders = self.f.packet()["your_memory"]["reminders"]
        self.assertIn("Olivine", str(reminders))
        lesson, = (card for card in reminders if "Olivine" in card["thought"])
        sources = {s["id"]: s for s in lesson["sources"]}
        self.assertIn("Magnolia", sources[learned]["text"])
        self.assertIn("earlier_check", sources[learned])
        self.assertIn("buttercup", sources[earlier]["text"])
        self.assertNotIn("earlier_check", sources[earlier])
        self.assertNotIn("sundial", str(reminders))
        self.assertNotIn("Olivine", str(self.f.p.sent))

    def test_correcting_a_lookup_parent_retires_the_derived_claim(self):
        earlier, _ = self.teach()
        self.f.f.owner(body="Use violet for the Orion launch instead.", reply_to=earlier,supersedes=earlier)
        self.f.model.return_value = owner.offer("Violet now.")
        self.f.wake()
        self.exchange("What did we decide for the compiler?")
        self.assertNotIn("Olivine", str(self.f.packet()))

    def test_correction_during_generation_cannot_commit_the_mixed_lesson(self):
        _, learned = self.teach()
        count = len(self.f.c.requests("deliver"))
        self.f.ask("What is the compiler target?")

        def correct(*args, **kwargs):
            self.f.f.owner(body="Use Cherry for the compiler instead.", reply_to=learned,supersedes=learned)
            return owner.offer("Magnolia.", lesson="Keep looking for Flowerpot.")

        self.f.model.side_effect = correct
        self.f.wake("held")
        self.assertIn("Olivine", str(self.f.packet()))
        self.assertEqual(len(self.f.c.requests("deliver")), count)
        self.assertNotIn("Flowerpot", str(self.f.c.actor.reflections()))

    def test_correction_to_context_hidden_from_lookup_leaves_nested_lesson_intact(self):
        self.teach(hide_recent=True)
        self.exchange("What did we decide for the compiler?", "Read Cobalt traces.", topic="minerals")
        self.correct_observatory()
        self.exchange("What do we know about minerals?")
        self.assertIn("Cobalt", str(self.f.packet()))
        self.assertNotIn("sundial", str(self.f.packet()))

    def test_correction_to_exposed_recent_source_retires_nested_lesson(self):
        # Leave the original source well inside the bounded recent page.
        self.teach(expose_recent=True)
        self.exchange("What did we decide for the compiler?", "Read Cobalt traces.", topic="minerals")
        self.assertIn("sundial",str(self.f.packet()))
        actor=self.f.c.actor
        with actor.store() as db:
            origins=json.loads(db.execute("SELECT origins FROM agent_insights WHERE topic='minerals'").fetchone()[0])
            self.assertTrue(any(key.startswith(f"studio_chat:{self.observatory}:")
                                for key in origins["local_records"]))
        self.correct_observatory()
        self.exchange("What do we know about minerals?")
        self.assertNotIn("Cobalt",str(self.f.packet()))
        self.assertNotIn("sundial",str(self.f.packet()))

    def correct_observatory(self):
        self.f.f.owner(body="Correction, use a clock at the observatory.", reply_to=self.observatory,supersedes=self.observatory)
        self.f.model.return_value = owner.offer("Clock now.")
        self.f.wake()

    def test_same_event_seen_directly_and_as_lookup_retains_its_context_check(self):
        earlier, _ = self.teach(direct=True)
        self.check_direct_context(earlier)

    def test_old_merge_cannot_revive_a_lesson_when_direct_context_disappears(self):
        earlier, _ = self.teach(direct=True)
        self.old_merge(self.f.c.actor, earlier)
        self.check_direct_context(earlier)

    def check_direct_context(self, earlier):
        self.exchange("What did we decide for the compiler?")
        reminders = self.f.packet()["your_memory"]["reminders"]
        self.assertIn("Olivine", str(reminders))
        sources = {s["id"]: s for card in reminders for s in card.get("sources", ())}
        self.assertIn("earlier_check", sources[earlier])
        self.correct_observatory()
        self.exchange("Which compiler target?")
        self.assertNotIn("Olivine", str(self.f.packet()))

    def test_old_source_only_pointer_and_pending_hint_survive_literal_refresh(self):
        from studio import agent_memory
        earlier,_=self.teach()
        actor=self.f.c.actor
        pointer,=(r for r in actor.reflections() if r["events"]==[earlier])
        with actor.store(write=True) as db:
            row=db.execute("SELECT * FROM agent_insights WHERE id=?",(pointer["id"],)).fetchone()
            terms=json.loads(row["terms"])
            self.assertIn(agent_store.digest("orion")[:16],terms)
            self.assertEqual(row["insight"],"")
            # Model-selected historical source hint from the prior revision.
            # A migrated pointer has no source transcript to re-tokenize.
            db.execute("PRAGMA user_version=0")
            previous=dict(topic=row["topic"],insight=row["insight"],summary=row["summary"],
                importance=row["importance"],parents=json.loads(row["parents"]),
                origins=json.loads(row["origins"]),terms=terms)
        from studio.agent import Agent
        fresh=Agent(actor.path)
        visible=[r for r in fresh.reflections("Orion") if r["id"]==pointer["id"]]
        self.assertEqual(visible,[pointer])
        with fresh.store() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],0)
        with fresh.store(write=True) as db:
            agent_memory._refresh_terms(db)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],1)
            # The same old pending exact draft can settle after the upgrade.
            # Original source content/authority stay in the signed store.
            db.execute("DELETE FROM agent_insights WHERE id=?",(pointer["id"],))
            agent_memory._remember(db,pointer["id"],row["scope"],previous,row["created"])
            self.assertIn(agent_store.digest("orion")[:16],json.loads(db.execute(
                "SELECT terms FROM agent_insights WHERE id=?",(pointer["id"],)).fetchone()[0]))
        self.assertEqual([r["id"] for r in fresh.reflections("Orion") if r["id"]==pointer["id"]],[pointer["id"]])
        fresh.forget_reflection(pointer["id"])
        self.assertFalse(any(r["id"]==pointer["id"] for r in fresh.reflections("Orion")))

    def test_old_learned_source_labels_remain_exact_not_lexical_aliases(self):
        from studio import agent_memory
        self.exchange("The Willow sample and Devon sizing require attention.",
                      "Keep the current calibration.",topic="Calibration")
        actor=self.f.c.actor
        before=actor.reflections("Calibration")
        self.assertEqual(len(before),1)
        row_id=before[0]["id"]
        with actor.store(write=True) as db:
            row=db.execute("SELECT * FROM agent_insights WHERE id=?",(row_id,)).fetchone()
            indexed=json.loads(row["terms"])
            self.assertTrue(agent_memory._labels("The Willow sample and Devon sizing require attention.",writing=True)<=set(indexed))
            indexed.append(agent_store.digest("bitcoin")[:16])
            db.execute("UPDATE agent_insights SET terms=? WHERE id=?",(agent_store.encode(indexed),row_id))
            db.execute("PRAGMA user_version=0")
            old=dict(topic=row["topic"],insight=row["insight"],summary=row["summary"],
                importance=row["importance"],terms=indexed,parents=json.loads(row["parents"]),
                origins=json.loads(row["origins"]))
        for query in ("Willow sample","Devon sizing"):
            self.assertEqual(actor.reflections(query),before)
        self.assertFalse(actor.reflections("Bitcoin"))
        self.assertFalse(actor.reflections("BTC"))
        with actor.store(write=True) as db:
            agent_memory._refresh_terms(db)
            db.execute("DELETE FROM agent_insights WHERE id=?",(row_id,))
            agent_memory._remember(db,row_id,row["scope"],old,row["created"])
        for query in ("Willow sample","Devon sizing"):
            self.assertEqual(actor.reflections(query),before)
        self.assertFalse(actor.reflections("Bitcoin"))
        self.assertFalse(actor.reflections("BTC"))
        actor.forget_reflection(row_id)
        self.assertFalse(actor.reflections("Willow sample"))

    def test_legacy_pending_pointer_recovers_original_signed_receipt_only(self):
        self.exchange("The observatory uses a sundial.")
        source=self.exchange("Case 03. The Magnolia memo names buttercup as the launch color.")
        self.age("first")
        self.f.ask("Find Magnolia in earlier history.")
        query=dict(query="Magnolia",person="owner",group="",direction="received",limit=5,before=0)
        self.f.model.side_effect=[owner.offer(query,action="history"),mail.decision("answer","The color is buttercup.")]
        self.wake("ready")
        def lost(packet):
            reply=self.f.p.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError("Committed reply with lost acknowledgement")
            return reply
        self.wake("check slot",lost)
        a=self.f.c.actor
        before=len(self.f.c.requests("deliver")),self.f.model.call_count
        with a.store(write=True) as db:
            row,=[r for r in db.execute("SELECT request,data FROM agent_pending_insights WHERE event>0")]
            saved=json.loads(row["data"])
            self.assertIn(agent_store.digest("magnolia")[:16],saved["draft"]["terms"])
            self.assertTrue(saved["draft"].pop("literal_terms"))
            db.execute("UPDATE agent_pending_insights SET data=? WHERE request=?",
                       (agent_store.encode(saved),row["request"]))
            db.execute("PRAGMA user_version=0")
        self.wake("idle")
        self.assertEqual((len(self.f.c.requests("deliver")),self.f.model.call_count),before)
        pointer,=[r for r in a.reflections("Magnolia") if r["events"]==[source]]
        self.assertEqual(pointer["insight"],"")
        with a.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_pending_insights WHERE event>0").fetchone())
        a.forget_reflection(pointer["id"])
        self.assertFalse(a.reflections("Magnolia"))

    def test_discarding_signed_owner_source_erases_its_learned_local_lesson(self):
        from studio import agent_observation_turn as attention
        lesson="A distinct learned owner lesson must be erased."
        event=self.exchange("The Willow sample needs calibration.",lesson,topic="Calibration")
        actor=self.f.c.actor
        self.assertIn(lesson,str(actor.reflections("Calibration")))
        with actor.store() as db:
            row,=[i for i in attention.iter_observations(db,actor,["studio_chat"])
                  if i["source_id"]==event]
        actor.consume_observations([row["id"]],retain=False)
        with actor.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_insights WHERE topic='Calibration'").fetchone())
            self.assertNotIn(lesson.encode(),db.serialize())
        self.assertFalse(actor.reflections("Calibration"))
        # The owner's original Studio conversation is still lawfully
        # available to the same audience. Discard is actor-local only.
        self.exchange("What was the Willow sample?")
        self.assertNotIn(lesson,str(self.f.packet()))

    def test_removing_the_pointer_forgets_the_derived_lesson(self):
        earlier, _ = self.teach()
        actor = self.f.c.actor
        pointer, = (r for r in actor.reflections() if r["events"] == [earlier])
        actor.forget_reflection(pointer["id"])
        self.assertEqual(actor.reflections(), [])
        self.exchange("What did we decide for the compiler?")
        self.assertNotIn("Olivine", str(self.f.packet()))


class LivePointers(MixedMemory):
    def setUp(self):
        from tests import test_agent_live_recall as live
        f = self.f = live.Recall()
        self.addCleanup(f.doCleanups)
        f.setUp()
        actor = f.f.agent
        with actor.store(write=True) as db:
            grant = dict(f.call.cfg.grants[0], calls=15)
            agent_inference.grant(db, actor.actor, private=True, **grant)

    def wake(self, expected="completed"):
        from tests.test_agent_hiring import PARENT
        worker = self.f.f
        result = worker.fleet.tick([PARENT], peers={PARENT: worker.send}, mail_tools=True)
        self.assertEqual(result[PARENT], expected)

    def check_call(self, *, direct=True, legacy=False, correction=False):
        earlier, learned = self.teach(direct=direct)
        if legacy:
            self.old_merge(self.f.f.agent, earlier)
        if correction:
            self.f.ask("Correction, use a clock at the observatory.", reply_to=self.observatory,supersedes=self.observatory)
        self.f.ask("Please discuss compiler testing.")
        call = self.f.call
        call.start()
        self.assertEqual(call.status(), ("live", "session_7"))
        self.assertEqual(self.f.requests(), [])
        instructions = call.ctx.await_args.args[0].instructions
        self.assertIn(call.secret, instructions)
        self.assertNotIn("Olivine", str(call.wire))
        self.assertNotIn("Olivine",instructions)

    def test_direct_parent_survives_private_live_open(self):
        self.check_call()

    def test_old_merge_uses_full_live_witness(self):
        self.check_call(legacy=True)

    def test_old_merge_cannot_revive_on_live_after_correction(self):
        self.check_call(legacy=True, correction=True)

    def test_live_never_projects_away_context_to_accept_a_search_pointer(self):
        self.check_call(direct=False)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL.")
class PostgresPointerUpgrade(MixedMemory):
    def setUp(self):
        from types import SimpleNamespace
        from tests.pg_fixture import pg_pool
        pool=self.enterContext(pg_pool())
        class FixturePool:
            db=SimpleNamespace(close=lambda:None)
            connection=pool.connection
        self.enterContext(patch("tests.test_agent_worker_mail._Pool",return_value=FixturePool()))
        Pointers.setUp(self)

    test_old_source_only_pointer_and_pending_hint_survive_literal_refresh=Pointers.test_old_source_only_pointer_and_pending_hint_survive_literal_refresh
    test_legacy_pending_pointer_recovers_original_signed_receipt_only=Pointers.test_legacy_pending_pointer_recovers_original_signed_receipt_only
    test_old_learned_source_labels_remain_exact_not_lexical_aliases=Pointers.test_old_learned_source_labels_remain_exact_not_lexical_aliases

    test_discarding_signed_owner_source_erases_its_learned_local_lesson=Pointers.test_discarding_signed_owner_source_erases_its_learned_local_lesson
