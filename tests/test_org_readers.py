"""Independent simulated readers use only local fixture inputs."""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from tests.hosted_fixture import authorize
from unittest import TestCase
from unittest.mock import patch

from studio import model, org_brain, org_readers as readers, org_work
from studio import org_delivery, org_projects, org_runtime, org_store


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
        org_store.init(path, NOW)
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

    def test_invited_reader_can_inspect_story_update_or_return_responsibility(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "projects.sqlite"
        org_store.init(path, NOW)
        start_panel(path)
        swarm = SimpleNamespace(db_path=path, model_provider="api", models={"worker": "fixture"}, catalog={})
        goal = "Which step in this receipt needs a label?"
        with org_store.database(path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            db.execute("UPDATE org_minds SET next_at=?", (NOW + 86400,))
            actor, facilitator = db.execute("""SELECT id,parent_id FROM org_members
                WHERE rank='staff' AND sector='community' AND active ORDER BY id LIMIT 1""").fetchone()
            project = dict(action="create", id=0, title="Hidden team title", status="active", lead_id=actor, body=goal)
            author = org_store.member(db, facilitator)
            frames = [{"scene": "studio", "caption": "Receipt No. 14 shows execution.", "member_ids": [facilitator]},
                      {"scene": "conversation", "caption": "Where is the batch proof?", "member_ids": [actor, facilitator]}]
            spec = org_work.prepare(dict(kind="storyboard", title="Checkpoint 14", body="Two stages",
                code="", fixture=json.dumps({"frames": frames}), revision_of=0), {})
            story = org_work.save(db, NOW, author, spec, [])
            key = org_projects.apply(db, author, NOW, project, work_id=story)
        decision = dict(action="", id=0, title="", body="", status="", lead_id="")
        outcome = "curious"

        def provider(name, model, ctx, spec, instructions, *, before_send, **kwargs):
            self.assertEqual(ctx["assigned"], [{"id": key, "goal": goal}])
            self.assertNotIn("Hidden team title", json.dumps(ctx))
            self.assertNotIn("charter", ctx)
            self.assertEqual(ctx["my_work"]["inspect"]["story"]["frames"], frames)
            self.assertTrue(ctx["my_work"]["inspect"]["fictional"])
            before_send()
            return answer(outcome, project=decision), (12, 6)

        authorize(swarm,NOW,provider)
        self.assertTrue(org_runtime.process_one(swarm, clock=lambda: NOW))
        with org_store.database(path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_project_updates").fetchone()[0], 1)
        decision.update(action="update", id=key, body="The first step could name the chain.")
        self.assertTrue(org_runtime.process_one(swarm, clock=lambda: NOW + 3601))
        with org_store.database(path) as db:
            row = db.execute("SELECT * FROM org_projects WHERE id=?", (key,)).fetchone()
            self.assertEqual(row["update_count"], 2)
            for field in ("title", "body", "status", "lead_id"):
                self.assertEqual(row[field], project[field])
            last = db.execute("SELECT member_id,body FROM org_project_updates WHERE id=?", (row["last_update"],))
            self.assertEqual(tuple(last.fetchone()), (actor, decision["body"]))
        outcome = "passed"
        decision.update(action="", id=0, body="")
        authorize(swarm,NOW,provider)
        self.assertTrue(org_runtime.process_one(swarm, clock=lambda: NOW + 7202))
        with org_store.database(path) as db:
            self.assertEqual(db.execute("SELECT lead_id FROM org_projects WHERE id=?", (key,)).fetchone()[0],
                             facilitator)
            ctx, schema, _ = org_brain.prepare(db, org_store.member(db, actor), {}, NOW + 7203)
            self.assertNotIn("project", schema["properties"])
            self.assertNotIn("inspect", ctx["my_work"])

    def test_runtime_recall_acknowledgement_and_disengagement_through_restart(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "org.sqlite"
        org_store.init(path, NOW)
        start_panel(path)
        page = {"title": "Example batch", "excerpt": "The receipt only covers this example.",
                "url": "https://docs.syscoin.org/docs/architecture/zksys"}
        swarm = SimpleNamespace(db_path=path, model_provider="api",
                                models={"worker": "fixture"}, catalog={"zksys": page})
        with org_store.database(path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1, goal='Hidden objective'")
            db.execute("UPDATE org_minds SET next_at=?", (NOW + 86400,))
            actor, facilitator = db.execute("""SELECT id,parent_id FROM org_members
                WHERE rank='staff' AND sector='community' AND active ORDER BY id LIMIT 1""").fetchone()
            org_store.event(db, NOW, "owner", "message", "Owner direction", "What does this receipt mean?",
                            peer=actor, notify=True)
            org_store.event(db, NOW, facilitator, "coach", "Manager check-in", "Hidden assessment",
                            peer=actor, notify=True)

        seen = []
        first = answer(read="library", reference="zksys", memory="I care about which receipt is shown.")
        first["deliverable"].update(kind="design", title="A receipt label", body="Show an example batch.")
        final = answer("passed")
        final["reaction"].update(changed="The example still leaves the payment state unclear.", question="")

        def provider(name, model, ctx, spec, instructions, *, before_send, **kwargs):
            self.assertTrue(ctx["simulation"])
            self.assertNotIn("Hidden", json.dumps(ctx))
            self.assertNotIn(org_brain.COMMON, instructions)
            before_send()
            result = first if not seen else final
            seen.append(ctx)
            return result, (12, 6)

        authorize(swarm,NOW,provider)
        self.assertTrue(org_runtime.process_one(swarm, clock=lambda: NOW))
        org_store.init(path, NOW + 1)
        self.assertTrue(org_runtime.process_one(swarm, clock=lambda: NOW + 121))
        self.assertFalse(org_runtime.process_one(swarm, clock=lambda: NOW + 7200))
        self.assertEqual(len(seen), 2)
        self.assertFalse(seen[1]["messages"])
        self.assertEqual(seen[1]["prior_reaction"]["outcome"], "curious")
        self.assertEqual(seen[1]["you"]["outlook"], first["outlook"])
        self.assertEqual(seen[1]["memory"], [{"body": first["memory"]}])
        self.assertEqual(seen[1]["my_work"]["inspect"]["title"], "A receipt label")
        self.assertEqual(seen[1]["last_read"]["body"], page["excerpt"])
        with org_store.database(path) as db:
            panel = readers.summary(db)
        self.assertEqual(panel["counts"]["passed"], 1)
        self.assertEqual(panel["counts"]["curious"], 0)
        self.assertEqual(panel["items"][0]["previous"], "curious")
        with org_store.database(path) as db:
            self.assertGreater(org_store.member(db, actor)["next_at"], NOW + 365 * 86400)

    def test_passing_on_a_split_review_stops_continuation_until_new_owner_mail(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "split.sqlite"
        org_store.init(path, NOW)
        start_panel(path)
        swarm = SimpleNamespace(db_path=path, model_provider="api", models={"worker": "fixture"}, catalog={})
        with org_store.database(path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            db.execute("UPDATE org_minds SET next_at=?", (NOW + 86400,))
            actor, facilitator = db.execute("""SELECT id,parent_id FROM org_members
                WHERE rank='staff' AND sector='community' AND active ORDER BY id LIMIT 1""").fetchone()
            keys = []
            for label in ("First", "Second"):
                spec = org_work.prepare(dict(kind="design", title=label, body="A sample label.",
                    code="", fixture="", revision_of=0), {})
                keys.append(org_work.save(db, NOW, org_store.member(db, facilitator), spec, []))
            body = "Compare " + " and ".join(f"Work #{key}" for key in keys)
            org_store.event(db, NOW, "owner", "message", "Two examples", body, peer=actor, notify=True)
        seen = []

        def provider(name, model, ctx, spec, instructions, *, before_send, **kwargs):
            before_send()
            seen.append(ctx["messages"])
            return answer("passed"), (12, 6)

        authorize(swarm,NOW,provider)
        with patch.object(org_delivery, "ATTACHMENT_BYTES", 1):
            self.assertTrue(org_runtime.process_one(swarm, clock=lambda: NOW))
            self.assertEqual(seen[0][0]["batch"], {"start": 0, "through": 1, "total": 2})
            self.assertFalse(org_runtime.process_one(swarm, clock=lambda: NOW + 10))
            with org_store.database(path, write=True) as db:
                org_store.event(db, NOW + 20, facilitator, "handoff", "Example", "One more?",
                                peer=actor, notify=True)
            self.assertFalse(org_runtime.process_one(swarm, clock=lambda: NOW + 30))
            with org_store.database(path, write=True) as db:
                new = org_store.event(db, NOW + 40, "owner", "message", "New example", "How clear is this?",
                                      peer=actor, notify=True)
            self.assertTrue(org_runtime.process_one(swarm, clock=lambda: NOW + 50))
        self.assertEqual(len(seen), 2)
        self.assertIn(new, [mail["id"] for mail in seen[1]])


class IndividualWork(TestCase):
    def setUp(self):
        from tests import test_org_runtime
        self.f=test_org_runtime.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def test_every_member_has_ordinary_context_and_can_request_tools(self):
        from studio import cloud_turn,cloud_voice,org_sessions,org_fleet
        f=self.f
        f.swarm.org_cloud_engineering=True
        f.swarm.org_server_capacity=lambda: {}
        with org_store.database(f.path,write=True) as db:
            model=f.swarm.org_api_model
            org_sessions.configure(db,NOW,dict(revision=0,daily=100,model=model,key_revision=1,
                                   confirm_spend=True),model=model,key_revision=1)
            org_fleet.sample(db,"explorer",1,"Team VPN",NOW,{"cores":8},service="active",offer=True)
            db.execute("UPDATE org_compute_policy SET runpod_key=1,clore_key=1")
            roster=list(db.execute("SELECT id FROM org_members WHERE active"))
            self.assertEqual(len(roster),42)
            for key, in roster:
                who=org_store.member(db,key)
                ctx,spec,_=org_brain.prepare(db,who,{},NOW)
                cloud_turn.offer(db,f.swarm,who,NOW,ctx,spec)
                self.assertNotIn("simulation",ctx,key)
                kinds=spec["properties"]["task"]["properties"]["kind"]["enum"]
                self.assertTrue({"research","review","check","browser"}<=set(kinds),key)
                self.assertIn("infrastructure",spec["properties"]["read"]["enum"])
                actions=spec["properties"]["compute"]["properties"]["action"]["enum"]
                self.assertTrue({"cpu","gpu","gpu-large","cpu-large"}<=set(actions),key)
                machine,=ctx["compute_pool"]["servers"]
                self.assertEqual((machine["label"],machine["service"],machine["available"]),
                                 ("Team VPN","active",True))
                private=cloud_voice.setup(db,who,NOW,"fixture")["instructions"]
                group=cloud_voice.setup(db,who,NOW,"fixture",shared=True)["instructions"]
                self.assertIn("Team VPN",private)
                self.assertIn('"browser_and_sandbox_enabled":true',private)
                self.assertNotIn("Team VPN",group)
            org_fleet.sample(db,"explorer",1,"Team VPN",NOW+10,{"cores":8},service="failed")
            ctx,spec,_=org_brain.prepare(db,who,{},NOW+11)
            cloud_turn.offer(db,f.swarm,who,NOW+11,ctx,spec)
            self.assertFalse(ctx["compute_pool"]["cpu"])
            self.assertEqual(ctx["compute_pool"]["servers"][0]["service"],"failed")
            self.assertNotIn("cpu",spec["properties"]["compute"]["properties"]["action"]["enum"])
            self.assertIn("Monitored service failed",cloud_voice.setup(db,who,NOW+11,"fixture")["instructions"])
            self.assertNotIn('"service":"active"',cloud_voice.setup(db,who,NOW+100,"fixture")["instructions"])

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
            from studio import cloud_turn
            cloud_turn.scope(ctx,spec,capacity=True)
            self.assertNotIn("infrastructure",ctx["available_readings"])

    def test_blind_reading_is_one_task_and_retains_its_label(self):
        from studio import org_sessions
        f=self.f
        for manager,actor in (("community-africa","africa-workshops"),("protocol","auxpow")):
            with self.subTest(actor=actor):
                f.now+=30
                f.update("UPDATE org_minds SET next_at=?, review_at=0",NOW+86400)
                with org_store.database(f.path,write=True) as db:
                    m=org_store.member(db,manager)
                    self.assertEqual(org_store.member(db,actor)["parent_id"],manager)
                    db.execute("UPDATE org_minds SET focus='Current work',outlook='Check first' WHERE id=?",(actor,))
                    old=org_store.event(db,NOW,actor,"handoff","A normal answer","Hello.",peer=manager)
                    invite=dict(action="invite",id=0,title="Clarity check",body="Which term needs an example?",
                                lead_id=actor,status="")
                    project=org_projects.apply(db,m,NOW,invite)
                    self.assertFalse(org_sessions.eligible(org_store.member(db,actor)))
                question=f.ask(actor,"Please plan a marketing workshop tomorrow.")
                def read(name,model,ctx,spec,instructions,*,before_send,**kwargs):
                    self.assertTrue(ctx["simulation"])
                    self.assertEqual(ctx["assigned"],[dict(id=project,goal=invite["body"])])
                    self.assertNotIn("workshop tomorrow",json.dumps(ctx))
                    self.assertNotIn("task",spec["properties"])
                    self.assertNotIn("charter",ctx)
                    before_send()
                    return answer("passed",project=dict(action="",id=0,status="",title="",body="",lead_id=""),
                                  messages=[dict(to=manager,subject="Reading",body="The units were unclear.")]),(10,5)
                authorize(f.swarm,NOW,read)
                self.assertTrue(f.process())
                with org_store.database(f.path) as db:
                    self.assertEqual(db.execute("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1").fetchone()[0],
                                     "completed")
                    person=org_store.member(db,actor)
                    self.assertTrue(org_sessions.eligible(person))
                    self.assertEqual((person["focus"],person["outlook"]),("Current work","Check first"))
                    ctx,_,_=org_brain.prepare(db,person,{},NOW+1)
                    self.assertNotIn("simulation",ctx)
                    self.assertIn(question,{m["id"] for m in ctx["messages"]})
                    self.assertEqual(db.execute("SELECT lead_id FROM org_projects WHERE id=?",(project,)).fetchone()[0],
                                     manager)
                    self.assertIsNone(db.execute("SELECT 1 FROM org_simulated_events WHERE id=?",(old,)).fetchone())
                    self.assertTrue(db.execute("""SELECT 1 FROM org_events JOIN org_simulated_events USING(id)
                       WHERE member_id=? AND body='The units were unclear.'""",(actor,)).fetchone())
