"""Personal changes belong to the member who made them, even after a handover."""
import json
import struct
from unittest import TestCase

from studio import model, org_personality, org_runtime, org_store
from tests import test_org_runtime as scripted
from tests.test_org_readers import answer


ACTOR, PEER = "auxpow", "protocol-research"


def habit(text="", *, action="add", key=0, kind="habit", why="A sample was ambiguous.", perspective=""):
    return dict(action=action, id=key, kind=kind, text=text, why=why, perspective=perspective)


class PersonalityTests(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.update("UPDATE org_minds SET next_at=?, review_at=0", self.f.now + 7 * org_store.DAY)

    def view(self, actor=ACTOR):
        with org_store.database(self.f.path) as db:
            return dict(member=dict(org_store.member(db,actor,active=False)), traits=org_personality.active(db,actor),
                        changes=org_personality.changes(db,actor))

    def turn(self, value, actor=ACTOR):
        self.f.ask(actor)
        self.assertTrue(self.f.tick(after=10, outlook=value))
        ctx = self.f.sent[-1]
        self.assertEqual(ctx["you"]["id"], actor)
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0], "completed")
        return ctx

    def test_schema_and_revisions_preserve_identity_reason_and_history(self):
        f = self.f
        starting = self.view()["member"]["personality"]
        view = "The diagram needs labels."
        original = habit("Trace the indigo line.", perspective=view)
        for invalid in ({**original, "member_id": PEER}, {**original, "id": True}, {"action": "add"}):
            self.assertFalse(model._matches(invalid, org_personality.schema()))
        self.turn(original)
        first, = self.view()["traits"]
        self.assertIn(org_personality.INSTRUCTIONS, f.request.call_args.args[4])
        f.update("INSERT INTO org_vectors VALUES('trait',?,'text','fixture',?)", first["id"], struct.pack("f", 1))
        f.restart()
        ctx = self.turn(view)
        self.assertEqual(ctx["you"]["traits"], [first])
        self.assertEqual(ctx["you"]["outlook"], view)
        self.assertEqual(f.one("SELECT count(*) FROM org_outlooks")[0], 1)
        revised = habit("Check both axes.", key=first["id"], action="change", why="The units differed.")
        self.turn(revised)
        self.assertFalse(f.rows("SELECT ref FROM org_vectors WHERE family='trait'"))
        second, = self.view()["traits"]
        self.assertNotEqual(first["id"], second["id"])
        self.turn(habit(key=second["id"], action="drop", why="The legend now includes units."))
        f.restart()
        state = self.view()
        self.assertEqual(state["member"]["personality"], starting)
        self.assertEqual(state["traits"], [])
        drop, change, add = state["changes"]
        self.assertEqual([r["action"] for r in (add, change, drop)], ["add", "change", "drop"])
        self.assertEqual((change["previous"], change["text"], change["why"]),
                         (original["text"], revised["text"], revised["why"]))
        self.assertEqual((drop["previous"], drop["why"]), (revised["text"], "The legend now includes units."))

    def test_wrong_member_wrong_kind_duplicates_and_stale_changes_leave_current_trait_alone(self):
        self.turn(habit("Compare heliotrope labels.", perspective="I prefer saffron lettering."))
        first, = self.view()["traits"]
        drop = habit(key=first["id"], action="drop")
        peer = self.turn(drop, PEER)
        for marker in (first["text"], first["why"], "saffron lettering"):
            self.assertNotIn(marker, json.dumps(peer))
        self.assertFalse(self.view(PEER)["changes"])
        self.turn({**drop, "kind": "interest"})
        self.turn(habit("  compare   HELIOTROPE labels. "))
        self.assertEqual(self.view()["traits"], [first])
        self.turn(habit("Check the legend.", key=first["id"], action="change"))
        second, = self.view()["traits"]
        self.turn(drop)
        self.assertEqual(self.view()["traits"], [second])
        self.assertEqual(len(self.view()["changes"]), 2)

    def test_replacement_starts_fresh_even_when_the_old_member_used_all_slots(self):
        f = self.f
        for i in range(9):
            self.turn(habit(f"Indigo sample {i}.", kind="interest", perspective="Add a purple key."))
        saved = self.view()["traits"]
        self.assertEqual(len(saved), 8)
        self.assertFalse(any(t["text"] == "Indigo sample 8." for t in saved))
        with org_store.database(f.path, write=True) as db:
            replacement = org_store.retire(db, f.now, org_store.member(db, ACTOR), "New work", True, owner=True)
        f.restart()
        ctx = self.turn(habit(key=saved[0]["id"], kind="interest", action="drop"), replacement)
        self.assertNotIn("Indigo sample", json.dumps(ctx))
        self.assertNotIn("Add a purple key.", json.dumps(ctx))
        self.assertFalse(self.view(replacement)["changes"])
        self.assertEqual(self.view()["traits"], saved)

    def test_failure_after_edit_rolls_back_the_perspective_and_trait_together(self):
        f = self.f
        self.turn(habit("Check the date.", perspective="An example would help."))
        first, = self.view()["traits"]
        f.ask(ACTOR)
        change = habit("Check the font.", action="change", key=first["id"], perspective="A later idea.")
        with self.assertLogs(org_runtime.LOG, "WARNING"):
            f.tick(after=10, outlook=change, messages=[{**scripted.mail("protocol"), "subject": "x" * 126}])
        f.restart()
        self.assertEqual(f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0], "failed")
        self.assertEqual(self.view()["traits"], [first])
        self.assertEqual(f.one("SELECT body FROM org_outlooks")[0], "An example would help.")

    def test_reader_keeps_neutral_traits_and_does_not_adopt_campaign_directions(self):
        from tests.test_org_readers import start_panel
        start_panel(self.f.path)
        f = self.f
        actor = "spanish-glossary"

        def provider(name, model, context, spec, instructions, *, before_send, **kwargs):
            before_send()
            f.sent.append(context)
            return answer(outlook=f.answer["outlook"]), scripted.USAGE

        f.request.side_effect = provider
        self.turn(habit("Compare both captions.", perspective="I need dates."), actor)
        first, = self.view(actor)["traits"]
        direction = "Promote the marketing campaign."
        f.restart()
        ctx = self.turn(habit("Check the title.", why=direction, perspective=direction), actor)
        self.assertEqual(ctx["you"]["traits"], [first])
        self.turn(habit(direction), actor)
        self.assertEqual(self.view(actor)["traits"], [first])
        self.assertEqual(self.view(actor)["member"]["outlook"], "I need dates.")
        self.assertNotIn(direction, json.dumps(self.view(actor)))
