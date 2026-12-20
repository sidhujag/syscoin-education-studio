"""Worker-backed search on actual workspace locks, with synthetic vectors and transport."""
import json
from unittest import TestCase
from unittest.mock import patch

from tests import test_pg_dispatch as dispatch
from tests.test_cloud_provider import reply, response
from tests.test_org_semantic import Vectors
from studio import (cloud_direct, cloud_provider, cloud_voice, org_episodes, org_knowledge,
                    org_semantic, org_store as store)


def search(text):
    return dict(name="search_studio",call_id="fixture",arguments=json.dumps(dict(query=text)))


class Search(TestCase):
    actor="coordinator"
    ticket="test_ticket_for_one_live_call"
    query="When does the airport shuttle leave?"

    def setUp(self):
        f=self.f=dispatch.SharedDispatch()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.service=f.owner
        self.path=f.owner.swarm.db_path
        with store.database(self.path,write=True) as db:
            self.note=store.remember(db,f.now-60,"owner","personal",store.member(db,self.actor),
                "note","stronghit","Sale a las nueve.","Fixture")
            store.remember(db,f.now-50,"owner","personal",store.member(db,"engineering"),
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
        if not getattr(self.f.pool.local,"connection",None):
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
        cloud_voice.reserve(self.service,self.actor,self.ticket,room=room)
        cloud_voice.mark_live(self.service,self.ticket,"fixture")

    def ask(self,*tasks,meeting=False):
        return cloud_voice.process(self.service,self.ticket,dict(tools=list(tasks)),meeting=meeting)

    def post(self,text,**extra):
        saved=self.f.action("message",member_id=self.actor,body=text,version=1,direct=True,
                            request_id="msg"+str(len(text)),**extra)
        return dict(member_id=self.actor,event_id=saved["event_id"],model=self.f.config.model,
                    version=1,confirm_spend=True)

    def test_live_search_uses_one_authorized_query(self):
        self.open()
        result=self.ask(search(self.query))
        self.once()
        self.assertIn("nueve",str(result))
        self.assertNotIn("Another member",str(result))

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
        self.assertNotIn("nueve",str(self.ask(search(self.query),meeting=True)))
        self.once()

    def test_rotation_during_meet_search_still_accepts_the_final_meter_only(self):
        self.open("room")
        self.during=lambda:self.f.action("save-key",value="sk-test-another-key-for-the-fixture",revision=1)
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

    def test_direct_rechecks_results_and_replay_does_not_repeat_lookup(self):
        first=self.post("Original discussion only.")
        ticket=self.post(self.query,reply_to=first["event_id"])
        with patch.object(cloud_provider,"HTTPSConnection") as transport:
            peer=transport.return_value
            peer.getresponse.return_value=reply(response({"answer":"I checked."}))
            for _ in range(2):
                self.assertEqual(cloud_direct.reply(self.service,ticket)["state"],"answered")
            peer.request.assert_called_once()
            packet=json.loads(dispatch.turn_input(json.loads(peer.request.call_args.kwargs["body"])))
            self.assertIn("nueve",str(packet["memory"]))
            self.assertNotIn("Another member",str(packet))
            self.assertIn("Original discussion",str(packet["messages"]))
        self.once()

    def test_direct_long_question_uses_same_search_as_packet(self):
        body=(self.query+" Please check the morning trip."*10)
        self.assertGreater(len(body),300)
        self.query=body[:300].strip()
        ticket=self.post(body)
        with patch.object(cloud_provider,"HTTPSConnection") as transport:
            peer=transport.return_value
            peer.getresponse.return_value=reply(response({"answer":"I checked."}))
            for _ in range(2):
                self.assertEqual(cloud_direct.reply(self.service,ticket)["state"],"answered")
            peer.request.assert_called_once()
            packet=json.loads(dispatch.turn_input(json.loads(peer.request.call_args.kwargs["body"])))
            self.assertIn("nueve",str(packet["memory"]))
            self.assertNotIn("Another member",str(packet))
            self.assertEqual(packet["messages"][0]["body"],body)
        self.once()

    def test_direct_private_suffix_prevents_remote_search(self):
        body=self.query+" Please check the morning trip."*10
        self.assertGreater(len(body),300)
        ticket=self.post(body+" Keep this private please.")
        with patch.object(cloud_provider,"HTTPSConnection") as transport:
            peer=transport.return_value
            peer.getresponse.return_value=reply(response({"answer":"I checked."}))
            self.assertEqual(cloud_direct.reply(self.service,ticket)["state"],"answered")
        self.assertFalse(self.queries)

    def test_direct_newer_question_aborts_before_paid_turn(self):
        ticket=self.post(self.query)
        self.during=lambda:self.post("Who is driving?")
        with self.assertRaises(store.Conflict):
            cloud_direct.reply(self.service,ticket)
        self.once()
        self.assertFalse(self.f.calls)
        self.assertFalse(self.f.rows(self.f.worker,"SELECT id FROM org_turns"))

    def test_direct_withdrawal_during_answer_rechecks_same_vector(self):
        ticket=self.post(self.query)
        def complete():
            self.withdraw()
            return reply(response({"answer":"Earlier instructions."}))
        with patch.object(cloud_provider,"HTTPSConnection") as transport:
            peer=transport.return_value
            peer.getresponse.side_effect=complete
            self.assertEqual(cloud_direct.reply(self.service,ticket)["state"],"unconfirmed")
            peer.request.assert_called_once()
            self.assertIn("nueve",str(peer.request.call_args.kwargs["body"]))
        self.once()
        self.assertFalse(self.f.rows(self.f.worker,"SELECT * FROM org_chat_answers"))
        self.assertEqual(self.f.rows(self.f.worker,"SELECT charged FROM org_turns"),[(1,)])

    def test_episode_rows_and_prior_questions_never_reach_the_worker(self):
        vector=Vectors().encode([self.query],query=True)[0]
        row=dict(text="stronghit personal recollection")
        self.assertEqual(org_episodes._similar(org_semantic.Index(Vectors()),vector,[row]),[row])
        self.assertEqual(org_episodes._similar(self.index,vector,[row]),[])
        context=dict(you=dict(id=self.actor),messages=[dict(body="Why?")],
                     earlier_owner_messages=[dict(body="Earlier question",kind="message")])
        with store.database(self.path) as db:
            org_episodes.prepare(db,context,self.f.now,self.index,vector)
        self.assertFalse(self.queries)
