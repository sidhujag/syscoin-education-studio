"""Read existing personal voice notes without replaying every recorded call."""
from contextlib import ExitStack
from unittest import TestCase

from studio import org_spoken, org_store as store, org_voice_recall as recall
from tests.historical_workspace_fixture import History
from tests.native_pg_metrics import measure_reads


class VoiceWindow(TestCase):
    def setUp(self):
        f=History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.path,self.now=f.path,f.now
        self.writes=ExitStack()
        self.addCleanup(self.writes.close)
        self.writer()
        org_spoken.install(self.db)

    def writer(self):
        self.db=self.writes.enter_context(store.database(self.path,write=True))

    def speak(self,actor,ticket,start,times):
        who=store.member(self.db,actor)
        call=self.db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,
            status,revision,deployment) VALUES(%s,%s,'Studio call',%s,%s,%s,'ended',1,'offline')
            RETURNING *""",(ticket,actor,who["sector"],start,start+1800)).fetchone()
        for i in range(0,len(times),20):
            lines=[dict(id=f"line-{t}",role="assistant",text=f"{ticket} phrase {t}",
                        to=t+50,**{"from":t}) for t in times[i:i+20]]
            self.assertEqual(org_spoken.write(self.db,call,who,lines,self.now),len(lines))

    def test_archived_private_performance_does_not_become_current_public_direction(self):
        # The historic preference is not a Studio-owned current renderer
        # directive. The actor-local equivalent is covered by
        # test_agent_memory_mail.test_performance_reflection_commits_only_on_matching_reply_without_sharing_private_context.
        from studio import cloud_voice, org_appearance
        db,now=self.db,self.now
        actor="coordinator"
        turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,finished_at)
                            VALUES(%s,0,%s,%s,'local','completed',%s) RETURNING id""",(actor,now-5,now+5,now)).fetchone()[0]
        db.execute("""CREATE TABLE org_member_performance(
            member_id TEXT PRIMARY KEY REFERENCES org_members(id),turn_id BIGINT REFERENCES org_turns(id),style TEXT NOT NULL)""")
        saved=dict(speaking="animated expressions",listening="calm, gentle head nods",expressivity=.9)
        db.execute("INSERT INTO org_member_performance VALUES(%s,%s,%s)",(actor,turn,store.compact(saved)))
        original=tuple(db.execute("SELECT * FROM org_member_performance").fetchone())
        self.assertIsNone(org_appearance.performance(db,actor))
        self.assertIsNone(org_appearance.performance(db,"protocol"))
        for member in (actor,"protocol"):
            packet=cloud_voice._status(db,store.member(db,member),now)
            self.assertNotIn("animated expressions",str(packet))
            self.assertNotIn("recent_mood",str(packet))
        self.assertEqual(tuple(db.execute("SELECT * FROM org_member_performance").fetchone()),original)

    def test_same_second_historical_receipts_preserve_order_without_restoring_hosted_mood(self):
        # Retain old receipt identity and the raw archived chronology, but
        # current voice status must not import this private historic mood.
        # Agent-local ordering and replay tests are in test_agent_memory_mail.
        import json
        from studio import cloud_voice
        from tests.historical_workspace_fixture import voice_note
        db,now=self.db,self.now
        self.speak("coordinator","mood",now-5,[])
        call=db.execute("SELECT * FROM org_calls WHERE ticket='mood'").fetchone()
        who=store.member(db,"coordinator")
        db.execute("""CREATE TABLE org_delivery_style(
            turn_id BIGINT PRIMARY KEY REFERENCES org_turns(id),
            member_id TEXT NOT NULL REFERENCES org_members(id), at BIGINT NOT NULL,
            feeling TEXT NOT NULL, through_note BIGINT)""")
        db.execute("CREATE INDEX org_delivery_member ON org_delivery_style(member_id,turn_id DESC)")

        def typed(feeling):
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,finished_at)
                VALUES(%s,0,%s,%s,'local','completed',%s) RETURNING id""",(who["id"],now-5,now+5,now)).fetchone()[0]
            db.execute("""INSERT INTO org_delivery_style VALUES(%s,%s,%s,%s,coalesce((SELECT max(id) FROM org_notes),0))""",
                       (turn,who["id"],now,feeling))
            return turn

        first=typed("concerned")
        answer=voice_note(db,call,who,now,"one","Review draft one","warm")
        second=typed("reflective")
        original=[tuple(row) for row in db.execute("SELECT * FROM org_delivery_style ORDER BY turn_id")]
        self.assertLess(original[0][-1],answer)
        self.assertEqual(original[1][-1],answer)
        old=json.loads(db.execute("SELECT result FROM org_voice_tools WHERE call=%s AND request='one'",
                                  (call["id"],)).fetchone()[0])
        self.assertEqual(old["note"],answer)
        self.assertEqual(old["feeling"],"warm")
        neutral=voice_note(db,call,who,now,"two","Review draft two","neutral")
        third=typed("playful")
        empty=voice_note(db,call,who,now,"three","Review draft three","")
        original.append(tuple(db.execute("SELECT * FROM org_delivery_style WHERE turn_id=%s",(third,)).fetchone()))
        self.assertEqual(original[-1][-1],neutral)
        self.assertGreater(empty,neutral)
        receipts=[json.loads(row[0]) for row in db.execute(
            "SELECT result FROM org_voice_tools WHERE call=%s ORDER BY (result::jsonb->>'note')::bigint",(call["id"],))]
        self.assertEqual([(r["note"],r.get("feeling")) for r in receipts],
                         [(answer,"warm"),(neutral,"neutral"),(empty,None)])
        for member in ("coordinator","protocol"):
            packet=cloud_voice._status(db,store.member(db,member),now)
            self.assertNotIn("recent_mood",str(packet))
            self.assertNotIn("reflective",str(packet))
        self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM org_delivery_style ORDER BY turn_id")],original)
        self.assertEqual([r[0] for r in original],[first,second,third])

    def test_order_recheck_and_scope_on_existing_notes(self):
        self.speak("auxpow","first",self.now-400,[400,250,800])
        self.speak("auxpow","second",self.now-400,[120])
        self.speak("protocol","other",self.now-1,[250])
        previous=recall.rows(self.db,"auxpow",self.now)
        self.assertEqual([r["text"] for r in previous],
                         ["second phrase 120","first phrase 800","first phrase 400","first phrase 250"])
        self.assertFalse(recall.current(self.db,"protocol",previous,self.now))
        self.assertTrue(recall.current(self.db,"auxpow",previous+previous[:1],self.now))
        self.assertFalse(recall.current(self.db,"auxpow",[dict(previous[0],id=2**63-1)],self.now))
        self.speak("auxpow","third",self.now-200,range(0,80000,1000))
        self.assertEqual(len(recall.rows(self.db,"auxpow",self.now)),64)
        self.assertTrue(recall.current(self.db,"auxpow",previous,self.now))
        self.db.execute("UPDATE org_notes SET withdrawn_at=%s WHERE id=%s",(self.now,previous[1]["id"]))
        self.assertFalse(recall.current(self.db,"auxpow",previous,self.now))
        self.assertTrue(recall.current(self.db,"auxpow",previous[2:],self.now))

    def test_read_only_window_and_exact_validation_use_personal_index(self):
        def cost():
            # Commit only this synthetic writer before taking a genuine
            # server-enforced read-only snapshot of the same native schema.
            self.writes.close()
            with store.database(self.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                def measured(fn):
                    with measure_reads() as work:
                        self.assertTrue(fn())
                    return work.blocks
                value=(measured(lambda:recall.rows(db,"auxpow",self.now)),
                       measured(lambda:recall.current(db,"auxpow",first,self.now)))
            self.writer()
            return value
        self.speak("auxpow","opening",self.now-5000,[100,200])
        first=recall.rows(self.db,"auxpow",self.now)
        self.assertEqual(len(first),2)
        for i in range(8):
            self.speak("auxpow",f"call-{i}",self.now-4200+500*i,range(0,400000,1000))
            if not i:
                before=cost()
        for small,large in zip(before,cost()):
            self.assertGreater(small,0)
            self.assertLess(large,small*2)

    def test_timestamp_boundary_keeps_exact_call_and_fragment_order(self):
        self.speak("auxpow","first",self.now-400,range(80))
        self.speak("auxpow","second",self.now-400,[*range(179,99,-1),1100])
        self.speak("protocol","other",self.now-399,[1100])
        rows=recall.rows(self.db,"auxpow",self.now)
        expected=["second phrase 1100"]+[f"second phrase {i}" for i in range(179,116,-1)]
        self.assertEqual([r["text"] for r in rows],expected)
        self.assertTrue(recall.current(self.db,"auxpow",rows,self.now))
        self.assertFalse(recall.current(self.db,"protocol",rows,self.now))
        self.db.execute("UPDATE org_notes SET withdrawn_at=%s WHERE id=%s",(self.now,rows[1]["id"]))
        self.assertFalse(recall.current(self.db,"auxpow",rows,self.now))
        self.assertTrue(recall.current(self.db,"auxpow",rows[:1]+rows[2:],self.now))
        self.assertEqual([r["text"] for r in recall.rows(self.db,"auxpow",self.now)],
                         expected[:1]+expected[2:]+["second phrase 116"])
