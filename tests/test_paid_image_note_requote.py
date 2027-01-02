"""Signed, synthetic private work. Reprice when the agent changes the working note before image dispatch."""
from unittest import TestCase
from unittest.mock import patch
from studio import agent_local, agent_model_pool
from tests import test_paid_continuation_room as fixtures
from tests.borrowed_fixture import setup_fixture

LONG = "".join(f'Item {i}: "tool" says "check"\n' for i in range(34))
SHORT = "Keep proposals concise."
class PrivateEdit(TestCase):
    first=fixtures.OwnedContinuationMoney.first
    finish=fixtures.OwnedContinuationMoney.finish
    quoted_review=fixtures.OwnedContinuationMoney.quoted_review
    def prepare(self):
        f=setup_fixture(self,fixtures.OwnedActions())
        from studio import agent_notepad
        f.staff.memory(enabled=True)
        with f.staff.store(write=True) as db:
            agent_notepad.write(db,f.staff.actor,dict(text="Plan"),now=agent_local.now())
        f.staff.memory(core=[agent_notepad.ID])
        return f
    def exercise(self,stage,*,text=LONG,alternate=True,extra=0):
        broad=self.prepare()
        cfg=dict(switch=alternate,next_rate=1000)
        goal,amount=self.first(broad,goal_budget=200000,**cfg)
        normal,(quote,_)=self.quoted_review(broad,goal)
        self.assertEqual(normal["state"],"completed")
        f=self.prepare()
        limit=amount+fixtures.PROFILE["reserve_micros"]+quote+extra
        goal,actual=self.first(f,goal_budget=limit,**cfg)
        def update():
            from studio import agent_notepad
            with f.staff.store(write=True) as db:
                agent_notepad.write(db,f.staff.actor,dict(text=text),now=agent_local.now())
        sent=[]
        def provider(cap,prompt,key,**kw):
            if stage=="at_dispatch":update()
            if not kw["before_send"]():
                raise agent_model_pool.Refused("Unavailable before dispatch.")
            sent.append(True)
            if stage=="after_dispatch":update()
            return f.second,(20,100,10)
        f.provider.side_effect=provider
        if stage=="before_reserve":update()
        current=self.finish(f,goal)[-1]
        retry=current
        if current["state"]!="completed":
            with patch.object(agent_local,"now",return_value=agent_local.now()+86430):
                retry=fixtures.Agent(f.staff.path).run(goal=goal,steps=1)
        print("STAGE",stage,"bytes",len(text.encode()),"alternate",alternate,"initial",actual,"quote",quote,
              "limit",limit,"sent",len(sent),"states",current["state"],retry["state"],
              "ledger",fixtures.ledger(f,goal),"reason",current.get("reason"),flush=True)
        self.assertEqual(f.client.status()["canonical"]["sha256"],f.canonical["sha256"])
        rows=fixtures.ledger(f,goal)
        assets=[r for r in rows if r["kind"]=="asset"]
        if stage=="after_dispatch":
            self.assertEqual(len(sent),1)
            asset,=assets
            self.assertEqual(asset["state"],"completed")
            self.assertEqual(asset["reserve"],fixtures.PROFILE["reserve_micros"])
            return
        self.assertEqual(current["state"],"completed")
        expected=int(stage=="stable" or extra>0 or text==SHORT)
        self.assertEqual(len(sent),expected)
        if expected:
            asset,=assets
            self.assertEqual(asset["state"],"completed")
            self.assertEqual(asset["reserve"],fixtures.PROFILE["reserve_micros"])
        elif stage=="at_dispatch":
            asset,=assets
            self.assertEqual((asset["state"],asset["cost"],asset["reserve"]),("failed",0,0))
        else:
            self.assertFalse(assets)
        calls=f.provider.call_count
        self.assertEqual(fixtures.Agent(f.staff.path).run(goal=goal,steps=1)["state"],"completed")
        self.assertEqual(f.provider.call_count,calls)
    def test_changed(self):self.exercise("at_dispatch")
    def test_same_model(self):self.exercise("at_dispatch",alternate=False)
    def test_earlier(self):self.exercise("before_reserve")
    def test_stable(self):self.exercise("stable")
    def test_room(self):self.exercise("at_dispatch",extra=10000)
    def test_after(self):self.exercise("after_dispatch")

class ImageReceiptBoundary(TestCase):
    def test_confirmed_pre_post_refusal_releases_only_reserve(self):
        from tests.test_agent_image import ImageTool,ROUTE,PROFILE
        from studio import agent_inference as ai
        from unittest.mock import MagicMock
        case=setup_fixture(self,ImageTool())
        cap,=case.options()
        conn=MagicMock()
        def revoke():
            with case.agent.store(write=True) as db:
                ai.revoke(db,case.agent.actor,ROUTE)
        conn.connect.side_effect=revoke
        with patch("http.client.HTTPSConnection",return_value=conn):
            original=case.generate("actual-pre-post-refusal",capability=cap)
            self.assertEqual((original["state"],original["cost_micros"]),("failed",0))
            self.assertEqual(case.generate("actual-pre-post-refusal",capability=cap),original)
        conn.connect.assert_called_once()
        conn.request.assert_not_called()
        with case.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT reserve,cost,state FROM agent_model_runs WHERE request_id='actual-pre-post-refusal'").fetchone()),(0,0,"failed"))

    def test_attempted_post_loss_keeps_exact_original_reserve(self):
        from tests.test_agent_image import ImageTool,PROFILE
        from unittest.mock import MagicMock
        case=setup_fixture(self,ImageTool())
        cap,=case.options()
        conn=MagicMock()
        conn.request.side_effect=OSError("Synthetic transmission lost")
        with patch("http.client.HTTPSConnection",return_value=conn):
            original=case.generate("actual-post-unknown",capability=cap)
            self.assertEqual((original["state"],original["cost_micros"]),("unknown",None))
            self.assertEqual(case.generate("actual-post-unknown",capability=cap),original)
        conn.connect.assert_called_once()
        conn.request.assert_called_once()
        with case.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT reserve,cost,state FROM agent_model_runs WHERE request_id='actual-post-unknown'").fetchone()),(PROFILE["reserve_micros"],None,"unknown"))

class MemoryEdit(TestCase):
    first=fixtures.OwnedContinuationMoney.first
    finish=fixtures.OwnedContinuationMoney.finish
    quoted_review=fixtures.OwnedContinuationMoney.quoted_review
    def prepare(self):
        f=setup_fixture(self,fixtures.OwnedActions())
        from studio import agent_notepad
        f.staff.memory(enabled=True)
        with f.staff.store(write=True) as db:
            agent_notepad.write(db,f.staff.actor,dict(text="Plan"),now=agent_local.now())
        f.staff.memory(core=[agent_notepad.ID])
        return f
    def exercise(self,stage,*,text=LONG,alternate=True,extra=0):
        broad=self.prepare()
        cfg=dict(switch=alternate,next_rate=1000)
        goal,amount=self.first(broad,goal_budget=200000,**cfg)
        normal,(quote,_)=self.quoted_review(broad,goal)
        self.assertEqual(normal["state"],"completed")
        f=self.prepare()
        limit=amount+fixtures.PROFILE["reserve_micros"]+quote+extra
        goal,actual=self.first(f,goal_budget=limit,**cfg)
        def update():
            nonlocal text
            text=("Please spell out the details in each outfit comparison. "*20).strip()
            if self.variant=="profile":f.staff.memory(profile=text)
            if self.variant=="core":f.staff.memory(core=[f.staff.remember("Outfit details. "+text)])
            if self.variant=="idle":f.staff.goal(text)
            if self.variant=="active":
                key=f.staff.goal(text)
                from studio import agent_iterative
                with f.staff.store(write=True) as db:
                    self.assertTrue(agent_iterative.arm_claim(db,key,"synthetic-worker"))
                    db.execute("UPDATE goals SET lease=?,deadline=? WHERE id=?",("synthetic-worker",agent_local.now()+300,key))
            if self.variant=="four":
                f.staff.memory(core=[f.staff.remember(f"Outfit guide {i} for reviewers. "+text) for i in range(4)])
            print(self.variant,flush=True)
        sent=[]
        def provider(cap,prompt,key,**kw):
            if stage=="at_dispatch":update()
            if not kw["before_send"]():
                raise agent_model_pool.Refused("Unavailable before dispatch.")
            sent.append(True)
            if stage=="after_dispatch":update()
            return f.second,(20,100,10)
        f.provider.side_effect=provider
        if stage=="before_reserve":update()
        current=self.finish(f,goal)[-1]
        retry=current
        if current["state"]!="completed":
            with patch.object(agent_local,"now",return_value=agent_local.now()+86430):
                retry=fixtures.Agent(f.staff.path).run(goal=goal,steps=1)
        print("STAGE",stage,"bytes",len(text.encode()),"alternate",alternate,"initial",actual,"quote",quote,
              "limit",limit,"sent",len(sent),"states",current["state"],retry["state"],
              "ledger",fixtures.ledger(f,goal),"reason",current.get("reason"),flush=True)
        self.assertEqual(f.client.status()["canonical"]["sha256"],f.canonical["sha256"])
        self.assertLessEqual(len(sent),1)
        if self.variant in ("none","idle") or extra:self.assertEqual(len(sent),1)
        if stage=="at_dispatch" and self.variant in ("profile","four") and not extra:
            self.assertEqual(len(sent),0)
        self.assertEqual(current["state"],"completed")
        if not sent:self.assertTrue(all(row["reserve"]==0 for row in fixtures.ledger(f,goal) if row["kind"]=="asset"))
    def test_profile(self):self.variant="profile";self.exercise("at_dispatch")
    def test_core(self):self.variant="core";self.exercise("at_dispatch")
    def test_active(self):self.variant="active";self.exercise("at_dispatch")
    def test_idle(self):self.variant="idle";self.exercise("at_dispatch")
    def test_static(self):self.variant="none";self.exercise("at_dispatch")
    def test_before(self):self.variant="active";self.exercise("before_reserve")
    def test_profile_room(self):self.variant="profile";self.exercise("at_dispatch",extra=10000)
    def test_profile_first(self):self.variant="profile";self.exercise("before_reserve")
    def test_profile_same(self):self.variant="profile";self.exercise("at_dispatch",alternate=False)
    def test_four(self):self.variant="four";self.exercise("at_dispatch")
