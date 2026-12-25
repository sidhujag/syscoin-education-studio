"""Independent simulated readers use only local fixture inputs."""
from tests import historical_delivery_fixture as historical_delivery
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
        "available_readings": org_brain.READS, "reading_list": ["zksys", "thesis", "owner-note"],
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
        self.schema = org_brain.schema(False, org_brain.READS)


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
                unread = db.execute("SELECT unread FROM org_events WHERE id=?", (event,)).fetchone()[0]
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
            db.execute("INSERT INTO org_reading VALUES(?,?)",(actor,key))
            seen=[]
            def check(rows):
                seen.extend(rows)
                return seen
            who=org_store.member(db,actor)
            ctx,spec,_=org_brain.prepare(db,who,{},NOW,media=check)
            self.assertEqual([row["title"] for row in seen],["A new example"])
            self.assertEqual(ctx["assigned"],[{"id":key,"goal":task["body"]}])
