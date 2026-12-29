"""Actual signed local-history replies, portable receipts and model selection (offline)."""
import json
import os
import time
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_arrival_mail as mail, agent_inference as ai
from studio import agent_models, agent_store, agent_outcomes, agent_mail_archive, cloud_usage, model
from studio.agent import Agent


ROUTES = ("openai:fixture-a", "openai:fixture-b")


def totals(row):
    return tuple(row[k] for k in ("attempts", "completed", "charges", "known_micros",
                                  "ranked_attempts", "ranked_completed"))


class LocalHistoryAccounting(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.a = Agent.create(self.root/"worker", "Reviewer")
        self.a.memory(enabled=True)
        self.notes = [self.a.remember(f"Synthetic personal note number {i}.") for i in range(3)]
        self.signer = wire.Ed25519PrivateKey.generate()
        self.workspace, self.reference = wire._public(self.signer), "a"*32
        self.member, self.origin = "reviewer", "https://studio.invalid:443"
        self.queue, self.delivered, self.calls, self.requests = [], {}, [], []
        self.event = 5
        self.elapsed = 0
        clock = self.enterContext(patch.object(ai,"time",wraps=time))
        clock.monotonic_ns.side_effect = lambda:self.elapsed
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only")))
        self.enterContext(patch.dict(os.environ,FIXTURE_MODEL_KEY="synthetic-test-only"))
        with self.a.store(write=True) as db:
            self.device = wire.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin=?,serial=1,id=1,
                       state='placed',member=?""", (self.workspace,self.reference,self.origin,self.member))
            for route in ROUTES:
                self.grant(db,self.a.actor,route)
        self.send = partial(self.transport)
        self.send.studio_origin = self.origin
        self.enterContext(patch.object(agent_models,"complete",side_effect=self.model))

    @staticmethod
    def grant(db,actor,route):
        ai.grant(db,actor,route=route,key_env="FIXTURE_MODEL_KEY",private=True,calls=100,
                 input_rate=2,output_rate=4,budget_micros=100000)

    def ask(self,steps=3,route=ROUTES[0],mode=""):
        self.event += 1
        self.steps,self.current_step,self.route,self.mode = steps,0,route,mode
        self.a.prefer(route)
        msg = dict(id=self.event,kind="group",sender="owner",subject="Group #5",group_id=5,revision=1,
                   body="Check exact local memory.",can_reply=True,recipient_rank="staff",
                   as_member=dict(name="Reviewer",role="Tester"))
        msg["source"] = agent_store.digest([self.reference,self.member,1,msg])
        self.queue.append(msg)

    def transport(self,packet):
        p = wire._verify(self.device,b"request",packet)
        self.assertEqual((p["workspace"],p["reference"]),(self.workspace,self.reference))
        action,data = p["action"],p["data"]
        self.requests.append(action)
        if action=="poll" and set(data)<= {"media_previews"}:
            result = dict(enabled=True,busy=False,messages=list(self.queue),contacts=[])
        elif action=="poll" and set(data)=={"event","source"}:
            result = dict(enabled=True,busy=False,contacts=[],messages=[m for m in self.queue
                          if (m["id"],m["source"])==(data["event"],data["source"])])
        elif action=="poll" and set(data)=={"delivered","checksum"}:
            found = self.delivered.get(data["delivered"])
            result = {"event":found[0]} if found and found[1]==data["checksum"] else {}
        elif action=="deliver":
            msg = next(m for m in self.queue if m["id"]==data["event"])
            self.assertEqual((data["source"],data["body"]),(msg["source"],"Checked."))
            if self.mode=="lost-before":
                self.mode = ""
                raise TimeoutError("Lost before commit")
            self.queue.remove(msg)
            reply = msg["id"]+100
            self.delivered[msg["id"]] = (reply,agent_store.digest(data))
            result = dict(state="delivered",event=reply)
            if self.mode=="lost-after":
                self.mode = ""
                raise TimeoutError("Lost after commit")
        else:
            raise AssertionError((action,data))
        return wire._signed(self.signer,b"reply",dict(request=agent_store.digest(packet),id=1,state="placed",
                                                       member=self.member,result=result))

    def model(self,route,prompt,**kw):
        self.current_step += 1
        self.calls.append((route,json.loads(prompt)))
        self.assertEqual(route,self.route)
        self.elapsed += (6 if route==ROUTES[0] else 12)*1_000_000
        usage = cloud_usage.Usage((8,2),{},cost_micros=10 if route==ROUTES[0] else 20)
        if self.current_step==self.steps and self.mode=="fail":
            raise model.StepError("Synthetic billed error",usage=usage)
        if self.current_step==self.steps and self.mode=="unknown":
            raise model.StepError("Synthetic unknown receipt",uncertain=True)
        if self.current_step==self.steps and self.mode=="withdraw-inflight":
            self.a.memory(enabled=False)
        if self.current_step<self.steps:
            response = dict(action="history",text=dict(query="",cursor="",open=[self.notes[self.current_step-1]]))
        else:
            response = dict(action="answer",text="Checked.")
        return json.dumps(response),usage

    def wake(self):
        return mail.run_one(Agent(self.a.path),self.send,automatic=True,mail_tools=True,decide=True)["state"]

    def stats(self,agent=None):
        agent = agent or self.a
        with agent.store() as db:
            objective, = db.execute("SELECT objective FROM agent_model_runs LIMIT 1").fetchone()
            return {m["route"]:totals(m) for m in ai.measurements(db,agent.actor,objective)}

    def ready(self,steps):
        for _ in range(steps):
            self.assertEqual(self.wake(),"ready")

    def test_delivered_chains_and_portable_history_count_one_each(self):
        self.ask(steps=2)
        self.ready(1)
        self.assertEqual(self.wake(),"delivered")
        self.ask(steps=3)
        self.ready(2)
        self.assertEqual(self.wake(),"delivered")
        self.assertEqual(self.stats(),{ROUTES[0]:(2,2,5,50,2,2)})
        path = self.root/"backup"
        self.a.export(path)
        raw = path.read_text()
        for value in ("Checked.","Check exact local memory.","local1|","history_parent","local_history"):
            self.assertNotIn(value,raw)
        history = json.dumps(json.loads(raw)["data"]["inference"])
        for note in self.notes:
            self.assertNotIn(note,history)
        restored = Agent.restore(self.root/"restored",path)
        with restored.store(write=True) as db:
            self.grant(db,restored.actor,ROUTES[0])
        self.assertEqual(self.stats(restored),self.stats())
        self.assertEqual((len(self.calls),len(self.delivered)),(5,2))

    def restore_unsettled(self,expected):
        self.assertEqual(self.stats(),{ROUTES[0]:expected})
        path = self.root/"unsettled"
        with self.a.store() as db:
            before = [dict(r) for r in db.execute("SELECT * FROM agent_model_runs ORDER BY rowid")]
            receipts = {r["request_id"]:ai.receipt(db,self.a.actor,r["request_id"]) for r in before}
        self.a.export(path)
        exported = json.loads(path.read_text())["data"]["inference"]["agent_model_runs"]
        for original,stored in zip(before,exported):
            if original["request_id"].startswith("mail-memory:"):
                marker = json.loads(stored["proposed"])
                self.assertEqual(marker,dict(mail_pending=before[0]["request_id"].partition(":")[2],
                                              original=original["proposed"]))
                self.assertEqual({k:v for k,v in stored.items() if k!="proposed"},
                                 {k:v for k,v in original.items() if k!="proposed"})
            else:
                self.assertEqual(stored,original)
        with self.a.store() as db:
            self.assertEqual([dict(r) for r in db.execute("SELECT * FROM agent_model_runs ORDER BY rowid")],before)
        restored = Agent.restore(self.root/"unsettled_restored",path)
        with restored.store(write=True) as db:
            self.grant(db,restored.actor,ROUTES[0])
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_reads'").fetchone())
            self.assertFalse(agent_mail_archive.compact(db,self.reference,self.event,self.event+100,"f"*64,"f"*64))
            self.assertEqual({r["request_id"]:ai.receipt(db,restored.actor,r["request_id"]) for r in before},receipts)
        self.assertEqual(self.stats(restored),{ROUTES[0]:expected})
        second = self.root/"unsettled_again"
        restored.export(second)
        self.assertEqual(json.loads(second.read_text())["data"]["inference"]["agent_model_runs"],exported)
        return restored

    def test_portable_unsettled_chain_keeps_link_without_delivery_credit(self):
        self.ask()
        self.ready(2)
        restored = self.restore_unsettled((1,0,2,20,0,0))
        # Even if text is absent, a pending linkage is not a signed delivery.
        with restored.store(write=True) as db:
            db.execute("UPDATE agent_model_runs SET text=''")
        self.assertEqual(self.stats(restored),{ROUTES[0]:(1,0,2,20,0,0)})
        # The original live actor can still recover the exact page and send.
        self.assertEqual(self.wake(),"delivered")
        self.assertEqual(self.stats(),{ROUTES[0]:(1,1,3,30,1,1)})

    def test_bad_portable_envelope_or_parent_scope_does_not_link(self):
        self.ask()
        self.ready(2)
        restored = self.restore_unsettled((1,0,2,20,0,0))
        with restored.store(write=True) as db:
            child = db.execute("SELECT * FROM agent_model_runs WHERE request_id GLOB 'mail-memory:*'").fetchone()
            root = db.execute("SELECT * FROM agent_model_runs WHERE request_id GLOB 'mail-choose:*'").fetchone()
            marker = json.loads(child["proposed"])
            malformed = (dict(marker,original="{"),dict(marker,original="[]"),dict(marker,original=23),
                         dict(marker,mail_pending="f"*64),dict(marker,extra=True),dict(mail_pending=marker["mail_pending"]))
            changes = [(child["request_id"],"proposed",agent_store.encode(value)) for value in malformed]
            changes += [(child["request_id"],"payer","other"),(root["request_id"],"payer","other"),
                        (root["request_id"],"request_id","mail-choose:"+"b"*64)]
            for request,column,value in changes:
                with self.subTest(column=column,value=value):
                    db.execute("SAVEPOINT isolated")
                    db.execute(f"UPDATE agent_model_runs SET {column}=? WHERE request_id=?",(value,request))
                    attempts = [a for _,a in agent_outcomes.attempts(db,restored.actor,child["objective"])]
                    self.assertEqual([len(a.costs) for a in attempts],[1,1])
                    self.assertFalse(any(a.delivered or a.eligible for a in attempts))
                    db.execute("ROLLBACK TO isolated")
                    db.execute("RELEASE isolated")
        self.assertEqual(self.stats(restored),{ROUTES[0]:(1,0,2,20,0,0)})

    def test_portable_billed_failure_keeps_one_ranked_failed_attempt(self):
        self.ask(mode="fail")
        self.ready(2)
        self.assertEqual(self.wake(),"failed")
        self.restore_unsettled((1,0,3,30,1,0))

    def test_two_unsettled_turns_in_same_scope_keep_distinct_parents(self):
        self.ask(mode="fail")
        self.ready(2)
        self.assertEqual(self.wake(),"failed")
        self.queue.clear()
        self.ask()
        self.ready(2)
        self.assertEqual(self.stats(),{ROUTES[0]:(2,0,5,50,1,0)})
        path = self.root/"two_pending"
        self.a.export(path)
        rows = json.loads(path.read_text())["data"]["inference"]["agent_model_runs"]
        stamps = [r["request_id"].partition(":")[2] for r in rows if r["request_id"].startswith("mail-choose:")]
        self.assertEqual(len(set(stamps)),2)
        self.assertEqual([json.loads(r["proposed"])["mail_pending"] for r in rows
                          if r["request_id"].startswith("mail-memory:")],[stamps[0],stamps[0],stamps[1]])
        restored = Agent.restore(self.root/"two_restored",path)
        with restored.store(write=True) as db:
            self.grant(db,restored.actor,ROUTES[0])
        self.assertEqual(self.stats(restored),self.stats())

    def test_portable_unknown_receipt_can_settle_without_losing_parent(self):
        self.ask(mode="unknown")
        self.ready(2)
        self.assertEqual(self.wake(),"unknown")
        restored = self.restore_unsettled((1,0,3,20,0,0))
        with restored.store(write=True) as db:
            unknown = db.execute("SELECT request_id,started FROM agent_model_runs WHERE state='unknown'").fetchone()
            ai.reconcile(db,restored.actor,unknown["request_id"],now=unknown["started"]+1,
                         evidence="synthetic-receipt",spent_micros=10)
        self.assertEqual(self.stats(restored),{ROUTES[0]:(1,0,3,30,1,0)})

    def test_recover_lost_send_or_ack_without_extra_inference_or_early_credit(self):
        for i,mode in enumerate(("lost-before","lost-after")):
            self.ask(mode=mode)
            self.ready(2)
            with self.assertRaises(TimeoutError):
                self.wake()
            self.assertEqual(self.stats()[ROUTES[0]],(i+1,i,3*(i+1),30*(i+1),i,i))
            if mode=="lost-before":
                self.assertEqual(self.wake(),"delivered")
            else:
                self.assertEqual(mail.idle(Agent(self.a.path),self.send,mail_tools=True,decide=True),"idle")
        self.assertEqual(self.stats(),{ROUTES[0]:(2,2,6,60,2,2)})
        self.assertEqual((len(self.calls),len(self.delivered),self.requests.count("deliver")),(6,2,3))

    def test_withdrawn_local_page_keeps_charges_without_delivery_credit(self):
        self.ask()
        self.ready(2)
        with self.a.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(self.notes[1],))
        self.assertEqual(self.wake(),"held")
        self.assertEqual(len(self.calls),2)
        self.assertFalse(self.delivered)
        self.assertEqual(self.stats(),{ROUTES[0]:(1,0,2,20,0,0)})

    def test_billed_failure_and_inflight_withdrawal_count_separately(self):
        self.ask(mode="fail")
        self.ready(2)
        self.assertEqual(self.wake(),"failed")
        self.assertEqual(self.stats(),{ROUTES[0]:(1,0,3,30,1,0)})
        self.queue.clear()
        self.ask(steps=2,mode="withdraw-inflight")
        self.ready(1)
        self.assertIn(self.wake(),("failed","held"))
        with self.a.store() as db:
            last = db.execute("SELECT state,reason,cost FROM agent_model_runs ORDER BY rowid DESC LIMIT 1").fetchone()
            self.assertEqual(tuple(last),("failed",agent_outcomes.CONTEXT_WITHDRAWN,10))
        self.assertEqual(len(self.calls),5)
        self.assertFalse(self.delivered)
        self.assertEqual(self.stats(),{ROUTES[0]:(2,0,5,50,1,0)})

    def test_economy_uses_the_whole_reply_cost_and_sample_window(self):
        self.ask(route=ROUTES[1],steps=1)
        self.assertEqual(self.wake(),"delivered")
        self.ask(route=ROUTES[0],steps=3)
        self.ready(2)
        self.assertEqual(self.wake(),"delivered")
        for policy in ("economy","fast"):
            self.a.prefer(ROUTES[0],policy=policy)
            with self.a.store() as db:
                objective, = db.execute("SELECT objective FROM agent_model_runs LIMIT 1").fetchone()
                self.assertEqual(ai.choose(db,self.a.actor,objective=objective,context="private",match_structure=True)["route"],ROUTES[1])
                timings = {m["route"]:m["mean_ms"] for m in ai.measurements(db,self.a.actor,objective)}
                self.assertEqual(timings,{ROUTES[0]:18,ROUTES[1]:12})
        with patch.object(agent_outcomes,"_SAMPLE_LIMIT",1):
            self.assertEqual(self.stats(),{ROUTES[0]:(1,1,3,30,1,1)})

    def test_malformed_or_different_receipt_scope_never_joins(self):
        self.ask(steps=2)
        self.ready(1)
        self.assertEqual(self.wake(),"delivered")
        with self.a.store(write=True) as db:
            row = db.execute("SELECT * FROM agent_model_runs WHERE request_id GLOB 'mail-memory:*'").fetchone()
            root = db.execute("SELECT * FROM agent_model_runs WHERE request_id GLOB 'mail-choose:*'").fetchone()
            stamp = root["request_id"].partition(":")[2]
            for column,value in (("payer","other-payer"),("effort","high"),("route",ROUTES[1]),
                                 ("objective","other"),("actor","another"),("proposed","{"),
                                 ("proposed",'{"mail_turn":1}'),("proposed",agent_store.encode({"mail_turn":"f"*64})),
                                 ("proposed",agent_store.encode({"mail_turn":stamp,"extra":True}))):
                with self.subTest(column=column,value=value):
                    db.execute("SAVEPOINT isolated")
                    db.execute(f"UPDATE agent_model_runs SET {column}=? WHERE request_id=?",(value,row["request_id"]))
                    attempts = [a for _,a in agent_outcomes.attempts(db,self.a.actor,row["objective"])]
                    self.assertTrue(all(len(a.costs)==1 for a in attempts))
                    self.assertEqual(sum(a.delivered for a in attempts),1)
                    self.assertEqual(sum(a.eligible for a in attempts),1)
                    db.execute("ROLLBACK TO isolated")
                    db.execute("RELEASE isolated")
        self.assertEqual(self.stats(),{ROUTES[0]:(1,1,2,20,1,1)})
