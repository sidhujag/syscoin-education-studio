"""Internal staffing, review and succession on an isolated organization database."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import organization, org_brain as brain, org_knowledge as knowledge
from studio import org_runtime as runtime, org_store as store

NOW = 1_800_000_000


def proposal(action, target="", **fields):
    return {"action": action, "member_id": target, "rank": "", "role": "", "region": "",
            "reason": "The next release needs a reproducible client comparison.", **fields}


def decide(db, actor, change, now=NOW):
    who = store.member(db, actor)
    context, _, _ = brain.prepare(db, who, {}, now)
    runtime._decision(db, now, who, change, context)


def visible(db, actor):
    who = store.member(db, actor)
    return knowledge.search(db, "", sector=who["sector"], member_id=actor, group_ids=store.ancestors(db, who))


class ManagementTests(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
            self.enterContext(patch(target, side_effect=AssertionError("offline test")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "organization.sqlite"
        self.swarm = SimpleNamespace(db_path=self.path, model_provider="codex", catalog={},
                                     models={"worker": "local-a", "analyst": "local-b", "lead": "local-c"})
        store.init(self.path, NOW - 30)
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")

    def turn(self, actor, now, change=None, during=None, *, messages=None):
        # Exercise the real scheduler, mailbox, context, decision and receipt path.
        # Only the inference response is scripted. No direct writes to activity counters.
        with store.database(self.path, write=True) as db:
            store.event(db, now, "owner", "message", "Review the client comparison",
                        "Which inputs do we still need?", peer=actor, notify=True)

        def respond(kind, model, context, schema, instructions, *, before_send, **kwargs):
            self.assertEqual(context["you"]["id"], actor)
            before_send()
            if during:
                during()
            result = {"title": "Client comparison inputs", "report": "We still need both client versions.",
                      "focus": "Request the two build identifiers.", "outlook": "I prefer smaller comparisons.",
                      "memory": "Save the client versions with each run.", "signal": "waiting",
                      "revisit_minutes": 60, "messages": messages or [], "read": "", "reference": "",
                      "deliverable": {"kind": "", "title": "", "body": "", "code": "", "fixture": "", "revision_of": 0}}
            result["project"] = dict(action="", id=0, title="", body="", status="", lead_id="")
            if context["you"]["rank"] != "staff":
                result.update(team_lesson="", management=change or proposal(""))
            return result, (17, 9)

        with patch.object(runtime.codex_runner, "request", side_effect=respond) as request:
            self.assertTrue(runtime.process_one(self.swarm, clock=lambda: now))
            request.assert_called_once()

    def test_managers_can_expand_their_own_teams_without_creating_activity(self):
        with store.database(self.path, write=True) as db:
            for leader in ("coordinator", "community"):
                decide(db, leader, proposal("hire", rank="manager", role="Language research manager"))
                manager = db.execute("""SELECT peer_id FROM org_events WHERE kind='hire' AND member_id=?
                                        ORDER BY id DESC LIMIT 1""", (leader,)).fetchone()[0]
                self.assertEqual(store.member(db, manager)["parent_id"], leader)
                for focus in ("Hindi", "Spanish", "French", "Swahili", "Bengali", "Italian",
                              "Portuguese", "Turkish", "Japanese", "Arabic", "Korean"):
                    decide(db, manager, proposal("hire", rank="staff", role="Localization analyst", region=focus))
                reports = list(db.execute("SELECT * FROM org_members WHERE parent_id=?", (manager,)))
                self.assertEqual(len(reports), 11)
                self.assertEqual({r["sector"] for r in reports}, {store.member(db, manager)["sector"]})
                self.assertTrue(any(n["source"] == "Hiring decision" for n in visible(db, reports[0]["id"])))
            self.assertGreater(db.execute("SELECT count(*) FROM org_members WHERE active").fetchone()[0], 64)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_work").fetchone()[0], 0)
            self.assertFalse(db.execute("SELECT 1 FROM org_minds WHERE last_at IS NOT NULL OR turns>0").fetchone())

    def test_a_manager_can_delegate_staffing_to_a_new_manager_on_the_next_turn(self):
        self.turn("engineering-team", NOW, proposal("hire", rank="manager", role="Compatibility manager"))
        with store.database(self.path) as db:
            manager = db.execute("SELECT id FROM org_members WHERE role='Compatibility manager'").fetchone()[0]
            self.assertEqual(store.member(db, manager)["turns"], 0)
        self.turn(manager, NOW + 10, proposal("hire", rank="staff", role="Client comparison engineer"))
        with store.database(self.path) as db:
            report = db.execute("SELECT id FROM org_members WHERE parent_id=?", (manager,)).fetchone()[0]
            self.assertEqual(store.member(db, report)["role"], "Client comparison engineer")
            self.assertEqual(store.member(db, report)["turns"], 0)
            self.assertEqual(store.member(db, manager)["turns"], 1)

    def test_duplicate_roles_compare_the_saved_spelling_and_inherited_region(self):
        with store.database(self.path, write=True) as db:
            for role, region in (("RPC engineer", ""), ("RPC   engineer", "Global"),
                                 ("ＲＰＣ Engineer", " global "), ("rpc ENGINEER", " ")):
                with self.subTest(role=role, region=region), self.assertRaises(ValueError):
                    decide(db, "engineering-team", proposal("hire", rank="staff", role=role, region=region))
            decide(db, "engineering-team", proposal("hire", rank="staff", role="RPC engineer", region="Europe"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE kind='hire'").fetchone()[0], 1)

    def test_owner_controls_staffing_while_managers_can_still_coach_direct_reports(self):
        with store.database(self.path, write=True) as db:
            with self.assertRaises(ValueError):
                decide(db, "rpc", proposal("hire", rank="staff", role="API analyst"))
            with self.assertRaises(ValueError):
                decide(db, "engineering", proposal("coach", "rpc"))
            db.execute("UPDATE org_control SET staffing=0")
            with self.assertRaises(ValueError):
                decide(db, "engineering-team", proposal("hire", rank="staff", role="API analyst"))
            decide(db, "engineering-team", proposal("coach", "rpc"))
            decide(db, "engineering-team", proposal("recognize", "operations"))
            feedback = db.execute("SELECT kind,peer_id FROM org_events WHERE unread ORDER BY id").fetchall()
            self.assertEqual([tuple(row) for row in feedback], [("coach", "rpc"), ("recognize", "operations")])
            new = store.hire(db, NOW, store.member(db, "engineering-team"), "staff", role="API analyst", owner=True)
            self.assertEqual(store.member(db, new)["turns"], 0)
            self.assertEqual(db.execute("SELECT member_id FROM org_events WHERE peer_id=?", (new,)).fetchone()[0],
                             "owner")

    def test_exit_requires_direct_oversight_a_read_check_in_and_a_day_to_respond(self):
        self.turn("engineering-team", NOW, proposal("coach", "rpc"))
        self.turn("rpc", NOW + 30, messages=[dict(to="engineering-team",subject="Check-in",
                                                  body="I need help with the comparison.")])
        self.turn("engineering-team", NOW + 40)
        with store.database(self.path, write=True) as db:
            manager = store.member(db, "engineering-team")
            self.assertEqual(manager["review_at"], NOW + runtime.REVIEW)
            self.assertEqual(store.member(db, "rpc")["last_at"], NOW + 30)
            decide(db, "engineering-team", proposal("coach", "operations"), NOW + 60)
            with self.assertRaises(ValueError):
                decide(db, "engineering-team", proposal("replace", "rpc"), NOW + store.DAY - 1)
            with self.assertRaises(ValueError):
                decide(db, "engineering-team", proposal("retire", "operations"), NOW + store.DAY + 60)
            with self.assertRaises(ValueError):
                decide(db, "engineering", proposal("retire", "rpc"), NOW + store.DAY + 60)
            decide(db, "engineering-team", proposal("retire", "rpc"), NOW + store.DAY + 60)
            self.assertFalse(store.member(db, "rpc", active=False)["active"])
            self.assertTrue(store.member(db, "operations")["active"])

    def test_owner_review_requests_feedback_without_waiving_coaching(self):
        with store.database(self.path, write=True) as db:
            name = store.member(db, "rpc")["name"]
            for sender, kind in (("operations", "review"), ("owner", "message")):
                store.event(db, NOW, sender, kind, "Review " + name, peer="engineering-team", notify=True)
            with self.assertRaises(ValueError):
                decide(db, "engineering-team", proposal("replace", "rpc"))
            review = {"request_id": "review-rpc", "version": store.settings(db)["version"], "member_id": "rpc",
                      "action": "review", "body": "Please review the RPC role before the next release."}
        receipt = organization.act(self.swarm, review, now=NOW + 1)
        with store.database(self.path, write=True) as db:
            with self.assertRaises(ValueError):
                decide(db, "engineering-team", proposal("replace", "operations"), NOW + 2)
        self.turn("engineering-team", NOW + 10, proposal("replace", "rpc"))
        self.assertEqual(organization.act(self.swarm, review, now=NOW + 20), receipt)
        with store.database(self.path) as db:
            reviews = db.execute("SELECT id FROM org_events WHERE kind='review' AND member_id='owner'").fetchall()
            self.assertEqual([r["id"] for r in reviews], [receipt["event_id"]])
            self.assertTrue(store.member(db, "rpc")["active"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE kind='returned'").fetchone()[0],1)

    def test_successor_gets_only_current_group_memories_and_no_personal_history(self):
        self.turn("protocol", NOW)
        with store.database(self.path, write=True) as db:
            manager = store.member(db, "protocol")
            store.remember(db, NOW + 1, "owner", "team", manager, "core", "Protocol scope",
                           "Label simulations explicitly.", "Owner review")
            store.remember(db, NOW + 2, "protocol", "team", manager, "lesson", "Current method",
                           "Check both client versions.", "Team review")
            retired = store.remember(db, NOW + 3, "protocol", "team", manager, "lesson", "Old method",
                                     "Discard this approach.", "Team review")
            knowledge.withdraw(db, retired, now=NOW + 4)
            successor = store.retire(db, NOW + 5, manager, "Change team leadership.", True, owner=True)
        store.init(self.path, NOW + 10)
        with store.database(self.path) as db:
            new = store.member(db, successor)
            self.assertEqual((new["focus"], new["outlook"], new["turns"], new["last_at"]), ("", "", 0, None))
            self.assertEqual(store.member(db, "auxpow")["parent_id"], successor)
            expected = {"Protocol scope": "owner", "Current method": "protocol"}
            for actor in (successor, "auxpow"):
                notes = [n for n in visible(db, actor) if n["group_id"] == successor]
                self.assertCountEqual((n["title"] for n in notes), expected)
                for note in notes:
                    author = db.execute("SELECT author FROM org_authors WHERE note_id=?", (note["id"],)).fetchone()[0]
                    self.assertEqual(author, expected[note["title"]])
                self.assertFalse(any(n["member_id"] == "protocol" for n in visible(db, actor)))
            self.assertFalse(any(n["group_id"] == successor for n in visible(db, "rpc")))
            personal = knowledge.search(db, "", sector="engineering", member_id="protocol", member_only=True)
            self.assertEqual([n["body"] for n in personal], ["Save the client versions with each run."])
            self.assertFalse(knowledge.search(db, "", sector="engineering", group_ids=["protocol"], only_scope="team"))

    def test_owner_retirement_in_flight_discards_output_and_preserves_usage(self):
        def exit_during_turn():
            with store.database(self.path, write=True) as db:
                store.retire(db, NOW, store.member(db, "rpc"), "Merge the work.", False, owner=True)

        self.turn("rpc", NOW, during=exit_during_turn)
        with store.database(self.path) as db:
            retired = store.member(db, "rpc", active=False)
            self.assertEqual((retired["active"], retired["turns"], retired["last_at"]), (0, 0, None))
            turn = db.execute("SELECT status,input_tokens,output_tokens,charged FROM org_turns").fetchone()
            self.assertEqual(tuple(turn), ("interrupted", 17, 9, 1))
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE peer_id='rpc' AND unread").fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE member_id='rpc'").fetchone()[0], 0)
            self.assertFalse(knowledge.search(db, "", sector="engineering", member_id="rpc", member_only=True))

    def test_merged_team_keeps_one_editable_note_without_exposing_it_to_siblings(self):
        with store.database(self.path, write=True) as db:
            manager = store.member(db, "protocol")
            branch = store.hire(db, NOW, manager, "manager")
            child = store.hire(db, NOW, store.member(db, branch), "staff")
            note = store.remember(db, NOW, "protocol", "team", manager, "lesson",
                                  "Fixture method", "Original calibration.", "Team review")
            store.remember(db, NOW, "owner", "personal", manager, "core",
                           "Private journal", "Personal observations.", "Diary")
            self.assertIsNone(store.retire(db, NOW + 1, manager, "Merge teams.", False, owner=True))
            new_peer = store.hire(db, NOW + 2, store.member(db, "engineering"), "staff")
        store.init(self.path, NOW + 3)
        with store.database(self.path, write=True) as db:
            readers = ("engineering", "auxpow", branch, child)
            outsiders = ("engineering-team", "rpc", new_peer, "marketing", "coordinator")
            for actor in (*readers, *outsiders):
                context, _, _ = brain.prepare(db, store.member(db, actor), {}, NOW + 3)
                self.assertEqual("Original calibration." in str(context["memory"]), actor in readers)
                self.assertNotIn("Personal observations.", str(context["memory"]))
            self.assertEqual([m["id"] for m in knowledge.search(db, "calibration")], [note])
            updated = knowledge.supersede(db, note, title="Fixture method", body="Updated calibration.",
                                           source="Corrected reference", now=NOW + 4)
            for actor in (*readers, *outsiders):
                ids = {m["id"] for m in visible(db, actor)}
                self.assertNotIn(note, ids)
                self.assertEqual(updated in ids, actor in readers)
        item, = organization.read(self.swarm, "notes", {"q": "calibration"}, now=NOW + 5)["items"]
        self.assertEqual(item["author"], manager["name"])
        with store.database(self.path, write=True) as db:
            knowledge.withdraw(db, updated, now=NOW + 6)
            for actor in readers:
                self.assertNotIn(updated, {m["id"] for m in visible(db, actor)})

    def test_successive_mergers_keep_custody_separate_from_branch_access(self):
        with store.database(self.path, write=True) as db:
            def hire(parent, rank):
                return store.hire(db, NOW, store.member(db, parent), rank)

            def retire(key, replace=False):
                return store.retire(db, NOW + 1, store.member(db, key), "Reorganize.", replace, owner=True)

            middle = hire("protocol", "manager")
            inner = hire(middle, "manager")
            worker = hire(inner, "staff")
            peer = hire(middle, "staff")
            notes = [store.remember(db, NOW, "owner", "team", store.member(db, key), "core",
                                    "Branch guidance", "Review samples.", "Fixture")
                     for key in ("protocol", middle, inner)]
            retire(inner)
            retire("protocol")
            # The middle manager holds the inner group's notes, but cannot
            # pass its private branch's guidance to the other reports.
            retire(middle)
            lead = retire("engineering", True)
            successor = retire(worker, True)
            for actor, expected in ((lead, notes), (successor, notes), (peer, notes[:2]),
                                    ("auxpow", notes[:1]), ("rpc", [])):
                found = {m["id"] for m in visible(db, actor)}
                self.assertEqual(found.intersection(notes), set(expected), actor)

    def test_exit_notices_are_attributed_to_studio_without_inventing_peer_handoffs(self):
        with store.database(self.path, write=True) as db:
            store.retire(db, NOW, store.member(db, "rpc"), "Combine the work.", False, owner=True)
            successor = store.retire(db, NOW + 1, store.member(db, "marketing"), "Change lead.", True, owner=True)
        state = organization.read(self.swarm, now=NOW + 2)
        notices = [e for e in state["activity"] if e["kind"] == "succession" and e["unread"]]
        self.assertCountEqual([e["peer_id"] for e in notices], ["engineering-team", successor])
        self.assertTrue(all(e["member_id"] == "studio" and e["name"] == "Studio" for e in notices))
        self.assertEqual(state["metrics"]["exits"], 2)
        for metric in ("handoffs", "turns", "work", "active"):
            self.assertEqual(state["metrics"][metric], 0)

    def test_an_unrelated_turn_does_not_count_as_a_reply_to_coaching(self):
        self.turn("engineering-team", NOW, proposal("coach","rpc"))
        self.turn("rpc", NOW+30)
        with store.database(self.path, write=True) as db:
            with self.assertRaisesRegex(ValueError,"check-in"):
                decide(db,"engineering-team",proposal("retire","rpc"),NOW+store.DAY+60)

    def test_invalid_management_proposal_replaces_the_manager_report(self):
        self.turn("engineering-team", NOW, proposal("retire", "rpc"))
        with store.database(self.path) as db:
            self.assertTrue(store.member(db, "rpc")["active"])
            manager = store.member(db, "engineering-team")
            self.assertEqual(manager["turns"], 1)
            kinds = [r[0] for r in db.execute("SELECT kind FROM org_events WHERE member_id=? ORDER BY id",
                                               (manager["id"],))]
            self.assertEqual(kinds, ["waiting", "returned"])
            reply=db.execute("SELECT body FROM org_events WHERE id IN (SELECT report FROM org_chat_answers)").fetchone()
            self.assertIn("team is unchanged",reply[0])
            self.assertIn("check-in",reply[0])
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE source='Personal reflection'").fetchone())
            self.assertEqual(db.execute("SELECT status FROM org_turns").fetchone()[0], "completed")
