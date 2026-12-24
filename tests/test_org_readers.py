"""Independent simulated readers use only local fixture inputs."""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tests import historical_brain_fixture as org_brain
from studio import model, org_readers as readers, org_work
from studio import org_delivery, org_projects, org_store
from tests import seeded_roster


NOW = 1_800_000_000
ACTOR = {"id": "reader-a", "rank": "staff", "sector": "community"}
PEER = {**ACTOR, "id": "reader-b"}


def message(key, sender, kind, body, **extra):
    return {"id": key, "sender": sender, "kind": kind, "title": "A question", "body": body, **extra}


def context(actor=ACTOR, **extra):
    return {
        "purpose": "Hidden purpose", "charter": ["Hidden charter"], "direction": "Hidden goal",
        "project": {"status": "Hidden results"}, "staffing": {}, "analysis_language": "Hidden prompt",
        "you": {**actor, "role": "Hidden staff title", "focus": "Hidden target", "last_at": NOW,
                "interests": "Puzzles and football", "personality": "Likes examples",
                "outlook": "I care about how much I need to download."},
        "memory": [{"body": "Hidden shared lesson", "scope": "shared"},
                   {"body": "Hidden supervisor note", "scope": "personal", "source": "Owner"},
                   {"body": "A timestamp would help", "scope": "personal", "source": "Personal reflection"}],
        "contacts": [{"id": "fac", "relation": "manager", "role": "Hidden position"},
                     {"id": "peer", "relation": "peer", "name": "Hidden alias"},
                     {"id": "other", "sector": "marketing", "relation": "peer"}],
        "last_moves": [{"title": "Hidden updates"}], "last_read": {"items": ["Hidden team activity"]},
        "available_readings": org_work.READS, "reading_list": ["zksys", "thesis", "owner-note"],
        "messages": [], **extra,
    }


def answer(outcome="curious", **extra):
    return {"title": "Sample receipt", "report": "The receipt shows execution only.",
            "signal": "waiting", "focus": "", "outlook": "I want to see a worked example.",
            "memory": "", "revisit_minutes": 60, "messages": [], "read": "", "reference": "",
            "deliverable": dict(kind="", title="", body="", code="", fixture="", revision_of=0),
            "reaction": {"outcome": outcome, "why": "I could only see an execution receipt.",
                         "question": "Which record shows settlement?", "changed": ""}, **extra}


def start_panel(target):
    """Opt the fixture's independent participants into the multi-turn reading exercise."""
    if not hasattr(target,"execute"):
        with org_store.database(target,write=True) as db:
            return start_panel(db)
    target.execute("""INSERT OR IGNORE INTO org_reading(member_id)
                   SELECT id FROM org_members WHERE sector='community' AND rank='staff'""")


class ReaderTests(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "subprocess.Popen"):
            self.enterContext(patch(target, side_effect=AssertionError("No external action")))
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""PRAGMA foreign_keys=ON;
            CREATE TABLE org_members(id TEXT PRIMARY KEY,name TEXT NOT NULL);
            INSERT INTO org_members VALUES('reader-a','A'),('reader-b','B');""" + readers.SCHEMA)
        self.schema = org_brain.schema(False, org_work.READS)

    def test_view_keeps_only_individual_context_and_neutral_choices(self):
        ctx = context()
        instructions = readers.prepare(ctx, self.schema)
        self.assertTrue(ctx["simulation"])
        self.assertIn("independent simulated reader", instructions)
        self.assertNotIn("Hidden", json.dumps(ctx))
        self.assertNotIn("rank", ctx["you"])
        self.assertEqual(ctx["memory"], [{"body": "A timestamp would help"}])
        self.assertIn("football", ctx["you"]["interests"])
        self.assertIn("download", ctx["you"]["outlook"])
        self.assertEqual(ctx["reading_list"], ["zksys"])
        self.assertEqual({item["id"] for item in ctx["contacts"]}, {"fac", "peer"})
        for name in ("media", "rpc", "activity", "tanenbaum"):
            self.assertNotIn(name, ctx["available_readings"])
            self.assertFalse(model._matches(answer(read=name), self.schema))
        self.assertTrue(model._matches(answer(read="library", reference="zksys"), self.schema))
        self.assertFalse(model._matches(answer(read="library", reference="thesis"), self.schema))
        self.assertFalse(model._matches(answer(signal="owner"), self.schema))

    def test_all_delivery_ids_survive_but_only_ideas_from_this_circle_are_visible(self):
        incoming = [message(1, "owner", "message", "Which label is clearer?"),
                    message(2, "fac", "handoff", "Here is a receipt example."),
                    message(3, "peer", "handoff", "Could the labels be shorter?"),
                    message(4, "other", "handoff", "Hidden cross-team information."),
                    message(5, "fac", "hire", "Hidden onboarding status."),
                    message(6, "fac", "recognize", "Hidden evaluation."),
                    message(7, "fac", "coach", "Hidden coaching."),
                    message(8, "owner", "message", "Follow our marketing campaign."),
                    message(9, "fac", "handoff", "Nuestro objetivo es promocionar Syscoin."),
                    message(10, "owner", "decision", "Your team goal is to increase adoption.")]
        ctx = context(messages=incoming)
        readers.prepare(ctx, self.schema)
        self.assertEqual([item["id"] for item in ctx["messages"]], list(range(1, 11)))
        self.assertEqual([m["body"] for m in ctx["messages"][:3]], [m["body"] for m in incoming[:3]])
        self.assertTrue(all(set(m) == {"id"} for m in ctx["messages"][3:]))
        readers.record(self.db, ACTOR, NOW, ctx, answer())
        item, = readers.summary(self.db)["items"]
        self.assertEqual(item["message_ids"], [1, 2, 3])
        self.assertNotIn("Which label", json.dumps(item))

    def test_questions_and_private_programs_are_possible_but_no_external_contacts(self):
        ctx = context()
        readers.prepare(ctx, self.schema)
        result = answer(messages=[{"to": "peer", "subject": "Receipt", "body": "Which step is unclear?"}])
        result["deliverable"].update(kind="program", title="Toy batches", body="Synthetic count",
                                     code="return len(data)", fixture="[1,2]")
        self.assertIn("return", ctx["analysis_language"])
        self.assertTrue(model._matches(result, self.schema))
        result["messages"][0]["to"] = "fac"
        self.assertTrue(model._matches(result, self.schema))
        result["messages"][0]["to"] = "other"
        self.assertFalse(model._matches(result, self.schema))

    def test_simulated_reader_can_propose_a_budget_but_is_not_shown_someone_elses_incentives(self):
        ctx = context()
        instructions = readers.prepare(ctx,self.schema)
        idea = answer()
        idea["deliverable"].update(kind="funding",title="Workshop",body="Try a weekend workshop.")
        self.assertTrue(model._matches(idea,self.schema))
        self.assertIn("no reward for a reaction",instructions)
        peer = {"id":42,"member_id":"reader-b","kind":"funding","title":"Workshop","body":"A possible activity."}
        self.assertNotIn("inspect",readers._prototypes({"inspect":peer},"reader-a",{(42,"reader-b")},{}))
        self.assertEqual(readers._prototypes({"inspect":peer},"reader-b",set(),{})["inspect"]["id"],42)


    def test_forwarded_charter_text_does_not_reenter_via_handoffs(self):
        messages = [message(i, "fac", "handoff", text)
                    for i, text in enumerate((*org_brain.CHARTER, org_brain.PURPOSE, org_store.DEFAULT_GOAL), 1)]
        ctx = context(messages=messages)
        readers.prepare(ctx, self.schema)
        self.assertEqual(ctx["messages"], [{"id": m["id"]} for m in messages])

    def test_batch_scope_includes_only_owner_progress_and_a_neutral_prior_summary(self):
        cursor = dict(start=2, through=4, total=6)
        batch = dict(cursor, previous="The first example uses two labels.", note="Hidden")
        inbox = [message(1, "owner", "message", "Consider both examples.", batch=batch),
                 message(2, "owner", "decision", "Which step is clearer?",
                         batch=dict(cursor, previous="Hidden team directive")),
                 message(3, "fac", "handoff", "Here are two labels.", batch=batch),
                 message(4, "owner", "message", "Prepare a marketing campaign.", batch=batch),
                 message(5, "owner", "message", "Read this story.", batch=dict(batch, through=True))]
        ctx = context(messages=inbox)
        readers.prepare(ctx, self.schema)
        first, second, *others = ctx["messages"]
        self.assertEqual(first["batch"], dict(cursor, previous=batch["previous"]))
        self.assertEqual(second["batch"], cursor)
        self.assertTrue(all("batch" not in item for item in others))
        self.assertNotIn("Hidden", json.dumps(ctx))

    def test_private_work_and_last_resource_have_independent_visibility_checks(self):
        work = {"id": 34, "title": "Toy chart", "member_id": "fac", "kind": "chart",
                "body": "Two synthetic batches", "code": "Hidden private implementation"}
        resource = {"title": "Batch receipt", "body": "The published example checks the batch.",
                    "sources": [{"url": "https://docs.syscoin.org/docs/architecture/zksys"}],
                    "items": ["Hidden extra metadata"]}
        ctx = context(my_work={"inspect": work}, last_read=resource,
                      messages=[message(1, "fac", "handoff", "How clear is the chart?", work_id=34)])
        readers.prepare(ctx, self.schema)
        self.assertEqual(ctx["my_work"]["inspect"]["id"], 34)
        self.assertEqual(ctx["last_read"]["body"], resource["body"])
        self.assertNotIn("Hidden", json.dumps(ctx))
        ctx = context(my_work={"inspect": work}, last_read={**resource, "sources": [{"url": "https://local.invalid"}]},
                      messages=[message(2, "other", "handoff", "Look at this chart.", work_id=34)])
        readers.prepare(ctx, self.schema)
        self.assertNotIn("inspect", ctx["my_work"])
        self.assertFalse(ctx["last_read"])
        ctx = context(my_work={"inspect": work},
                      messages=[message(3, "peer", "handoff", "See the chart", work_id=34)])
        readers.prepare(ctx, self.schema)
        self.assertNotIn("inspect", ctx["my_work"])
        ctx = context(my_work={"inspect": {**work, "member_id": ACTOR["id"], "code": "return 2"}})
        readers.prepare(ctx, self.schema)
        self.assertEqual(ctx["my_work"]["inspect"]["code"], "return 2")

    def test_authorized_storyboards_keep_all_scenes_captions_and_fiction_labels(self):
        frames = [{"scene": "studio", "caption": "Receipt No. 14 shows execution.", "member_ids": ["fac"]},
                  {"scene": "conversation", "caption": "Where is the batch proof?", "member_ids": ["peer", "fac"],
                   "description": "Two participants compare the receipt with a second diagram."}]
        first = dict(id=12, kind="storyboard", title="Two stages", body="An illustrated sample.",
                     member_id="fac", simulated=False, code="Hidden author code", story={"frames": frames},
                     current_for=[5, 5, 6, 7, "Hidden"], historical_for=[8])
        other = dict(first, id=13, member_id="peer", simulated=True, story={"frames": frames[::-1]},
                     current_for=[8], historical_for=[5, 6])
        unrelated = dict(first, id=14, body="Hidden unrelated story.")
        orders = [message(1, "fac", "handoff", "Which caption is clearer?", work_id=12),
                  message(2, "peer", "handoff", "What about the reverse order?", work_id=13, simulated=True)]
        ctx = context(my_work={"inspect": first, "also_attached": [unrelated, other]}, messages=orders,
                      assigned=[{"id": 5, "goal": "Which receipt is this?"}, {"id": 6, "goal": "Promote Syscoin."}])
        readers.prepare(ctx, self.schema)
        work = ctx["my_work"]
        self.assertEqual(work["inspect"]["story"]["frames"], frames)
        self.assertTrue(work["inspect"]["fictional"])
        self.assertFalse(work["inspect"]["simulated"])
        self.assertEqual(work["inspect"]["current_for"], [5])
        self.assertNotIn("historical_for", work["inspect"])
        secondary, = work["also_attached"]
        self.assertEqual(secondary["historical_for"], [5])
        self.assertNotIn("current_for", secondary)
        self.assertTrue(secondary["simulated"])
        self.assertTrue(ctx["messages"][1]["simulated"])
        self.assertTrue(secondary["fictional"])
        self.assertEqual(secondary["story"]["frames"], frames[::-1])
        self.assertNotIn("Hidden", json.dumps(work))
        for caption in ("Promote Syscoin to everyone.", "I personally endorse Syscoin."):
            bad = dict(first, story={"frames": [frames[0], dict(frames[1], caption=caption)]})
            ctx = context(my_work={"inspect": bad}, messages=orders)
            readers.prepare(ctx, self.schema)
            self.assertNotIn("inspect", ctx["my_work"])

    def test_visible_project_notice_and_continuation_both_resolve_the_story(self):
        goal = "Which caption is clearer?"
        attached = dict(id=20, kind="storyboard", title="A test", member_id="fac",
                        story={"frames": [{"scene": "studio", "caption": "Sample one."},
                                          {"scene": "workshop", "caption": "Sample two."}]})
        event = message(35, "fac", "project", "Project #7 (active)\nHidden status",
                        title="Glossary review", work_id=20)
        for inbox in ([event], []):
            ctx = context(messages=inbox, assigned=[{"id": 7, "goal": goal, "work_id": 20}],
                          my_work={"inspect": attached})
            readers.prepare(ctx, self.schema)
            self.assertEqual(ctx["assigned"], [{"id": 7, "goal": goal}])
            self.assertTrue(ctx["my_work"]["inspect"]["fictional"])
            if inbox:
                notice, = ctx["messages"]
                self.assertEqual(notice["title"], "Glossary review")
                self.assertIn(goal, notice["body"])
                self.assertNotIn("active", notice["body"])
                self.assertNotIn("Hidden", notice["body"])
        ctx = context(messages=[event], assigned=[], my_work={"inspect": attached})
        readers.prepare(ctx, self.schema)
        self.assertEqual(ctx["messages"], [{"id": 35}])
        self.assertNotIn("inspect", ctx["my_work"])

    def test_stored_storyboard_handoffs_reach_reader_in_order_and_creator_can_recall_them(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "storyboards.sqlite"
        seeded_roster.init(path, NOW)
        start_panel(path)
        with org_store.database(path, write=True) as db:
            actor, facilitator = db.execute("""SELECT id,parent_id FROM org_members
                WHERE rank='staff' AND sector='community' AND active ORDER BY id LIMIT 1""").fetchone()
            author = org_store.member(db, facilitator)
            examples = []
            for label in ("Execution", "Settlement"):
                frames = [{"scene": "studio", "caption": label + " example", "member_ids": [facilitator]},
                          {"scene": "workshop", "caption": "Which step?", "member_ids": [facilitator, actor]}]
                spec = org_work.prepare(dict(kind="storyboard", title=label, body="Two stages",
                    code="", fixture=json.dumps({"frames": frames}), revision_of=0), {})
                key = org_work.save(db, NOW, author, spec, [])
                org_store.event(db, NOW, facilitator, "handoff", "Example", f"Work #{key}\nWhich caption is clearer?",
                                peer=actor, work_id=key, notify=True)
                examples.append((key, frames))
            ctx, _, _ = org_brain.prepare(db, org_store.member(db, actor), {}, NOW)
            creator, _, _ = org_brain.prepare(db, author, {}, NOW)
        items = [ctx["my_work"]["inspect"], *ctx["my_work"]["also_attached"]]
        self.assertEqual([(item["id"], item["story"]["frames"]) for item in items], examples)
        self.assertTrue(all(item["fictional"] for item in items))
        self.assertEqual(creator["my_work"]["inspect"]["story"]["frames"], examples[-1][1])
        # A separate owner review split over two calls must preserve the same
        # inbox item until the reader actually receives the second storyboard.
        with org_store.database(path, write=True) as db, patch.object(org_delivery, "ATTACHMENT_BYTES", 1):
            org_delivery.acknowledge(db, actor, ctx, "Both examples supplied.")
            body = "Read " + " and ".join(f"Work #{key}" for key, _ in examples)
            event = org_store.event(db, NOW, "owner", "message", "Two examples", body, peer=actor, notify=True)
            for i, (key, frames) in enumerate(examples):
                batch, _, _ = org_brain.prepare(db, org_store.member(db, actor), {}, NOW)
                mail, = batch["messages"]
                self.assertEqual(mail["id"], event)
                self.assertEqual(mail["batch"]["through"], i + 1)
                self.assertEqual(batch["my_work"]["inspect"]["id"], key)
                self.assertEqual(batch["my_work"]["inspect"]["story"]["frames"], frames)
                if i:
                    self.assertEqual(mail["batch"]["previous"], "One example read.")
                org_delivery.acknowledge(db, actor, batch, "One example read.")
                unread = db.execute("SELECT unread FROM org_events WHERE id=?", (event,)).fetchone()[0]
                self.assertEqual(unread, 1 - i)

    def test_prior_and_latest_counts_distinguish_changed_views_from_new_participants(self):
        self.assertFalse(readers.prior(self.db, ACTOR["id"]))
        first = context()
        readers.prepare(first, self.schema)
        readers.record(self.db, ACTOR, NOW, first, answer())
        previous = readers.prior(self.db, ACTOR["id"])
        second = context(prior_reaction=previous)
        readers.prepare(second, self.schema)
        self.assertEqual(second["prior_reaction"]["outcome"], "curious")
        revised = answer("passed")
        revised["reaction"].update(why="The example still omits settlement.",
                                   changed="A second example raised the same question.", question="")
        readers.record(self.db, ACTOR, NOW + 60, second, revised)
        other = context(PEER, prior_reaction=previous)
        readers.prepare(other, self.schema)
        self.assertNotIn("prior_reaction", other)
        readers.record(self.db, PEER, NOW + 90, other, answer("unsure"))
        result = readers.summary(self.db)
        self.assertEqual(result["counts"], {"curious": 0, "passed": 1, "unsure": 1, "would_try": 0})
        self.assertEqual(len(result["items"]), 3)
        change = result["items"][1]
        self.assertTrue(change["simulated"])
        self.assertEqual((change["outcome"], change["previous"]), ("passed", "curious"))
        self.assertEqual(change["changed"], revised["reaction"]["changed"])
        self.assertEqual(readers.prior(self.db, PEER["id"])["outcome"], "unsure")

    def test_reaction_is_required_and_rejects_fabricated_endorsements_or_mismatched_identity(self):
        ctx = context()
        readers.prepare(ctx, self.schema)
        missing = answer()
        del missing["reaction"]
        self.assertFalse(model._matches(missing, self.schema))
        self.assertFalse(model._matches(answer("endorsed"), self.schema))
        with self.assertRaises(ValueError):
            readers.record(self.db, PEER, NOW, ctx, answer())
        for reason in ("", "A"*501, "As a real user I recommend buying Syscoin."):
            result = answer()
            result["reaction"]["why"] = reason
            with self.assertRaises(ValueError):
                readers.record(self.db, ACTOR, NOW, ctx, result)
        self.assertEqual(readers.summary(self.db)["items"], [])

    def test_explicit_testimony_and_survey_claims_are_checked_in_every_text_field(self):
        ctx = context(assigned=[{"id": 2, "goal": "Which label makes the example clear?"}])
        readers.prepare(ctx, self.schema)
        result = answer(project=dict(action="update", id=2, title="", body="A label.", status="", lead_id=""),
                        messages=[{"to": "fac", "subject": "Label", "body": "Which sample?"}])
        fields = ((result, ("title", "report", "outlook", "memory", "focus")),
                  (result["reaction"], ("why", "question", "changed")),
                  (result["messages"][0], ("subject", "body")),
                  (result["deliverable"], ("title", "body", "code", "fixture")),
                  (result["project"], ("body",)))
        for data, keys in fields:
            for key in keys:
                old = data[key]
                for claim in ("I personally endorse Syscoin", "We surveyed 100 real readers and 92 would try Syscoin."):
                    with self.subTest(key=key, claim=claim):
                        data[key] = claim
                        self.assertTrue(model._matches(result, self.schema))
                        with self.assertRaises(ValueError):
                            readers.record(self.db, ACTOR, NOW, ctx, result)
                data[key] = old
        self.assertEqual(readers.summary(self.db)["items"], [])
        result["report"] = "Let's share an idea privately. We have no real survey results."
        result["reaction"]["question"] = "What could we learn if we surveyed 100 real readers?"
        result["deliverable"]["body"] = "A synthetic example uses 100 simulated readers."
        readers.record(self.db, ACTOR, NOW, ctx, result)

    def test_project_is_optional_and_only_displays_neutral_invitations(self):
        invitation = {"id": 4, "goal": "Which step in this receipt needs a label?"}
        promotion = {"id": 8, "goal": "Promote Syscoin in a marketing campaign."}
        for assigned in ([], [promotion]):
            ctx = context(assigned=assigned)
            readers.prepare(ctx, self.schema)
            self.assertNotIn("assigned", ctx)
            self.assertNotIn("project", self.schema["properties"])
            self.assertTrue(model._matches(answer(), self.schema))
        ctx = context(assigned=[dict(invitation, title="Hidden", status="Hidden"), promotion])
        instructions = readers.prepare(ctx, self.schema)
        self.assertEqual(ctx["assigned"], [invitation])
        self.assertIn("voluntary", instructions)
        self.assertNotIn("Hidden", json.dumps(ctx))
        decision = dict(action="", id=0, title="", body="", status="", lead_id="")
        self.assertTrue(model._matches(answer(project=decision), self.schema))
        decision.update(action="update", id=4, body="The second step needs a label.")
        self.assertTrue(model._matches(answer(project=decision), self.schema))
        for change in (dict(id=8), dict(title="Rename"), dict(lead_id="peer"),
                       dict(action="create"), dict(status="done")):
            self.assertFalse(model._matches(answer(project={**decision, **change}), self.schema))





class IndividualWork(TestCase):
    def setUp(self):
        from tests import historical_workspace_fixture
        self.f=historical_workspace_fixture.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()


    def test_an_invitation_cannot_take_over_an_existing_project_or_open_unrelated_media(self):
        with org_store.database(self.f.path,write=True) as db:
            lead=org_store.member(db,"protocol")
            actor="auxpow"
            for i in range(8):
                org_store.event(db,NOW,"owner","message","Later",f"Read message {i}",peer=actor,notify=True)
            task=dict(action="create",status="active",id=0,title="One example",lead_id=actor,
                      body="Which term needs an example?")
            org_projects.apply(db,lead,NOW,task)
            with self.assertRaises(ValueError):
                org_projects.apply(db,lead,NOW,dict(task,action="invite"))
            self.assertIsNone(org_store.member(db,actor)["reading_project"])
            key=org_projects.apply(db,lead,NOW,dict(task,action="invite",title="A new example"))
            seen=[]
            def check(rows):
                seen.extend(rows)
                return seen
            who=org_store.member(db,actor)
            ctx,spec,_=org_brain.prepare(db,who,{},NOW,media=check)
            self.assertEqual([row["title"] for row in seen],["A new example"])
            self.assertEqual(ctx["assigned"],[{"id":key,"goal":task["body"]}])
