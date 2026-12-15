"""Only a private owner request can recall a closed coding assignment."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import org_brain, org_cases, org_coding, org_engineering as eng, org_huddle
from studio import org_lineage, org_room, org_runtime, org_store as store


NOW = 1800000000
QUESTION = "Did I accept case #1? Which checks passed?"
BASE, HEAD = "a" * 40, "b" * 40


class CodingRecall(TestCase):
    def setUp(self):
        self.enterContext(patch("studio.org_transcribe.available", return_value=False))
        path = Path(self.enterContext(TemporaryDirectory())) / "synthetic.sqlite"
        store.init(path, NOW)
        db = self.db = self.enterContext(closing(sqlite3.connect(path)))
        db.row_factory = sqlite3.Row
        db.executescript(org_cases.SCHEMA + eng.SCHEMA + org_coding.SCHEMA)
        db.execute("""INSERT INTO org_repositories(name,path,identity,base,target,can_submit,registration)
                   VALUES('sample','PRIVATE-PATH','fixture',?,'main',0,'reg')""", (BASE,))
        org_coding._new_case(db, NOW, {"request_id":"setup"}, "Example", "engineering")
        evidence = {k: dict(status="passed", commit=BASE if k == "reproduction" else HEAD,
                            log_sha256="c"*64, expected=int(k=="reproduction"), exit=int(k=="reproduction"))
                    for k in eng._LOCAL}
        evidence["automated"] = True
        db.execute("""INSERT INTO org_engineering_receipts VALUES
                 (1,1,1,'engineering',?,'fixture',?,?,?,?,'tested',?)""",
                   (NOW, BASE, HEAD, "e"*64, "f"*64, json.dumps(evidence)))
        db.execute("""INSERT INTO org_coding(id,case_id,revision,lead,engineer_id,epoch,repo,
            registration,base,target,branch,description,submit_pr,request_id,status,detail,updated_at,
            receipt_id,head,patch,summary,drafts)
            VALUES(1,1,1,'engineering','auxpow',0,'sample','reg',?,'main','test/fixture','PRIVATE-ISSUE',
                0,'job','ready','ready',?,1,?,'PRIVATE-PATCH','PRIVATE-SUMMARY','["PRIVATE-DRAFT"]')""",
                   (BASE, NOW, HEAD))

    def review(self, decision="accept"):
        org_coding.act(self.db, store.settings(self.db), dict(action="review_code", decision=decision,
                       case_id=1, revision=1, job_id=1, head=HEAD, approved=True, request_id="review",
                       note="PRIVATE-NOTE"), "codex", NOW + 1)

    def context(self, actor="coordinator", text=QUESTION, *, dm=False, key=88):
        db = self.db
        who = store.member(db, actor)
        trace = []
        db.execute("PRAGMA query_only=ON")
        try:
            if dm:
                ctx, _, _ = org_brain.prepare(db, who, {}, NOW + 2, trace=trace)
            else:
                ctx = org_room.prepare(db, who, dict(id=key, question=text), NOW + 2, None, trace)
            org_lineage.Inputs().prepare(db, NOW + 2, ctx, trace)
            return ctx
        finally:
            db.execute("PRAGMA query_only=OFF")

    def verify(self, ctx, status, review):
        self.assertEqual(ctx["coding_cases"], [dict(case_id=1, job_id=1, current=True, status=status,
            head=HEAD, owner_review=review, checks=dict.fromkeys(eng._LOCAL, "passed"))])
        self.assertNotIn("PRIVATE-", json.dumps(ctx))

    def test_standup_distinguishes_acceptance_and_rechecks_before_delivery(self):
        actors = ("coordinator", "engineering", "auxpow")
        ready = [self.context(actor) for actor in actors]
        for ctx in ready:
            self.verify(ctx, "ready", "pending")
            org_room.assert_current(self.db, ctx)
        self.review()
        for actor, old in zip(actors, ready):
            with self.assertRaises(org_runtime.Interrupted):
                org_room.assert_current(self.db, old)
            self.verify(self.context(actor), "accepted", "approved")

    def test_read_only_owner_dm_keeps_answered_cases_out_of_daily_work(self):
        self.review()
        for actor in ("coordinator", "engineering"):
            self.assertNotIn("coding_cases", self.context(actor, dm=True))
            ident = store.event(self.db, NOW+2, "owner", "message", "Ask", QUESTION, peer=actor, notify=True)
            ctx = self.context(actor, dm=True)
            self.verify(ctx, "accepted", "approved")
            self.assertNotIn("daily_cases", ctx)
            self.assertTrue(org_cases.current(self.db, ctx))
            self.assertEqual(self.db.execute("SELECT unread FROM org_events WHERE id=?", (ident,)).fetchone()[0], 1)
        self.db.execute("UPDATE org_repositories SET registration='changed'")
        self.assertFalse(org_cases.current(self.db, ctx))

    def test_scoped_to_private_owner_questions_not_group_or_peer_content(self):
        self.review()
        for actor in ("marketing", "spanish-glossary"):
            self.assertNotIn("coding_cases", self.context(actor))
        self.assertNotIn("coding_cases", self.context(text="Check project #1."))
        self.assertNotIn("coding_cases", self.context(text="case #9999999999999999999"))
        store.event(self.db,NOW+2,"engineering","handoff","Check",QUESTION,peer="coordinator",notify=True)
        self.assertNotIn("coding_cases", self.context(dm=True))
        room = org_huddle.change(self.db, NOW+2, {"action":"open_huddle"})
        org_huddle.change(self.db, NOW+2, dict(room,action="invite_huddle",mode="chat"), "coordinator")
        item = org_huddle.ask(self.db, dict(room, body=QUESTION, request_id="huddle"),
                              store.member(self.db,"coordinator"), "codex", NOW+2)
        shared = self.context(key=item["item_id"])
        self.assertIn("huddle", shared)
        self.assertNotIn("coding_cases", shared)
        self.assertNotIn(HEAD, json.dumps(shared))

    def test_revise_stale_and_prior_receipt(self):
        self.review("revise")
        self.verify(self.context(text="¿Acepté el caso #1?"), "revision_requested", "changes_requested")
        self.db.execute("UPDATE org_coding SET status='queued',head=''")
        self.assertEqual(self.context()["coding_cases"], [dict(case_id=1,job_id=1,current=True,status="queued")])
        self.db.execute("UPDATE org_cases SET revision=3")
        self.assertEqual(self.context()["coding_cases"], [dict(case_id=1,current=False,status="stale")])
