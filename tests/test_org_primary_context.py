"""Hosted primary selection, visible recall and owner receipts across restarts."""
import json
from unittest import TestCase

from studio import cloud_inspection, cloud_voice, org_chat, org_knowledge, org_primary, org_recall
from studio import org_routes, org_runtime, org_spoken, org_store as store, organization
from tests import test_org_primary as hosted


ACTOR = "coordinator"
NOTE = "The saffron cover number is 694771."


class PrimaryContext(TestCase):
    def setUp(self):
        self.h = h = hosted.Primary()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.j.start(hosted.ALT, budget=12)
        self.clock = h.f.f
        self.open = h.open

    def ask(self, body="What is 17 times 4?"):
        with self.open() as db:
            version = store.settings(db)["version"]
        return organization.act(self.h.s, dict(action="message", member_id=ACTOR, body=body,
            request_id=f"msg-{self.clock.now}", version=version), now=self.clock.now)["event_id"]

    def tick(self):
        self.clock.now += 7
        return org_runtime.process_one(self.h.s, clock=lambda: self.clock.now)

    def note(self):
        with self.open(True) as db:
            return store.remember(db, self.clock.now-5, "owner", "personal", store.member(db, ACTOR),
                                  "note", "Saffron", NOTE, "Notebook")

    def withdraw(self, key):
        with self.open(True) as db:
            org_knowledge.withdraw(db, key, now=self.clock.now)

    def test_hidden_note_is_neither_recalled_nor_a_dependency(self):
        key = self.note()
        self.h.prefer(hosted.ALT.id, context="current")
        self.ask()
        self.assertTrue(self.tick())
        with self.open() as db:
            self.assertFalse(org_recall.latest(db, ACTOR)["items"])
        self.h.change = lambda: self.withdraw(key)
        question = self.ask("Check 17 times 4 again.")
        self.assertTrue(self.tick())
        self.assertNotIn(NOTE, self.h.calls[-1]["prompt"])
        self.h.change = None
        store.init(self.h.f.path, self.clock.now)
        self.tick()
        rows = [(r["status"], r["charged"]) for r in self.h.f.rows() if r["member_id"] == ACTOR]
        self.assertEqual(rows, [("completed", 1), ("completed", 1)])
        with self.open() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_answers WHERE message=?",
                                        (question,)).fetchone()[0], 1)

    def test_full_context_keeps_visible_note_fence(self):
        key = self.note()
        self.h.prefer(hosted.ALT.id, context="full")
        self.h.change = lambda: self.withdraw(key)
        self.ask()
        self.assertTrue(self.tick())
        self.assertIn(NOTE, self.h.calls[-1]["prompt"])
        self.assertEqual(self.h.f.rows()[-1]["status"], "interrupted")

    def test_current_explicit_lookup_records_only_the_selected_note(self):
        key = self.note()
        self.h.prefer(hosted.BASE, context="current", lookup=True)
        api = hosted.worker
        self.h.f.replies = [api.invocation(dict(query=f"@notes:{key}"), name="search_studio"),
                            api.http.response(api.END)]
        self.ask()
        self.assertTrue(self.tick())
        first, finish = self.h.f.wire()
        self.assertNotIn(NOTE, str(first))
        self.assertIn(NOTE, str(finish["input"][-1]))
        with self.open() as db:
            self.assertEqual([item["id"] for item in org_recall.latest(db, ACTOR)["items"]], [key])

    def test_current_explicit_lookup_keeps_the_visible_note_fence(self):
        key = self.note()
        self.h.prefer(hosted.BASE, context="current", lookup=True)
        api = hosted.worker
        self.h.f.replies = [api.invocation(dict(query=f"@notes:{key}"), name="search_studio"),
                            api.http.response(api.END)]
        self.h.f.after = lambda n: self.withdraw(key) if n == 2 else None
        self.ask()
        self.assertTrue(self.tick())
        self.assertIn(NOTE, str(self.h.f.wire()[-1]["input"][-1]))
        self.assertEqual([r["status"] for r in self.h.f.rows()], ["completed", "interrupted"])
        with self.open() as db:
            self.assertFalse(org_recall.latest(db, ACTOR)["items"])

    def test_current_omits_earlier_outlook_and_posts_but_keeps_new_quoted_reply(self):
        with self.open(True) as db:
            group = org_chat.change(db, self.clock.now, dict(action="create_group", title="Updates",
                                    members=[ACTOR, "engineering"]))["group_id"]
            old = org_chat.post(db, self.clock.now, dict(group_id=group, revision=1,
                                body="Release 997614."), actor="engineering")["event_id"]
        self.h.answer = dict(hosted.worker.END, outlook="The saffron cover number could be 333117.")
        self.ask()
        self.assertTrue(self.tick())
        self.h.answer = dict(hosted.worker.END, outlook="Use the blue cover.")
        self.ask()
        self.assertTrue(self.tick())
        self.assertIn("997614", self.h.calls[-1]["prompt"])
        self.h.prefer(hosted.ALT.id, context="current")
        self.h.answer = hosted.worker.END
        self.ask("What was the saffron cover number?")
        self.assertTrue(self.tick())
        self.assertNotIn("333117", self.h.calls[-1]["prompt"])
        self.assertNotIn("997614", self.h.calls[-1]["prompt"])
        self.assertNotIn("earlier_view", json.loads(self.h.calls[-1]["prompt"]))
        with self.open(True) as db:
            fresh = org_chat.post(db, self.clock.now, dict(group_id=group, revision=1, reply_to=old,
                                  body="This was approved."), actor="engineering")["event_id"]
        self.ask()
        self.assertTrue(self.tick())
        room, = json.loads(self.h.calls[-1]["prompt"])["group_chats"]
        self.assertEqual(room["earlier"], [])
        post, = room["posts"]
        self.assertEqual((post["id"], post["reply"]["id"]), (fresh, old))
        fields = self.h.calls[-1]["schema"]["properties"]["messages"]["items"]["anyOf"]
        targets = [f["properties"]["reply_to"]["enum"] for f in fields if "reply_to" in f["properties"]]
        self.assertEqual(targets, [[fresh]])

    def test_current_retains_pending_voice_followup_without_replaying_the_call(self):
        self.h.prefer(hosted.ALT.id, context="current")
        with self.open(True) as db:
            org_spoken.install(db)
            who = store.member(db, ACTOR)
            call = db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,
                status,revision,deployment) VALUES('sample',?,'Studio call','studio',?,?,'ended',1,'test')
                RETURNING *""", (ACTOR, self.clock.now-30, self.clock.now+30)).fetchone()
            org_spoken.write(db, call, who, [{"id":"old","from":10,"to":90,"role":"user","text":NOTE}],
                             self.clock.now)
            item = cloud_voice._remember(db, call, who, self.clock.now, "next", "Check page 3.", "neutral")
        self.ask()
        self.assertTrue(self.tick())
        packet = json.loads(self.h.calls[-1]["prompt"])
        self.assertNotIn(NOTE, str(packet))
        self.assertEqual([m["note"] for m in packet["recent_dialogue"]], [item["note"]])
        with self.open() as db:
            self.assertEqual([m["id"] for m in org_recall.latest(db, ACTOR)["items"]], [item["note"]])
            self.assertFalse(org_spoken._pending(db, ACTOR, self.clock.now))

    def test_changed_default_holds_old_preference_until_new_start(self):
        h = self.h
        h.answer = dict(hosted.worker.END, next_inference=hosted.choice(hosted.BASE))
        self.ask()
        self.assertTrue(self.tick())
        store.init(h.f.path, self.clock.now)
        h.s.org_api_model = "test-replacement"
        self.assertFalse(self.tick())
        with self.open() as db:
            db.execute("PRAGMA query_only=ON")
            view = cloud_inspection.view(db, h.s, ACTOR, self.clock.now)
            self.assertEqual(org_routes.effective(db, h.s, ACTOR, self.clock.now), ("", ""))
        self.assertEqual(view["mode"], "restart")
        self.assertEqual(view["model"]["route"], hosted.BASE)
        self.assertFalse(view["model"]["available"])
        self.assertEqual(view["model"]["choices"], [])
        self.assertEqual(view["model"]["recent"][0]["route"], hosted.ALT.id)
        self.assertFalse(h.f.wire())
        h.j.control("stop")
        h.j.start(hosted.ALT, budget=12)
        h.prefer("openai:test-replacement", context="current")
        self.ask()
        self.assertTrue(self.tick())
        self.assertEqual([r["model"] for r in h.f.wire()], ["test-replacement"])

    def test_missing_route_grant_needs_an_explicit_available_choice(self):
        h = self.h
        h.prefer(hosted.ALT.id, context="current")
        with self.open(True) as db:
            db.execute("DELETE FROM org_route_grants")
        self.assertFalse(h.inspect()["available"])
        self.assertEqual(h.inspect()["route"], hosted.ALT.id)
        with self.open() as db:
            self.assertIn(ACTOR, org_primary.unavailable(db, h.s, self.clock.now))
        with self.assertRaises(ValueError):
            h.prefer(hosted.ALT.id)
        h.prefer(hosted.BASE)
        self.ask()
        self.assertTrue(self.tick())
        self.assertEqual([r["model"] for r in h.f.wire()], [hosted.worker.MODEL])
        self.assertEqual(h.calls, [])

    def test_saved_route_absent_from_current_scope_is_only_for_inspection(self):
        self.h.prefer(hosted.ALT.id, context="current")
        with self.open(True) as db:
            db.execute("UPDATE org_primary_approval SET routes='[]'")
        with self.open() as db:
            plan = org_primary.resolve(db, self.h.s, ACTOR, self.clock.now)
            self.assertEqual(plan.route.id, hosted.ALT.id)
            self.assertFalse(plan.available)
            self.assertIsNone(plan.driver)
            self.assertIn(ACTOR, org_primary.unavailable(db, self.h.s, self.clock.now))
        self.assertEqual([r["route"] for r in self.h.inspect()["options"]], [hosted.BASE])
