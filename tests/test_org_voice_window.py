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
