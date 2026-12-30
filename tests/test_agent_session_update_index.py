"""Current managed-session controls don't walk unrelated retained updates."""
from contextlib import nullcontext
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_session_controls as controls


class SessionUpdateIndex(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("CREATE TABLE agent_sandboxes(request TEXT PRIMARY KEY,due INTEGER,lease TEXT)")
        self.db.execute("INSERT INTO agent_sandboxes VALUES('current',0,'')")
        self.agent = SimpleNamespace(actor="actor",store=lambda **kwargs: nullcontext(self.db))
        self.job = dict(request="current",nonce="synthetic-nonce",session="synthetic-session",
                        state="unknown",cancel=0,started=100,cents=100,cost=None,peak=0)
        # A pre-resolved authorized synthetic job exercises the actual queue
        # table/index install. No provider, credentials or external action.
        with patch.object(controls,"_eligible",return_value=True), \
             patch.object(controls.managed,"_credentials",return_value=("fixture-key",)), \
             patch.object(controls.managed,"_settings",return_value=dict(memory="",history="")):
            result = controls._queue(self.db,self.job,"First correction.","first")
            self.assertEqual(result["state"],"queued")
            self.assertEqual(controls._queue(self.db,self.job,"First correction.","first"),result)
        self.db.execute("UPDATE agent_session_updates SET state='sending',attempts=3 WHERE reference='first'")

    def work(self, read):
        count = 0

        def tick():
            nonlocal count
            count += 1
            return 0

        self.db.set_progress_handler(tick,1)
        try:
            result = read()
        finally:
            self.db.set_progress_handler(None,0)
        self.assertLessEqual(count,1000)
        return result

    def test_exact_current_update_reads_and_settlement_skip_unrelated_history(self):
        states = ("confirmed","unconfirmed","cancelled","missed")
        self.db.executemany("INSERT INTO agent_sandboxes VALUES(?,0,'')",
                            ((f"former-{n}",) for n in range(3000)))
        self.db.executemany("INSERT INTO agent_session_updates VALUES(?,?,?,?,?,?,?)",
            ((f"old-{n}",f"former-{n//2}","old-check","owner","",states[n%len(states)],1)
             for n in range(6000)))
        self.db.executemany("INSERT INTO agent_session_updates VALUES(?,?,?,?,?,?,?)",[
            ("second","current","check","owner","Second correction.","queued",0),
            ("third","current","check","owner","Third correction.","accepted",1),
            ("fourth","current","check","owner","Fourth correction.","unconfirmed",1),
            ("fifth","current","check","owner","Fifth correction.","queued",0),
            ("null",None,"check","owner","Retained elsewhere.","queued",0)])
        self.db.execute("ANALYZE")
        unrelated = [tuple(r) for r in self.db.execute("""SELECT * FROM agent_session_updates
            WHERE request IS NOT 'current' ORDER BY rowid""")]
        changes = self.db.total_changes
        with patch.object(controls,"_job",side_effect=lambda db,actor,op:self.job if op=="current" else None):
            result = self.work(lambda:controls.status(self.agent,"current"))
            self.assertEqual(result["updates"],[
                dict(update="fifth",state="queued"),dict(update="fourth",state="unconfirmed"),
                dict(update="third",state="accepted"),dict(update="second",state="queued"),
                dict(update="first",state="sending")])
            self.assertEqual(self.work(lambda:controls.status(self.agent,"missing")),dict(state="held"))
        expected = ("Update fourth to the current task.\nFourth correction.",
                    "Update third to the current task.\nThird correction.",
                    "Update first to the current task.\nFirst correction.")
        self.assertEqual(self.work(lambda:controls.expected(self.agent,self.job)),expected)
        missing = dict(self.job,request="missing")
        self.assertEqual(self.work(lambda:controls.expected(self.agent,missing)),())
        self.assertEqual(self.db.total_changes,changes)

        # The oldest still-sending update exhausts its existing attempt
        # bound; the newer queued item cannot replace it or dispatch.
        self.job.update(due=2**63-1,lease="fixture-lease")
        self.db.execute("UPDATE agent_sandboxes SET due=?,lease=? WHERE request='current'",
                        (self.job["due"],self.job["lease"]))
        remote = SimpleNamespace(status="in_progress",spend_control=SimpleNamespace(consumed=0))
        api = SimpleNamespace(events=SimpleNamespace(create=lambda *a,**k:self.fail("Unexpected dispatch")))
        with patch.object(controls.client_agents,"_identity",return_value="synthetic-session"), \
             patch.object(controls.client_agents,"_usage",return_value=dict(spent=0)), \
             patch.object(controls.client_agents,"_capped",return_value=True), \
             patch.object(controls,"_active",return_value=True), \
             patch.object(controls.managed,"_cooling",return_value=False):
            self.assertTrue(self.work(lambda:controls.advance(self.agent,self.job,api,remote,authorized=lambda db:False)))
            # The next original queued correction sits after the entire old
            # archive. The real final guard rejects dispatch, preserving the
            # newer queued correction and the original attempt counts.
            self.assertTrue(self.work(lambda:controls.advance(self.agent,self.job,api,remote,authorized=lambda db:False)))
            self.assertFalse(self.work(lambda:controls.advance(self.agent,missing,api,remote,authorized=lambda db:False)))
        self.assertEqual([tuple(r) for r in self.db.execute("""SELECT reference,state,attempts
            FROM agent_session_updates WHERE request='current' ORDER BY rowid""")],[
            ("first","unconfirmed",3),("second","cancelled",0),("third","accepted",1),
            ("fourth","unconfirmed",1),("fifth","queued",0)])
        self.assertEqual(self.work(lambda:controls.expected(self.agent,self.job)),expected)

        self.work(lambda:controls.finish(self.db,self.job,(expected[0],expected[2])))
        self.work(lambda:controls.finish(self.db,missing,()))
        self.assertEqual([tuple(r) for r in self.db.execute("""SELECT reference,state,body
            FROM agent_session_updates WHERE request='current' ORDER BY rowid""")],[
            ("first","confirmed",""),("second","cancelled",""),("third","unconfirmed",""),
            ("fourth","confirmed",""),("fifth","missed","")])
        self.assertEqual([tuple(r) for r in self.db.execute("""SELECT * FROM agent_session_updates
            WHERE request IS NOT 'current' ORDER BY rowid""")],unrelated)
