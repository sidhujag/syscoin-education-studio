"""Raw authored communication is not model-facing lexical history."""
import os
from unittest import TestCase, skipUnless

from studio import (agent_messages, agent_observation_turn, organization, org_agent_history,
                    org_arrival_media, org_channel_media, org_chat, org_people, org_people_chat,
                    org_personal, org_replies, org_store as store)
from tests import test_agent_chat as channels


class Communication:
    fixture=channels.Channels

    def setUp(self):
        self.f=f=self.fixture()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def owner(self,action,operation,**fields):
        f=self.f
        with f.team.db() as db:
            version=store.settings(db)["version"]
        return organization.act(f.team.service.swarm,dict(action=action,request_id=operation,
                                version=version,**fields),now=f.team.now)

    def replay(self,client):
        return [v for page in client.event_pages(limit=1) for v in page["events"]]

    def test_explicit_native_group_title_and_body_survive_later_event_and_cold_cursor(self):
        f=self.f
        room=f.ada.chat.create("Private release discussion",operation="private-room")["group_id"]
        f.join(room,f.ada,f.bob)
        first=f.ada.chat.post(f.ada.chat.get(room),"The first build passed.",operation="first")["event_id"]
        neutral=f.ada.chat.create("Release work",operation="neutral-room")["group_id"]
        f.join(neutral,f.ada,f.bob,"neutral")
        second=f.ada.chat.post(f.ada.chat.get(neutral),"Review the token.",operation="second")["event_id"]
        third=f.ada.chat.post(f.ada.chat.get(neutral),"Final build passed.",operation="third")["event_id"]
        f.restart_workspace()
        pages=list(f.bob.event_pages(limit=1))
        flat=[v for page in pages for v in page["events"]]
        self.assertEqual([x["id"] for x in flat if x["kind"]=="group"],[first,second,third])
        self.assertNotIn(first,[x["id"] for x in self.replay(f.cam)])
        self.assertEqual([x["text"] for x in flat if x["kind"]=="group"],
                         ["The first build passed.","Review the token.","Final build passed."])
        with f.team.db() as db:
            model=org_agent_history.page(db,f.team.now,f.ids["Bob"],"")["items"]
            self.assertNotIn(first,[x["id"] for x in model])
            self.assertNotIn(second,[x["id"] for x in model])
            self.assertIn(third,[x["id"] for x in model])
        # Exact local copies retain authored prose for deliberate private
        # model consideration, even when a title or topic sounds sensitive.
        with f.bob.store(write=True) as db:
            agent_messages._store_observations(db,agent_messages._scope(db),flat,replay=True)
        for key in (first,second):
            original=next(x for x in flat if x["id"]==key)
            body=agent_observation_turn._body(original)
            self.assertEqual((body["id"],body["title"],body["text"]), (key,original["title"],original["text"]))
            self.assertNotIn("withheld",body)
            self.assertEqual(agent_observation_turn._body(dict(original,text="api_key="+"x"*32)),
                             dict(id=key,withheld=True))
        for page in pages:
            f.bob.acknowledge_events(page["cursor"])
        self.assertEqual(f.bob.events()["events"],[])

    def test_signed_peer_fyi_and_owner_dm_replay_after_semantic_settlement(self):
        f=self.f
        peer=f.ada.post(f.ids["lead"],"Review the token.",operation="fyi",
                        subject="Release note",needs_reply=False)["result"]["event"]
        owner=self.owner("message","owner-message",member_id=f.ids["Bob"],
                         body="Can you review the token?")["event_id"]
        for client,key,answer in ((f.lead,peer,""),(f.bob,owner,"I checked the release.")):
            msg=next(m for m in client.inbox()["result"]["messages"] if m["id"]==key)
            receipt=agent_messages.deliver(client,key,answer,f.team.exchange,source=msg["source"])
            self.assertEqual(receipt["result"]["state"],"delivered" if answer else "read")
        later=self.owner("message","owner-later",member_id=f.ids["Bob"],body="A later ordinary question.")["event_id"]
        f.restart_workspace()
        self.assertIn(peer,[v["id"] for v in self.replay(f.lead)])
        received=[v["id"] for v in self.replay(f.bob)]
        self.assertIn(owner,received);self.assertIn(later,received)
        self.assertLess(received.index(owner),received.index(later))
        self.assertNotIn(owner,[v["id"] for v in self.replay(f.cam)])
        with f.team.db() as db:
            for actor,event in ((f.ids["lead"],peer),(f.ids["Bob"],owner)):
                self.assertNotIn(event,[v["id"] for v in org_agent_history.page(db,f.team.now,actor,"")["items"]])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_owner_and_verified_person_posts_still_require_exact_branch_and_current_stay(self):
        f=self.f
        room=f.create()
        f.join(room,f.ada,f.bob)
        owner=self.owner("group_message","owner-root",group_id=room,revision=f.ada.chat.get(room)["revision"],
                         body="Review the token.")["event_id"]
        f.join(room,f.ada,f.cam,"later")
        with f.team.db() as db:
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=?",(room,)).fetchone()[0]
            human=org_people.change(db,f.team.now,dict(action="add",group_id=room,revision=revision,
                    email="pat@example.org",name="Pat Person"),owner="owner@example.org")["id"]
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=?",(room,)).fetchone()[0]
            posted=org_people_chat.post(db,f.team.now,human,dict(group_id=room,revision=revision,
                     body="A private perspective.",request_id="person-post"))["event_id"]
        child=self.owner("group_message","owner-child",group_id=room,revision=f.ada.chat.get(room)["revision"],
                         body="Another token detail.",reply_to=owner)["event_id"]
        f.restart_workspace()
        b=[x["id"] for x in self.replay(f.bob)];c=[x["id"] for x in self.replay(f.cam)]
        self.assertIn(owner,b);self.assertIn(child,b);self.assertIn(posted,b)
        self.assertNotIn(owner,c);self.assertNotIn(child,c);self.assertIn(posted,c)
        f.ada.chat.remove(f.ada.chat.get(room),f.ids["Bob"],operation="remove")
        self.assertNotIn(owner,[x["id"] for x in self.replay(f.bob)])
        f.join(room,f.ada,f.bob,"return")
        self.assertFalse({owner,child,posted}.intersection(x["id"] for x in self.replay(f.bob)))
        later=f.ada.chat.post(f.ada.chat.get(room),"Review the token.",operation="after-return")["event_id"]
        self.assertIn(later,[x["id"] for x in self.replay(f.bob)])

    def test_proven_authorship_never_reopens_held_simulated_private_or_inferred_sources(self):
        f=self.f
        room=f.create();f.join(room,f.ada,f.bob)
        def post(operation):
            return f.ada.chat.post(f.ada.chat.get(room),"Review the token.",operation=operation)["event_id"]
        held=post("held");simulated=post("simulated");inferred=post("inferred");preview=post("preview")
        attached=self.owner("message","media",member_id=f.ids["Bob"],body="Review the token.")["event_id"]
        isolated=self.owner("message","isolate",member_id=f.ids["Bob"],body="Review the token.")["event_id"]
        with f.team.db() as db:
            db.execute("INSERT INTO org_held_events VALUES(?,?)",(held,f.team.now+300))
            db.execute("INSERT INTO org_simulated_events VALUES(?)",(simulated,))
            db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=?",(inferred,))
            org_channel_media.share(db,preview)
            org_arrival_media.mark(db,attached)
            org_personal.isolate(db,isolated,{})
            unproven=store.event(db,f.team.now,"owner","message","Historical report","Review the token.",
                                peer=f.ids["Bob"])
        self.assertFalse({held,simulated,inferred,preview,attached,isolated,unproven}.intersection(
                         x["id"] for x in self.replay(f.bob)))
        # Actual input validation, not a guessed confidentiality word.
        self.assertRaises(ValueError,f.ada.chat.post,f.ada.chat.get(room),
                          "password=syntheticlongcredential123456",operation="rejected")
        latest=post("valid")
        self.assertIn(latest,[x["id"] for x in self.replay(f.bob)])
        with f.team.db() as db:
            # Even a damaged historical row with an explicit receipt cannot
            # make an actual credential-looking assignment eligible.
            db.execute("UPDATE org_events SET body=? WHERE id=?",("password=syntheticlongcredential123456",latest))
        self.assertNotIn(latest,[x["id"] for x in self.replay(f.bob)])


class ExplicitCommunication(Communication,TestCase):
    pass


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class PostgresCommunication(Communication,TestCase):
    fixture=channels.PostgresChannels


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class EncryptedCommunication(TestCase):
    def test_cold_encrypted_slot_recovers_original_after_reply_without_model_context(self):
        from unittest.mock import patch
        from studio import agent_arrival, org_arrivals, pg_workspace
        from studio.agent import Agent
        from studio.agent_postgres import Postgres
        from studio.pg_store import Pool
        from tests import test_peer_placement
        from tests.pg_fixture import pg_pool

        f=test_peer_placement.Placement()
        self.addCleanup(f.doCleanups)
        f.setUp()
        pool=self.enterContext(pg_pool())
        with pool.connection() as pg:
            schema=pg.execute("SELECT current_schema()").fetchone()[0]
        with patch.object(pg_workspace,"_initial_image",return_value=f.path.read_bytes()):
            f.path=pg_workspace.Workspace(pool,None)
            f.service.swarm.db_path=f.path
        key=os.urandom(32)
        a=Agent.create(Postgres(pool,"raw-communication",key),"Ria")
        with f.db() as db:
            invite=org_arrivals.invite(db,f.now,batch=f.batch)
        agent_arrival.join(a,invite,dict(test_peer_placement.PROFILE,name="Ria"),f.exchange)
        f.call(f.decision())
        actor=agent_arrival.call(a,"status",{},f.exchange)["member"]
        def owner(operation,body):
            with f.db() as db:
                version=store.settings(db)["version"]
            return organization.act(f.service.swarm,dict(action="message",request_id=operation,
                         version=version,member_id=actor,body=body),now=f.now)["event_id"]
        text="Can you review the token?"
        original=owner("original",text)
        msg=next(m for m in agent_messages.poll(a,f.exchange)["result"]["messages"] if m["id"]==original)
        agent_messages.deliver(a,original,"Checked the release.",f.exchange,source=msg["source"])
        self.assertEqual(agent_messages.observations(a)["items"],[])
        later=owner("later","A later ordinary question.")
        fresh=Pool(os.environ["STUDIO_TEST_PG_URL"],schema=schema)
        self.addCleanup(fresh.close)
        cold=Agent(Postgres(fresh,"raw-communication",key))
        self.assertEqual(agent_messages.catch_up(cold,f.exchange),"caught_up")
        items=agent_messages.observations(cold, pending=False)["items"]
        old=next(x for x in items if x["id"]==original)
        self.assertEqual(old["text"],text)
        self.assertEqual(agent_observation_turn._body(old)["text"],text)
        self.assertNotIn("withheld",agent_observation_turn._body(old))
        self.assertIn(later,[x["id"] for x in items])
        self.assertEqual(agent_messages.catch_up(cold,f.exchange),"caught_up")
        self.assertEqual(len([x for x in agent_messages.observations(cold, pending=False)["items"] if x["id"]==original]),1)
        agent_messages.consume_observations(cold, [original],retain=False)
        replay=agent_messages.events(cold,f.exchange,after=0)["events"]
        with cold.store(write=True) as db:
            agent_messages._store_observations(db,agent_messages._scope(db),replay,replay=True)
        self.assertNotIn(original,[x["id"] for x in agent_messages.observations(cold, pending=False)["items"]])
        with f.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())


class LinkedCommunication(TestCase):
    """Authorship of a reply cannot expand its voice-derived source history."""
    def fixture(self,cls):
        f=cls()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def replay(self,agent,transport):
        seen=[]
        page=agent_messages.events(agent,transport,after=0,limit=1)
        for _ in range(100):
            seen.extend(v["id"] for v in page["events"])
            if not page["more"]:
                return seen
            page=agent_messages.events(agent,transport,cursor=page["cursor"],limit=1)
        self.fail("Replay did not terminate.")

    def test_unwithdrawn_historical_voice_linked_answer_keeps_semantic_filter(self):
        from studio import org_peer_access, org_voice_followup
        from tests import test_agent_speech_history as speech
        f=self.fixture(speech.Speech)
        actor=f.f.member
        words="What is the current Juniper score?"
        call=f.say(("user",words))
        with f.p.db() as db:
            note=db.execute("SELECT note FROM org_spoken WHERE call=?",(call,)).fetchone()[0]
            grant=org_peer_access.Scope(db,f.p.now,actor).grant
            question=store.event(db,f.p.now,"owner","message",org_voice_followup.SUBJECT,words,peer=actor,notify=True)
            db.execute("""CREATE TABLE org_voice_followups(note INTEGER PRIMARY KEY REFERENCES org_notes(id),
                 message INTEGER NOT NULL REFERENCES org_events(id), grant TEXT NOT NULL,
                 answer INTEGER REFERENCES org_events(id))""")
            db.execute("INSERT INTO org_voice_followups VALUES(?,?,?,NULL)",(note,question,grant))
        msg=next(m for m in agent_messages.poll(f.f.a,f.p.exchange)["result"]["messages"] if m["id"]==question)
        answer=agent_messages.deliver(f.f.a,question,"Review the token.",f.p.exchange,source=msg["source"])["result"]["event"]
        seen=self.replay(f.f.a,f.p.exchange)
        self.assertIn(question,seen)
        self.assertNotIn(answer,seen)

    def test_ended_meet_typed_source_answer_keeps_semantic_filter(self):
        from studio import cloud_voice
        from tests import test_independent_voice as calls
        f=self.fixture(calls.IndependentVoice)
        visit,_=f.admitted()
        actor=f.team.agent
        ref=f.messages()["meet"]["reference"]
        question=f.send("Please check this build.",meet_reference=ref)
        cloud_voice.end(f.service,visit.ticket,departed=True)
        msg=next(m for m in agent_messages.poll(actor,f.team.exchange)["result"]["messages"] if m["id"]==question)
        answer=agent_messages.deliver(actor,question,"Review the token.",f.team.exchange,source=msg["source"])["result"]["event"]
        with f.team.db() as db:
            self.assertTrue(db.execute("SELECT 1 FROM org_meet_chat WHERE message=?",(question,)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_meet_chat WHERE message=?",(answer,)).fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM org_arrival_mail WHERE event=?",(answer,)).fetchone())
        seen=self.replay(actor,f.team.exchange)
        self.assertIn(question,seen)
        self.assertNotIn(answer,seen)
