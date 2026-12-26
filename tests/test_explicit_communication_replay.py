"""Raw authored communication is not model-facing lexical history."""
import os
import json
import psycopg
from unittest import TestCase

from studio import (agent_messages, agent_observation_turn, organization, org_agent_history,
                    org_arrival_media, org_channel_media, org_chat, org_people, org_people_chat,
                    org_personal, org_replies, org_task_threads, org_store as store)
from tests import test_agent_chat as channels
from tests.native_signed_checks import advance_identity, measured, relations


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

    def test_exact_receipt_provenance_ignores_unrelated_retained_history(self):
        f = self.f
        now = f.team.now
        room = f.ada.chat.create("Current packaging",operation="indexed-room")["group_id"]
        f.join(room,f.ada,f.bob)
        group = f.ada.chat.post(f.ada.chat.get(room),"Review the token.",operation="indexed-group")["event_id"]
        peer = f.ada.post(f.ids["lead"],"Review the token.",operation="indexed-fyi",needs_reply=False)["result"]["event"]
        owner = self.owner("message","indexed-owner",member_id=f.ids["Bob"],body="Can you review the token?")["event_id"]
        for client,key,answer in ((f.lead,peer,""),(f.bob,owner,"I checked the release.")):
            item = next(m for m in client.inbox()["result"]["messages"] if m["id"]==key)
            agent_messages.deliver(client,key,answer,f.team.exchange,source=item["source"])
        other_room = f.ada.chat.create("Independent packaging",operation="archive-room")["group_id"]
        f.join(other_room,f.ada,f.cam,"archive-join")
        other_group = f.ada.chat.post(f.ada.chat.get(other_room),"A local reference.",operation="archive-group")["event_id"]
        other_peer = f.ada.post(f.ids["Bob"],"Another local reference.",operation="archive-peer",needs_reply=False)["result"]["event"]
        other_owner = self.owner("message","archive-owner",member_id=f.ids["Cam"],body="Another ordinary question.")["event_id"]

        def measure(client,actor,event):
            def measure(db,call):
                ticks = []
                with measured(db,work=ticks):
                    result = call()
                return result,sum(ticks)
            with store.database(f.team.path) as db:
                app = db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed' ORDER BY id DESC LIMIT 1",(actor,)).fetchone()
                direct = measure(db,lambda:org_task_threads._messages(db,now,actor,{event},history=True,wire=True))
                page = measure(db,lambda:org_agent_history.events(db,now,app,dict(after=event-1,limit=1))["events"])
            self.assertIn(event,direct[0])
            self.assertEqual([r["id"] for r in page[0]],[event])
            self.assertEqual(client.events(after=event-1,limit=1)["events"],page[0])
            return direct,page
        targets = ((f.bob,f.ids["Bob"],group),(f.lead,f.ids["lead"],peer),(f.bob,f.ids["Bob"],owner))
        small = [measure(*target) for target in targets]
        def copy_events(db,event):
            source = db.execute("SELECT member_id,peer_id,kind FROM org_events WHERE id=%s",(event,)).fetchone()
            thread = db.execute("SELECT thread FROM org_chat_log WHERE event_id=%s",(event,)).fetchone()[0]
            start = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            ids = list(range(start+1,start+12001))
            db.executemany("""INSERT INTO org_events(id,member_id,peer_id,kind,title,body,created_at)
                VALUES(%s,%s,%s,%s, 'Former notes','Synthetic archive reference.',%s)""",
                ((key,*tuple(source),now) for key in ids))
            advance_identity(db,"org_events")
            db.executemany("INSERT INTO org_chat_log(event_id,thread,inferred) VALUES(%s,%s,0)",((key,thread) for key in ids))
            return ids
        with f.team.db() as db:
            receipt = db.execute("""SELECT applicant,checksum FROM org_arrival_receipts WHERE action='chat'
                AND (result::jsonb->>'event_id')::bigint=%s""",(other_group,)).fetchone()
            db.executemany("INSERT INTO org_arrival_receipts VALUES(%s,%s,%s,%s,%s)",
                ((receipt["applicant"],"chat",f"archive-chat-{key}",receipt["checksum"],json.dumps({"event_id":key}))
                 for key in copy_events(db,other_group)))
            receipt = db.execute("SELECT applicant,checksum FROM org_arrival_mail WHERE event=%s",(other_peer,)).fetchone()
            db.executemany("INSERT INTO org_arrival_mail VALUES(%s,%s,%s,%s)",
                ((receipt["applicant"],f"post:archive-{key}",receipt["checksum"],key)
                 for key in copy_events(db,other_peer)))
            receipt = db.execute("SELECT digest FROM org_receipts WHERE request_id='archive-owner'").fetchone()
            db.executemany("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",
                ((f"archive-owner-{key}",receipt["digest"],json.dumps({"event_id":key}),now)
                 for key in copy_events(db,other_owner)))
        for target,before,margin in zip(targets,small,(250,40,100)):
            after = measure(*target)
            self.assertEqual(after[0][0],before[0][0])
            self.assertEqual(after[1][0],before[1][0])
            self.assertLessEqual(after[0][1],before[0][1]+20)
            self.assertLessEqual(after[1][1],before[1][1]+margin)
        indexes = ("org_arrival_chat_receipt_event","org_arrival_mail_event","org_owner_receipt_event")
        with f.team.db() as db:
            for index in indexes:
                db.execute(f"DROP INDEX {index}")
        for target,before in zip(targets,small):
            after = measure(*target)
            self.assertEqual((after[0][0],after[1][0]),(before[0][0],before[1][0]))
        def installed():
            with store.database(f.team.path) as db:
                return set(relations(db,"i")).intersection(indexes)
        self.assertFalse(installed())
        f.ada.chat.post(f.ada.chat.get(room),"A new current post.",operation="reinstall-group")
        f.ada.post(f.ids["lead"],"A new current handoff.",operation="reinstall-peer",needs_reply=False)
        self.owner("message","reinstall-owner",member_id=f.ids["Cam"],body="A new current question.")
        self.assertEqual(installed(),set(indexes))
        for target,before in zip(targets,small):
            after = measure(*target)
            self.assertEqual((after[0][0],after[1][0]),(before[0][0],before[1][0]))

    def test_exact_receipt_indexes_roll_back_with_the_original_write(self):
        f = self.f
        room = f.ada.chat.create("Packaging review",operation="receipt-room")["group_id"]
        f.join(room,f.ada,f.bob)
        f.ada.chat.post(f.ada.chat.get(room),"A current post.",operation="first-indexed")
        f.ada.post(f.ids["lead"],"A current handoff.",operation="first-mail",needs_reply=False)
        self.owner("message","first-owner",member_id=f.ids["Cam"],body="A current question.")
        cases = (
            ("org_arrival_chat_receipt_event","org_arrival_receipts","NEW.action='chat' AND NEW.operation='rollback-group'",
             lambda:f.ada.chat.post(f.ada.chat.get(room),"A retryable post.",operation="rollback-group"),"action='chat' AND operation='rollback-group'"),
            ("org_arrival_mail_event","org_arrival_mail","NEW.operation='post:rollback-mail'",
             lambda:f.ada.post(f.ids["lead"],"A retryable handoff.",operation="rollback-mail",needs_reply=False),"operation='post:rollback-mail'"),
            ("org_owner_receipt_event","org_receipts","NEW.request_id='rollback-owner'",
             lambda:self.owner("message","rollback-owner",member_id=f.ids["Cam"],body="A retryable question."),"request_id='rollback-owner'"))
        for index,table,condition,invoke,where in cases:
            with self.subTest(index=index):
                with f.team.db() as db:
                    before = db.execute("SELECT count(*) FROM org_events").fetchone()[0]
                    db.execute(f"DROP INDEX {index}")
                    db.execute("""CREATE OR REPLACE FUNCTION synthetic_receipt_rollback_fn() RETURNS trigger
                        LANGUAGE plpgsql AS $$ BEGIN
                            RAISE EXCEPTION 'Fixture receipt rollback' USING ERRCODE='23514';
                        END $$""")
                    db.execute(f"""CREATE TRIGGER synthetic_receipt_rollback BEFORE INSERT ON {table}
                        FOR EACH ROW WHEN ({condition}) EXECUTE FUNCTION synthetic_receipt_rollback_fn()""")
                with self.assertRaises(psycopg.IntegrityError):
                    invoke()
                with f.team.db() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM org_events").fetchone()[0],before)
                    self.assertFalse(index in relations(db,"i"))
                    self.assertFalse(db.execute(f"SELECT 1 FROM {table} WHERE {where}").fetchone())
                    db.execute(f"DROP TRIGGER synthetic_receipt_rollback ON {table}")
                invoke()
                with store.database(f.team.path) as db:
                    self.assertTrue(index in relations(db,"i"))
                    self.assertEqual(db.execute(f"SELECT count(*) FROM {table} WHERE {where}").fetchone()[0],1)

    def test_owner_receipt_index_repairs_only_on_new_admitted_event(self):
        f=self.f
        index="org_owner_receipt_event"
        with f.team.db() as db:
            version=store.settings(db)["version"]
        request=dict(action="message",request_id="owner-index-original",version=version,
                     member_id=f.ids["Cam"],body="A current question.")
        def invoke(data):
            return organization.act(f.team.service.swarm,data,now=f.team.now)
        original=invoke(request)
        with f.team.db() as db:
            db.execute(f"DROP INDEX {index}")
            before=db.execute("SELECT count(*) FROM org_events").fetchone()[0]
        self.assertEqual(invoke(request),original)
        with self.assertRaises(store.Conflict):
            invoke(dict(request,request_id="owner-index-denied",version=version-1))
        with store.database(f.team.path) as db:
            self.assertNotIn(index,relations(db,"i"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_events").fetchone()[0],before)
            self.assertFalse(db.execute("SELECT 1 FROM org_receipts WHERE request_id='owner-index-denied'").fetchone())
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
        accepted=self.owner("message","owner-index-accepted",member_id=f.ids["Cam"],
                            body="A new current question.")
        self.assertNotEqual(accepted["event_id"],original["event_id"])
        with store.database(f.team.path) as db:
            self.assertIn(index,relations(db,"i"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_events").fetchone()[0],before+1)
        self.assertIn(accepted["event_id"],[event["id"] for event in self.replay(f.cam)])
        self.assertNotIn(accepted["event_id"],[event["id"] for event in self.replay(f.bob)])

    def test_owner_and_verified_person_posts_still_require_exact_branch_and_current_stay(self):
        f=self.f
        room=f.create()
        f.join(room,f.ada,f.bob)
        owner=self.owner("group_message","owner-root",group_id=room,revision=f.ada.chat.get(room)["revision"],
                         body="Review the token.")["event_id"]
        f.join(room,f.ada,f.cam,"later")
        with f.team.db() as db:
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            human=org_people.change(db,f.team.now,dict(action="add",group_id=room,revision=revision,
                    email="pat@example.org",name="Pat Person"),owner="owner@example.org")["id"]
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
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
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(held,f.team.now+300))
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(simulated,))
            db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=%s",(inferred,))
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
            db.execute("UPDATE org_events SET body=%s WHERE id=%s",("password=syntheticlongcredential123456",latest))
        self.assertNotIn(latest,[x["id"] for x in self.replay(f.bob)])


class ExplicitCommunication(Communication,TestCase):
    pass


class EncryptedCommunication(TestCase):
    def test_cold_encrypted_slot_recovers_original_after_reply_without_model_context(self):
        from studio import agent_arrival, org_arrivals
        from studio.agent import Agent
        from studio.agent_postgres import Postgres
        from studio.pg_store import Pool
        from tests import test_peer_placement

        f=test_peer_placement.Placement()
        self.addCleanup(f.doCleanups)
        f.setUp()
        pool=f.path.pool
        with pool.connection() as pg:
            schema=pg.execute("SELECT current_schema()").fetchone()[0]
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
        fresh=Pool(pool.fixture_dsn,schema=schema)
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
            note=db.execute("SELECT note FROM org_spoken WHERE call=%s",(call,)).fetchone()[0]
            grant=org_peer_access.Scope(db,f.p.now,actor).grant
            question=store.event(db,f.p.now,"owner","message",org_voice_followup.SUBJECT,words,peer=actor,notify=True)
            db.execute("""CREATE TABLE org_voice_followups(note INTEGER PRIMARY KEY REFERENCES org_notes(id),
                 message INTEGER NOT NULL REFERENCES org_events(id), grant TEXT NOT NULL,
                 answer INTEGER REFERENCES org_events(id))""")
            db.execute("INSERT INTO org_voice_followups VALUES(%s,%s,%s,NULL)",(note,question,grant))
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
            self.assertTrue(db.execute("SELECT 1 FROM org_meet_chat WHERE message=%s",(question,)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_meet_chat WHERE message=%s",(answer,)).fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM org_arrival_mail WHERE event=%s",(answer,)).fetchone())
        seen=self.replay(actor,f.team.exchange)
        self.assertIn(question,seen)
        self.assertNotIn(answer,seen)
