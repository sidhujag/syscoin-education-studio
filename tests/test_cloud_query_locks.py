"""Worker-backed search on actual workspace locks, with synthetic vectors and transport."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from tests.independent_voice_pg_fixture import paired
from tests.meet_fixtures import event
from tests.test_org_semantic import Vectors
from studio import (cloud_meet, cloud_voice, org_knowledge,
                    org_semantic, org_store as store)


def search(text):
    return dict(name="search_studio",call_id="fixture",arguments=json.dumps(dict(query=text)))


class Search(TestCase):
    actor="coordinator"
    ticket="test_ticket_for_one_live_call"
    query="When does the airport shuttle leave?"

    def setUp(self):
        self.enterContext(patch.dict(os.environ,STUDIO_PGVECTOR="1"))
        self.f,self.route=paired(self,worker=True)
        f=self.f
        self.service=f.owner
        self.path=f.owner.swarm.db_path
        with store.database(self.path,write=True) as db:
            self.note=store.remember(db,f.now-60,"owner","shared",store.member(db,self.actor),
                "note","stronghit","Sale a las nueve.","Fixture")
            store.remember(db,f.now-55,"owner","personal",store.member(db,self.actor),
                "note","stronghit","Own private phrase.","Fixture")
            store.remember(db,f.now-50,"owner","personal",store.member(db,f.members["engineering"]),
                "note","stronghit","Another member only.","Fixture")
        self.assertGreater(org_semantic.Index(Vectors()).update(self.path,limit=60),0)
        self.queries=[]
        self.unlocked=[]
        self.during=None
        self.encoder=Vectors()
        self.encoder.remote=True
        self.encoder.encode=self.encode
        self.index=self.service.swarm.org_index=org_semantic.Index(self.encoder)

    def encode(self,texts,*,query=False):
        self.queries.append((texts,query))
        # No checkout on the caller, and an independent connection can take
        # both locks immediately. A failed optional encode mustn't hide a wait.
        if not getattr(self.service.pool.local,"connection",None):
            with self.f.worker.pool.connection() as pg:
                row=pg.execute("""SELECT pg_try_advisory_xact_lock(
                    hashtext(current_schema()),hashtext('studio_controls'))""").fetchone()
                pg.execute("SELECT id FROM studio_workspace WHERE id=1 FOR UPDATE NOWAIT")
                self.unlocked.append(row[0])
        if self.during and self.unlocked==[True]:
            self.during()
        return Vectors().encode(texts,query=query)

    def once(self):
        self.assertEqual(self.queries,[([self.query],True)])
        self.assertEqual(self.unlocked,[True])

    def open(self,room=""):
        if room:
            invite=event(self.actor,self.f.now)
            self.ticket=invite.ticket
            with store.database(self.path,write=True) as db:
                db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                    VALUES(%s,'email','agentmail',%s,%s,'fixture',%s)""",(self.actor,self.actor,invite.address,self.f.now))
            from tests.meet_fixtures import choose_join
            choose_join(self.service, invite)
            cloud_voice.reserve(self.service,self.actor,self.ticket,room=invite.room,expiry=invite.end,invitation=invite)
            cloud_meet._name(self.service,invite)
            cloud_meet._bot(self.service,self.ticket,"synthetic")
            cloud_voice.preflight(self.service,self.ticket,address=invite.address,admitted=True)
        else:
            cloud_voice.reserve(self.service,self.actor,self.ticket)
            cloud_voice.preflight(self.service,self.ticket,admitted=True)
        cloud_voice.mark_live(self.service,self.ticket,"fixture")

    def ask(self,*tasks,meeting=False):
        return cloud_voice.process(self.service,self.ticket,dict(tools=list(tasks)),meeting=meeting)

    def test_live_search_uses_one_authorized_query(self):
        self.open()
        result=self.ask(search(self.query))
        self.once()
        self.assertIn("nueve",str(result))
        self.assertNotIn("Another member",str(result))
        self.assertNotIn("Own private phrase",str(result))

    def test_live_end_during_lookup_and_ended_ticket(self):
        self.open()
        self.during=lambda:cloud_voice.end(self.f.worker,self.ticket)
        for _ in range(2):
            with self.assertRaises(store.Conflict):
                self.ask(search(self.query))
        self.once()

    def withdraw(self):
        with store.database(self.f.worker.swarm.db_path,write=True) as db:
            org_knowledge.withdraw(db,self.note,now=self.f.now)

    def test_live_withdrawal_during_lookup_wins(self):
        self.open()
        self.during=self.withdraw
        self.assertNotIn("nueve",str(self.ask(search(self.query))))
        self.once()

    def test_wrong_audience_no_lookup_and_meet_cannot_read_private_note(self):
        self.open("room")
        with self.assertRaises(store.Conflict):
            self.ask(search(self.query))
        self.assertFalse(self.queries)
        result=self.ask(search(self.query),meeting=True)
        self.assertIn("nueve",str(result))
        self.assertNotIn("Own private phrase",str(result))
        self.assertNotIn("Another member",str(result))
        self.once()

    def test_revocation_during_meet_search_still_accepts_the_final_meter_only(self):
        self.open("room")
        self.during=lambda:self.f.agents["coordinator"].voice(enabled=False)
        self.assertEqual(self.ask(search(self.query),meeting=True),dict(saved=0,events=[],leaving=True))
        cloud_voice.process(self.service,self.ticket,dict(seconds=7),meeting=True,terminal=True)
        self.assertEqual(self.f.rows(self.f.worker,"SELECT live_seconds,usage_final FROM org_calls"),[(7,1)])
        self.once()

    def test_references_batches_and_leave_do_not_speculate(self):
        self.open()
        for text in ("@dialogue","@accounts","Keep this private please"):
            self.ask(search(text))
        with self.assertRaises(ValueError):
            self.ask(dict(search(self.query),arguments='{"query":"one","query":"two"}'))
        self.assertIn("nueve",str(self.ask(search("nueve"),search(self.query))))
        self.ask(dict(name="leave_call",call_id="exit",arguments="{}"))
        self.assertTrue(self.ask(search(self.query))["leaving"])
        self.assertFalse(self.queries)

    def test_timeout_retains_lexical_results(self):
        self.open()
        self.query="nueve"
        def timeout():
            raise TimeoutError()
        self.during=timeout
        self.assertIn("nueve",str(self.ask(search(self.query))))
        self.once()

    def test_episode_rows_and_prior_questions_never_reach_the_worker(self):
        # Current explicit live lookup may send the requested query only,
        # not the owner's previous private message or the agent's note.
        with store.database(self.path,write=True) as db:
            store.event(db,self.f.now,"owner","message","Private question",
                        "Earlier question must never enter the remote encoder.",peer=self.actor)
        self.open()
        result=self.ask(search(self.query))
        self.once()
        self.assertNotIn("Earlier question",str(result))
        self.assertNotIn("Own private phrase",str(result))
        self.assertNotIn("Earlier question",str(self.queries))
