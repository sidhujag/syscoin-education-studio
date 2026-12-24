"""Read existing personal voice notes without replaying every recorded call."""
from unittest import TestCase

from studio import org_spoken, org_store as store, org_voice_recall as recall
from tests import test_org_dialogue as fixtures


class VoiceWindow(TestCase):
    def setUp(self):
        d=fixtures.Dialogue()
        self.addCleanup(d.doCleanups)
        d.setUp()
        self.db,self.now=d.db,d.now
        org_spoken.install(self.db)

    def speak(self,actor,ticket,start,times):
        who=store.member(self.db,actor)
        call=self.db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,
            status,revision,deployment) VALUES(?,?,'Studio call',?,?,?,'ended',1,'offline')
            RETURNING *""",(ticket,actor,who["sector"],start,start+1800)).fetchone()
        for i in range(0,len(times),20):
            lines=[dict(id=f"line-{t}",role="assistant",text=f"{ticket} phrase {t}",
                        to=t+50,**{"from":t}) for t in times[i:i+20]]
            self.assertEqual(org_spoken.write(self.db,call,who,lines,self.now),len(lines))

    def test_hosted_performance_is_optional_ordered_and_member_scoped(self):
        from studio import org_affect
        db,now=self.db,self.now
        actor="coordinator"
        def turn():
            return db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,finished_at)
                    VALUES(?,0,?,?,'local','completed',?)""",(actor,now-5,now+5,now)).lastrowid
        first,second=turn(),turn()
        style=dict(speaking=["animated expressions"],listening=["calm","gentle head nods"],expressivity=.9)
        saved=dict(speaking="animated expressions",listening="calm, gentle head nods",expressivity=.9)
        org_affect.save_performance(db,actor,second,style)
        org_affect.save_performance(db,actor,first,dict(style,expressivity=.1))
        org_affect.save_performance(db,"protocol",second,style)
        org_affect.save_performance(db,actor,turn(),dict(style,listening=["like when Chloe’s cancer returned"]))
        self.assertEqual(org_affect.performance(db,actor),saved)
        self.assertIsNone(org_affect.performance(db,"protocol"))
        ctx={}
        org_affect.attach(db,actor,now,ctx)
        self.assertEqual(ctx["performance"],saved)

    def test_same_second_mood_changes_follow_note_and_turn_order_across_retries(self):
        from studio import org_affect
        from tests.historical_workspace_fixture import voice_note
        db,now=self.db,self.now
        self.speak("coordinator","mood",now-5,[])
        call=db.execute("SELECT * FROM org_calls WHERE ticket='mood'").fetchone()
        who=store.member(db,"coordinator")

        def typed(feeling,turn=None):
            if turn is None:
                turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,finished_at)
                    VALUES(?,0,?,?,'local','completed',?)""",(who["id"],now-5,now+5,now)).lastrowid
            org_affect.save(db,who["id"],turn,now,feeling)
            return turn

        def spoken(key,feeling):
            return voice_note(db,call,who,now,key,"Review draft "+key,feeling)

        def current():
            context={}
            org_affect.attach(db,who["id"],now,context)
            return context.get("recent_mood",{}).get("feeling")

        first=typed("concerned")
        answer=spoken("one","warm")
        typed("concerned",first)
        self.assertEqual(current(),"warm")
        typed("reflective")
        # A historical receipt can be read again without creating a newer note.
        import json
        old=json.loads(db.execute("SELECT result FROM org_voice_tools WHERE call=? AND request='one'",
                                  (call["id"],)).fetchone()[0])
        self.assertEqual(old["note"],answer)
        self.assertEqual(current(),"reflective")
        spoken("two","neutral")
        self.assertIsNone(current())
        typed("playful")
        spoken("three","")
        self.assertEqual(current(),"playful")

    def test_order_recheck_and_scope_on_existing_notes(self):
        self.speak("auxpow","first",self.now-400,[400,250,800])
        self.speak("auxpow","second",self.now-400,[120])
        self.speak("protocol","other",self.now-1,[250])
        previous=recall.rows(self.db,"auxpow",self.now)
        self.assertEqual([r["text"] for r in previous],
                         ["second phrase 120","first phrase 800","first phrase 400","first phrase 250"])
        self.assertFalse(recall.current(self.db,"protocol",previous,self.now))
        self.speak("auxpow","third",self.now-200,range(0,80000,1000))
        self.assertEqual(len(recall.rows(self.db,"auxpow",self.now)),64)
        self.assertTrue(recall.current(self.db,"auxpow",previous,self.now))
        self.db.execute("UPDATE org_notes SET withdrawn_at=? WHERE id=?",(self.now,previous[1]["id"]))
        self.assertFalse(recall.current(self.db,"auxpow",previous,self.now))
        self.assertTrue(recall.current(self.db,"auxpow",previous[2:],self.now))

    def test_read_only_window_and_exact_validation_use_personal_index(self):
        def measured(fn):
            steps=0
            def counter():
                nonlocal steps
                steps+=1
                return 0
            self.db.execute("PRAGMA query_only=ON")
            self.db.set_progress_handler(counter,50)
            try:
                self.assertTrue(fn())
            finally:
                self.db.set_progress_handler(None,0)
                self.db.execute("PRAGMA query_only=OFF")
            return steps

        def cost():
            return (measured(lambda:recall.rows(self.db,"auxpow",self.now)),
                    measured(lambda:recall.current(self.db,"auxpow",first,self.now)))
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
