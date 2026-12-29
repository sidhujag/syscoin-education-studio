"""Independent simulated readers use only local fixture inputs."""
from tests import historical_delivery_fixture as historical_delivery
import json
from unittest import TestCase
from unittest.mock import patch

from tests import historical_brain_fixture as org_brain
from studio import org_work
from studio import org_delivery, org_projects, org_store
from tests import seeded_roster


NOW = 1_800_000_000


def start_panel(target):
    """Opt the fixture's independent participants into the multi-turn reading exercise."""
    if not hasattr(target,"execute"):
        with org_store.database(target,write=True) as db:
            return start_panel(db)
    target.execute("""INSERT INTO org_reading(member_id)
                   SELECT id FROM org_members WHERE sector='community' AND rank='staff' ON CONFLICT DO NOTHING""")


class ReaderTests(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "subprocess.Popen"):
            self.enterContext(patch(target, side_effect=AssertionError("No external action")))


    def test_stored_storyboard_handoffs_reach_reader_in_order_and_creator_can_recall_them(self):
        path=seeded_roster.init(self,NOW)
        start_panel(path)
        with org_store.database(path, write=True) as db:
            actor, facilitator = db.execute("""SELECT id,parent_id FROM org_members
                WHERE rank='staff' AND sector='community' AND active=1 ORDER BY id LIMIT 1""").fetchone()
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
        with org_store.database(path, write=True) as db, patch.object(historical_delivery, "ATTACHMENT_BYTES", 1):
            historical_delivery.acknowledge(db, actor, ctx, "Both examples supplied.")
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
                historical_delivery.acknowledge(db, actor, batch, "One example read.")
                unread = db.execute("SELECT unread FROM org_events WHERE id=%s", (event,)).fetchone()[0]
                self.assertEqual(unread, 1 - i)





class IndividualWork(TestCase):
    def setUp(self):
        from tests import historical_workspace_fixture
        self.f=historical_workspace_fixture.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()


    def test_historical_reader_assignment_does_not_open_unrelated_media(self):
        with org_store.database(self.f.path,write=True) as db:
            lead=org_store.member(db,"protocol")
            actor="auxpow"
            for i in range(8):
                org_store.event(db,NOW,"owner","message","Later",f"Read message {i}",peer=actor,notify=True)
            task=dict(action="create",status="active",id=0,title="One example",lead_id=actor,
                      body="Which term needs an example?")
            org_projects.apply(db,lead,NOW,task)
            key=org_projects.apply(db,lead,NOW,dict(task,title="A new example"))
            db.execute("INSERT INTO org_reading VALUES(%s,%s)",(actor,key))
            seen=[]
            def check(rows):
                seen.extend(rows)
                return seen
            who=org_store.member(db,actor)
            ctx,spec,_=org_brain.prepare(db,who,{},NOW,media=check)
            self.assertEqual([row["title"] for row in seen],["A new example"])
            self.assertEqual(ctx["assigned"],[{"id":key,"goal":task["body"]}])
