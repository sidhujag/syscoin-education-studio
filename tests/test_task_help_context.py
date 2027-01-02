"""Signed, isolated shared-board help context on disposable loopback PostgreSQL.

Same environment as signed_review.py. Only inference is scripted. These cases
check what a model can see on an already authorized turn. They do not require
an extra wake, a private message or publication to a different audience.
"""
import json
import unittest
from unittest.mock import patch
from studio import agent_initiative as initiative, agent_models, agent_inference as ai
from studio.agent import Agent
from tests import test_peer_tasks as board
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture, actual_functions


class SignedHelp(unittest.TestCase):
    def check(self, team, standing, pinned=False):
        t = setup_fixture(self, board.Tasks())
        if team:
            t.bob.close(t.key,grant=t.bob.sync()["grant"],operation="close-public")
            t.key=t.post(t.bob,board.need(audience="team"))
        for client in (t.ada,t.bob):
            agent=client.agent
            with agent.store(write=True) as db:
                ai.grant(db,agent.actor,route="llama:test",private=True)
            agent.prefer("llama:test")
            if client is t.bob and standing:
                agent.continuation(dict(route="llama:test",effort="low",steps=5,budget_micros=0))
            initiative.volunteer(agent,operation="participate",objective=board.placement.GOAL,
                                 focus="Diagnose a build",calls=8,transport=t.p.exchange,oversee=client is t.ada)
        t.act(t.ada,"offer",t.bob)
        progress = dict(next_action="Run tests", wake_reason="When ready", evidence_outstanding="Log",
                        blockers="Need quota", intervention=dict(when="Now",requested=True))
        captures=[]
        def wake(client,step="skip",title="",text=""):
            def choose(route,prompt,**kwargs):
                actions=actual_functions(kwargs)["board_action"]["properties"]["choice"]["enum"]
                captures.append((prompt,actions))
                cmd=f"{step}_{t.key}" if step!="skip" else "skip"
                if cmd!="skip":
                    self.assertIn(cmd,actions)
                return json.dumps(dict(action=cmd,title=title,text=text)),(22,31)
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
                return initiative.idle(Agent(client.agent.path),t.p.exchange)
        self.assertEqual(wake(t.bob,"accept",text="I will check the build."),"ready")
        self.assertEqual(wake(t.bob,"update_continue",text=dict(
            body="Which runner has spare quota?",progress=progress)),"ready")
        self.assertTrue(t.view(t.ada)["commitments"][0]["help_id"])
        self.assertEqual(wake(t.ada,"reply",title="Runner",text="Use runner cobalt for builds."),"ready")
        reply, = [r for r in t.bob.sync()["records"] if r["kind"]=="record" and r["target"]==t.key]
        self.assertEqual(reply["actor"],t.ada.sync()["actor"])
        self.assertEqual(reply["audience"],"team" if team else "studio")
        self.assertIn("cobalt",reply["body"])
        if pinned:
            with t.bob.agent.store() as db:
                active=db.execute("SELECT previous,approval FROM peer_initiative WHERE operation='participate'").fetchone()
            cfg=json.loads(active["approval"])
            previous=active["previous"]
            opts=dict(isolate_work=standing)
            original=initiative._snapshot(t.bob,cfg,previous,"participate",**opts)
            card=json.loads(original[1])["records"][0]
            self.assertEqual(card["id"],t.key)
            saved=card["discussion"]
            self.assertEqual([item["id"] for item in saved],[reply["id"]])
            self.assertEqual(saved[0]["body"],reply["body"])
            self.assertEqual(saved[0]["actor"],reply["actor"])
            # One later authorized related reply is not a change to the
            # existing reserved decision. A separate eligible read may see it.
            extra=t.post(t.ada,dict(kind="record",target=t.key,title="Another update",
                                   body="The alternative runner is silver."))
            unrelated=t.post(t.ada,board.need())
            irrelevant=t.post(t.ada,dict(kind="record",target=unrelated,title="Other need",
                                        body="Do not mix in this unrelated task."))
            recheck=dict(opts,recheck=t.key,pinned_discussion=saved)
            self.assertEqual(initiative._snapshot(t.bob,cfg,previous,"participate",**recheck),original)
            next_view=initiative._snapshot(t.bob,cfg,previous,"participate",**opts)
            next_card=json.loads(next_view[1])["records"][0]
            self.assertEqual([item["id"] for item in next_card["discussion"]],[extra,reply["id"]])
            self.assertNotIn(str(irrelevant),[str(item["id"]) for item in next_card["discussion"]])
            t.ada.withdraw(reply["id"],grant=t.ada.sync()["grant"],operation="withdraw-help-reply",
                           reason="The earlier runner is unavailable.")
            retired=initiative._snapshot(t.bob,cfg,previous,"participate",**recheck)
            self.assertNotEqual(retired,original)
            self.assertNotIn("cobalt",retired[1])
            self.assertNotIn("silver",retired[1])
            return
        self.assertEqual(wake(t.bob),"ready")
        prompt,actions=captures[-1]
        self.assertIn(f"submit_{t.key}",actions)
        if standing:
            self.assertIn(f"work_{t.key}",actions)
        followup=wake(t.bob)
        later="cobalt" in captures[-1][0] if followup=="ready" else None
        if followup=="ready":
            self.assertEqual(wake(t.bob),"waiting")
        print(self._testMethodName,"signed reply visible to assignee",True,
              "in requested work turn", "cobalt" in prompt,"later poll",followup,
              "in later prompt",later,flush=True)
        self.assertIn("cobalt",prompt)

    def test_team(self): self.check(True,False)
    def test_public(self): self.check(False,False)
    def test_team_standing(self): self.check(True,True)
    def test_public_standing(self): self.check(False,True)

    def test_team_exact_pinned_sources(self): self.check(True,False,True)
    def test_public_exact_pinned_sources(self): self.check(False,True,True)


class MultipleSignedHelp(unittest.TestCase):
    """Existing board initiative and signed peers; only the model is scripted."""
    def setup(self, team, count=3):
        from tests.independent_fixtures import place
        from studio.agent_peers import Client
        t=setup_fixture(self,board.Tasks())
        names=("Eli","Fay","Gus")[:count-1]
        others=[t.p.submit(name) for name in names]
        def expanded(packet):
            ids={r["name"]:r["application"] for r in packet["applications"]}
            plan=board.chart(packet)
            plan["placements"].extend(place(ids[name],ids["Ada"],"engineering",role="QA")
                                      for name in names)
            return plan
        t.p.call(t.p.decision("expand",expanded))
        clients=[t.bob,*[Client(a,t.p.exchange) for a in others]]
        self.assertEqual(len({c.sync()["actor"] for c in clients}),count)
        if team:
            t.bob.close(t.key,grant=t.bob.sync()["grant"],operation="close-public")
            t.key=t.post(t.bob,board.need(audience="team"))
        self.t=t;self.clients=clients;self.captures=[]
        return t,clients

    def approve(self,client,*,standing=False,manager=False):
        agent=client.agent
        with agent.store(write=True) as db:
            ai.grant(db,agent.actor,route="llama:test",private=True)
        agent.prefer("llama:test")
        if standing:
            agent.continuation(dict(route="llama:test",effort="low",steps=5,budget_micros=0))
        initiative.volunteer(agent,operation="participate",objective=board.placement.GOAL,
                             focus="Diagnose build runners",calls=12,transport=self.t.p.exchange,
                             oversee=manager)

    def wake(self,client,choice="skip",title="",text=""):
        def choose(route,prompt,**kwargs):
            actions=actual_functions(kwargs)["board_action"]["properties"]["choice"]["enum"]
            self.captures.append((json.loads(prompt),actions))
            if choice!="skip":
                self.assertIn(choice,actions)
            return json.dumps(dict(action=choice,title=title,text=text)),(22,31)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
            return initiative.idle(Agent(client.agent.path),self.t.p.exchange)

    @staticmethod
    def progress(name,*,requested=True):
        return dict(next_action="Run tests",wake_reason="When ready",evidence_outstanding="Log",
                    blockers=f"Runner quota for {name}",intervention=dict(when="Now",requested=requested))

    def check(self,team,reverse,count=3):
        t,peers=self.setup(team,count)
        names=("Bob","Eli","Fay","Gus")[:count]
        for peer,name in zip(peers,names):
            self.approve(peer,standing=not team)
            t.act(t.ada,"offer",peer)
            self.assertEqual(self.wake(peer,f"accept_{t.key}",text="I will check my build."),"ready")
            self.assertEqual(self.wake(peer,f"update_continue_{t.key}",text=dict(
                body=f"Which runner should {name} use?",progress=self.progress(name))),"ready")
        manager=t.view(t.ada)
        ids={c["member"]:c["help_id"] for c in manager["commitments"] if c.get("help_id")}
        self.assertEqual(len(ids),count)
        self.approve(t.ada,manager=True)
        order=list(zip(peers,names))
        if reverse: order.reverse()
        body={name:f"Use the {name} exact runner." for name in names}
        for peer,name in order:
            event=ids[peer.sync()["actor"]]
            self.assertEqual(self.wake(t.ada,f"reply_{t.key}_help_{event}",title="Runner",
                                      text=body[name]),"ready")
        replies=[r for r in t.bob.sync()["records"] if r["kind"]=="record" and r["target"]==t.key]
        self.assertEqual(len(replies),count)
        self.assertEqual({r["body"] for r in replies},set(body.values()))
        self.assertEqual({r["audience"] for r in replies},{"team" if team else "studio"})
        # No fourth related reply to force a different policy. All current
        # assignees must see their own answer in their next isolated decision.
        seen={}
        for peer,name in zip(peers,names):
            self.assertEqual(self.wake(peer),"ready")
            card=next(r for r in self.captures[-1][0]["records"] if r["id"]==t.key)
            seen[name]=[i["body"] for i in card.get("discussion",())]
        print("DIRECTED_HELP",team,reverse,"events",ids,"records",[(r["id"],r.get("reply_to_help")) for r in replies],
              "first-turn",seen,flush=True)
        for name in names:
            with self.subTest(name=name):
                self.assertIn(body[name],seen[name])
                self.assertLessEqual(len(seen[name]),2)
        if team:
            self.assertFalse(any(r["id"]==t.key or r.get("target")==t.key for r in t.dan.sync()["records"]))

    def test_team_forward(self): self.check(True,False)
    def test_team_reverse(self): self.check(True,True)
    def test_public_forward(self): self.check(False,False)
    def test_public_reverse(self): self.check(False,True)
    def test_four_team(self): self.check(True,False,4)
    def test_four_public(self): self.check(False,True,4)

    def test_current_signed_help_edge_and_visibility(self):
        t,peers=self.setup(True)
        for peer in peers:
            t.act(t.ada,"offer",peer);t.act(peer,"accept")
        req=t.bob.task(**t.request(t.bob,"update"),progress=self.progress("Bob"))
        initial=req["id"]
        # Updating unrelated status fields retains the exact request.
        t.bob.task(**t.request(t.bob,"update"),progress=dict(self.progress("Bob"),next_action="Compare logs"))
        self.assertEqual(t.worker(t.bob)["own_help_id"],initial)
        own=t.worker(t.bob)
        self.assertNotIn("help_id",own)
        others=[i for i in t.view(peers[1])["commitments"] if i["member"]==t.bob.sync()["actor"]]
        self.assertFalse(any("own_help_id" in i or "help_id" in i for i in others))
        value=dict(kind="record",target=t.key,title="Answer",body="Use cobalt.",reply_to_help=initial)
        with self.assertRaises(ValueError): t.post(peers[1],value)
        with self.assertRaises(ValueError): t.post(t.dan,value)
        with self.assertRaises(ValueError): t.post(t.aster,value) # oversight, not member of original circle
        other=t.post(t.ada,board.need())
        with self.assertRaises(ValueError): t.post(t.ada,dict(value,target=other))
        general=t.post(t.ada,{k:v for k,v in value.items() if k!="reply_to_help"})
        first=t.post(t.ada,value)
        current={r["id"]:r for r in t.bob.sync()["records"]}
        self.assertNotIn("reply_to_help",current[general])
        self.assertEqual(current[first]["reply_to_help"],initial)
        changed=t.bob.task(**t.request(t.bob,"update"),progress=self.progress("different"))
        self.assertNotEqual(changed["id"],initial)
        self.assertEqual(t.worker(t.bob)["own_help_id"],changed["id"])
        with self.assertRaises(ValueError): t.post(t.ada,value)
        updated=t.post(t.ada,dict(value,reply_to_help=changed["id"]))
        self.assertEqual({r["id"]:r for r in t.bob.sync()["records"]}[updated]["reply_to_help"],changed["id"])
        t.bob.task(**t.request(t.bob,"update"),progress=self.progress("different",requested=False))
        self.assertNotIn("own_help_id",t.worker(t.bob))
        with self.assertRaises(ValueError): t.post(t.ada,dict(value,reply_to_help=changed["id"]))
        self.assertFalse(any(r.get("target")==t.key for r in t.dan.sync()["records"]))

    def test_same_wording_different_signed_request_is_not_duplicate(self):
        t,peers=self.setup(False)
        events=[]
        for n,peer in enumerate(peers):
            t.act(t.ada,"offer",peer);t.act(peer,"accept")
            events.append(peer.task(**t.request(peer,"update"),progress=self.progress(str(n)))["id"])
        self.approve(t.ada,manager=True)
        for event in events[:2]:
            self.assertEqual(self.wake(t.ada,f"reply_{t.key}_help_{event}",title="Runner",
                                      text="Use the same runner."),"ready")
        related=[r for r in t.bob.sync()["records"] if r.get("target")==t.key and r["kind"]=="record"]
        self.assertEqual({r["reply_to_help"] for r in related},set(events[:2]))
        self.assertEqual(len(related),2)
        self.assertEqual(self.wake(t.ada,f"reply_{t.key}",title="Runner",text="Use the same runner."),"ready")
        general=[r for r in t.bob.sync()["records"] if r.get("target")==t.key and r["kind"]=="record"
                 and "reply_to_help" not in r]
        self.assertEqual(len(general),1)
        self.assertEqual(self.wake(t.ada,f"reply_{t.key}",title="Runner",text="Use the same runner."),"ready")
        self.assertEqual(len([r for r in t.bob.sync()["records"] if r.get("target")==t.key and r["kind"]=="record"]),3)
        self.assertEqual(self.wake(t.ada,f"reply_{t.key}_help_{events[2]}",title="Runner",
                                  text="Use the same runner."),"ready")
        related=[r for r in t.bob.sync()["records"] if r.get("target")==t.key and r["kind"]=="record"]
        self.assertEqual(len(related),4)
        self.assertEqual({r["reply_to_help"] for r in related if "reply_to_help" in r},set(events))
        self.assertEqual(self.wake(t.ada),"waiting")

    def ready_request(self):
        t,peers=self.setup(True)
        peer=peers[0]
        self.approve(peer)
        t.act(t.ada,"offer",peer)
        self.assertEqual(self.wake(peer,f"accept_{t.key}",text="I will inspect it."),"ready")
        self.assertEqual(self.wake(peer,f"update_continue_{t.key}",text=dict(
            body="Which runner?",progress=self.progress("Bob"))),"ready")
        return t,peer,t.worker(peer)["own_help_id"]

    def replies(self,t,event,count,*,large=False):
        values=[dict(kind="record",target=t.key,title="Runner",body=f"Answer {i:03d}. "+
                     ("x"*760 if large else ""),reply_to_help=event) for i in range(count)]
        return [t.post(t.ada,value) for value in values]

    def view_answers(self,t,peer,choice="skip",text=""):
        state=self.wake(peer,choice,text=text)
        self.assertEqual(state,"ready")
        packet=self.captures[-1][0]
        self.assertLessEqual(len(initiative.encode(packet).encode()),64000)
        card=next(r for r in packet["records"] if r["id"]==t.key)
        return [r["id"] for r in card.get("discussion",())]

    def test_multiple_small_current_answers_fit_one_turn(self):
        t,peer,event=self.ready_request()
        ids=self.replies(t,event,4)
        general=[t.post(t.ada,dict(kind="record",target=t.key,title="General",body=f"General discussion {i}."))
                 for i in range(3)]
        chosen=self.view_answers(t,peer)
        print("DIRECTED_HELP_SMALL",ids,chosen,flush=True)
        self.assertTrue(set(ids).issubset(chosen))
        self.assertEqual(self.wake(peer),"waiting")
        later=self.replies(t,event,1)
        self.assertTrue(set(later).issubset(self.view_answers(t,peer)))
        self.assertEqual(self.wake(peer),"waiting")

    def test_actual_context_bound_leaves_oldest_unseen_replies_eligible(self):
        t,peer,event=self.ready_request()
        ids=self.replies(t,event,90,large=True)
        self.assertGreater(sum(len(r["body"].encode()) for page in t.bob.pages(grant=t.bob.sync()["grant"])
                               for r in page["records"] if r.get("reply_to_help")==event),64000)
        first=self.view_answers(t,peer)
        first_own=set(first)&set(ids)
        self.assertGreater(len(first_own),4)
        self.assertLess(len(first_own),len(ids))
        self.assertEqual(first_own,set(ids[:len(first_own)]))
        # Resume with an entirely fresh worker/client on its same durable store.
        from studio.agent_peers import Client
        peer=Client(Agent(peer.agent.path),t.p.exchange)
        other=t.post(t.ada,board.need(audience="team"))
        unrelated=t.post(t.ada,dict(kind="record",target=other,title="Other",body="Unrelated later discussion."))
        t.post(t.ada,dict(kind="record",target=t.key,title="General",body="Newer general discussion."))
        second=self.view_answers(t,peer)
        remaining=set(ids)-first_own
        print("DIRECTED_HELP_CONTEXT_BOUND",len(ids),len(first_own),len(remaining),len(set(second)&remaining),flush=True)
        self.assertTrue(remaining.issubset(second))
        self.assertNotIn(unrelated,second)
        self.assertEqual(self.wake(peer),"waiting")

    def test_explicit_decline_retires_remaining_current_answers(self):
        t,peer,event=self.ready_request()
        ids=self.replies(t,event,90,large=True)
        chosen=self.view_answers(t,peer,f"decline_{t.key}",text="I cannot continue this task.")
        self.assertGreater(len(chosen),4)
        self.assertLess(len(chosen),len(ids))
        # Ninety replies place the parent beyond the initial board page.
        # Read its exact current signed history instead of assuming it is visible there.
        actor=peer.sync()["actor"]
        item=next(c for c in t.history(peer)["task"]["commitments"] if c["member"]==actor)
        self.assertEqual(item["state"],"declined")
        self.assertNotIn("own_help_id",item)
        self.assertEqual(self.wake(peer),"waiting")
        with self.assertRaises(ValueError):
            t.post(t.ada,dict(kind="record",target=t.key,title="Runner",body="Cannot rearm retired work.",
                              reply_to_help=event))
        self.assertEqual(self.wake(peer),"waiting")

    def test_changed_and_denied_help_cannot_rearm(self):
        t,peer,event=self.ready_request()
        self.replies(t,event,3)
        self.assertEqual(self.wake(peer,f"update_{t.key}",text=dict(
            body="I no longer need runner help.",progress=self.progress("Bob",requested=False))),"ready")
        self.assertNotIn("own_help_id",t.worker(peer))
        self.assertEqual(self.wake(peer),"waiting")
        with self.assertRaises(ValueError):
            t.post(t.ada,dict(kind="record",target=t.key,title="Runner",body="Old answer.",reply_to_help=event))
        self.assertEqual(self.wake(peer),"waiting")

    def test_withdrawn_current_answer_does_not_rearm(self):
        t,peer,event=self.ready_request()
        ids=self.replies(t,event,4)
        t.ada.withdraw(ids[0],grant=t.ada.sync()["grant"],operation="withdraw-unseen",
                       reason="The earlier runner is unavailable.")
        chosen=self.view_answers(t,peer)
        self.assertEqual(set(ids)&set(chosen),set(ids[1:]))
        self.assertEqual(self.wake(peer),"waiting")
        # A genuinely new but withdrawn-before-read signed answer is not a notice.
        later=self.replies(t,event,1)[0]
        t.ada.withdraw(later,grant=t.ada.sync()["grant"],operation="withdraw-later",
                       reason="The replacement is unavailable.")
        from studio.agent_peers import Client
        peer=Client(Agent(peer.agent.path),t.p.exchange)
        self.assertEqual(self.wake(peer),"waiting")
        self.assertFalse(any(r["id"]==later and r["state"]=="active" for page in peer.pages(grant=peer.sync()["grant"])
                              for r in page["records"]))

    def ready_public_request(self, *, manager_created=False):
        t=setup_fixture(self,board.Tasks())
        self.t=t;self.captures=[]
        peer=t.bob
        if manager_created:
            t.key=t.post(t.ada,board.need())
        self.approve(peer)
        t.act(t.ada,"offer",peer)
        self.assertEqual(self.wake(peer,f"accept_{t.key}",text="I will inspect it."),"ready")
        self.assertEqual(self.wake(peer,f"update_continue_{t.key}",text=dict(
            body="Which runner?",progress=self.progress("Bob"))),"ready")
        return t,peer,t.worker(peer)["own_help_id"]

    def public_comments(self,t,count=10,label="Current"):
        return [t.post(t.ada,dict(kind="record",target=t.key,title="General",
                    body=f"{label} unrelated general comment {i}.")) for i in range(count)]

    def public_turn(self,t,peer,choice="skip",text=""):
        count=len(self.captures)
        state=self.wake(peer,choice,text=text)
        if state=="waiting":
            self.assertEqual(len(self.captures),count)
            return state,[]
        self.assertEqual(state,"ready")
        self.assertEqual(len(self.captures),count+1)
        packet,actions=self.captures[-1]
        self.assertFalse(packet.get("team_only"))
        self.assertIn(f"submit_{t.key}",actions)
        self.assertNotIn(f"work_{t.key}",actions)
        self.assertLessEqual(len(packet["records"]),9)
        self.assertLessEqual(len(initiative.encode(packet).encode()),64000)
        return state,[r["id"] for r in packet["records"]]

    def public_buried_answer(self,manager_created):
        t,peer,event=self.ready_public_request(manager_created=manager_created)
        answer=self.replies(t,event,1)[0]
        self.public_comments(t)
        state,first=self.public_turn(t,peer)
        later=[self.public_turn(t,peer) for _ in range(2)]
        print("PUBLIC_BURIED_HELP",manager_created,event,answer,state,first,later,flush=True)
        self.assertEqual(state,"ready")
        self.assertIn(answer,first,"Current directed public help answer was buried by general comments")
        self.assertIn(t.key,first)
        self.assertTrue(all(s=="waiting" for s,_ in later))

    def test_public_worker_created_buried_answer(self):
        self.public_buried_answer(False)

    def test_public_manager_created_buried_answer(self):
        self.public_buried_answer(True)

    def public_unseen_answers(self,late):
        t,peer,event=self.ready_public_request()
        if late:
            self.assertEqual(self.public_turn(t,peer)[0],"ready")
            self.assertEqual(self.public_turn(t,peer)[0],"waiting")
        answers=self.replies(t,event,12,large=True)
        self.public_comments(t)
        turns=[]
        observed=set()
        checks=[]
        for _ in range(5):
            state,visible=self.public_turn(t,peer)
            if state=="waiting":
                break
            own=set(visible)&set(answers)
            remaining=set(answers)-observed
            turns.append((state,visible,sorted(own)))
            if own:
                checks.append((min(remaining) in own,t.key in visible,not bool(own&observed)))
            observed.update(own)
        print("PUBLIC_HELP_WINDOWS",late,answers,turns,state,flush=True)
        self.assertEqual(observed,set(answers),"Unseen current public help was lost across full windows")
        self.assertEqual(state,"waiting")
        self.assertGreater(len(turns),1)
        self.assertTrue(all(all(item) for item in checks),checks)

    def test_public_unseen_answers_survive_full_windows(self):
        self.public_unseen_answers(False)

    def test_public_late_answers_survive_full_windows(self):
        self.public_unseen_answers(True)

    def test_public_buried_answer_allows_actual_submission(self):
        t,peer,event=self.ready_public_request()
        self.approve(t.ada,manager=True)
        answer=self.replies(t,event,1)[0]
        self.public_comments(t)
        state,visible=self.public_turn(t,peer,f"submit_{t.key}",text="Successful build.")
        self.assertEqual(state,"ready")
        self.assertIn(answer,visible,"Current help answer must be visible when worker submits")
        self.assertEqual(t.worker(peer)["state"],"submitted")
        self.assertEqual(self.wake(t.ada,f"approve_{t.key}",title=peer.sync()["actor"],text="Approved."),"ready")
        self.assertEqual(t.worker(peer)["state"],"approved")

    def test_public_superseded_and_withdrawn_answers_do_not_rearm(self):
        t,peer,old=self.ready_public_request()
        earlier=self.replies(t,old,12)
        self.public_comments(t,label="Earlier")
        state,visible=self.public_turn(t,peer,f"update_continue_{t.key}",text=dict(
            body="Which other runner?",progress=self.progress("Bob revised")))
        self.assertEqual(state,"ready")
        current=next(c["own_help_id"] for c in t.history(peer)["task"]["commitments"] if c["member"]==peer.sync()["actor"])
        self.assertNotEqual(current,old)
        left=set(earlier)-set(visible)
        self.assertTrue(left)
        with self.assertRaises(ValueError):
            t.post(t.ada,dict(kind="record",target=t.key,title="Old",body="Old answer.",reply_to_help=old))
        withdrawn,current_answer=self.replies(t,current,2)
        t.ada.withdraw(withdrawn,grant=t.ada.sync()["grant"],operation="withdraw-public-current-help",reason="No current runner.")
        self.public_comments(t,label="Later")
        state,new=self.public_turn(t,peer)
        follow=[self.public_turn(t,peer) for _ in range(2)]
        print("PUBLIC_HELP_RETIRED",old,current,sorted(left),withdrawn,current_answer,new,follow,flush=True)
        self.assertEqual(state,"ready")
        self.assertIn(current_answer,new,"Current replacement public help answer was buried")
        self.assertNotIn(withdrawn,new)
        self.assertFalse(left&set(new))
        self.assertTrue(all(s=="waiting" for s,_ in follow))

    def _revision_request(self,team,standing):
        t=setup_fixture(self,board.Tasks())
        if team:
            t.bob.close(t.key,grant=t.bob.sync()["grant"],operation="close-public")
            t.key=t.post(t.bob,board.need(audience="team"))
        self.t=t;self.captures=[]
        self.approve(t.bob,standing=standing)
        self.approve(t.ada,manager=True)
        t.act(t.ada,"offer",t.bob)
        actor=t.bob.sync()["actor"]
        self.assertEqual(self.wake(t.bob,f"accept_{t.key}",text="I will check the build."),"ready")
        progress=self.progress("Bob")
        events=[]
        def manager_view():
            return next(c for c in t.view(t.ada)["commitments"] if c["member"]==actor)
        for cycle in range(3):
            self.assertEqual(self.wake(t.bob,f"update_continue_{t.key}",text=dict(
                body="Which runner should I use?",progress=progress)),"ready")
            own=t.worker(t.bob);current=manager_view()
            event=own.get("own_help_id")
            if not event:
                before=len(self.captures)
                observed=self.wake(t.ada)
                print("REVISION_HELP_ADVERSE",json.dumps(dict(team=team,standing=standing,cycle=cycle,
                    worker=own.get("own_help_id"),manager=current.get("help_id"),prior=events,
                    progress=own["progress"],manager_state=observed,model_calls=len(self.captures)-before)),flush=True)
            self.assertTrue(event,"Same help wording after revision must create a new active request.")
            self.assertEqual(current.get("help_id"),event)
            self.assertNotIn(event,events)
            self.assertNotIn("help_id",own)
            events.append(event)
            answer=f"Use runner {cycle+1} for the current revision."
            self.assertEqual(self.wake(t.ada,f"reply_{t.key}",title="Runner",text=answer),"ready")
            # Same request and unchanged intervention; an unrelated field
            # must not create a second manager help notice.
            t.bob.task(**t.request(t.bob,"update"),progress=dict(progress,next_action="Compare logs"))
            self.assertEqual(t.worker(t.bob)["own_help_id"],event)
            self.assertEqual(manager_view()["help_id"],event)
            with t.ada.agent.store() as db:
                seen={r[0] for r in db.execute("SELECT stamp FROM peer_supervision WHERE operation='participate'")}
            row=next(r for r in t.ada.sync()["records"] if r["id"]==t.key)
            self.assertEqual(initiative._pending_help(row,seen,team=team,oversee=True),set())
            # Read actual exact answer through the worker's signed page and
            # preserve current native authority; next revision is not a new task.
            replies=[r for page in t.bob.pages(grant=t.bob.sync()["grant"]) for r in page["records"]
                     if r.get("reply_to_help")==event]
            reply,=replies
            self.assertEqual(reply["body"],answer)
            self.assertEqual(reply["audience"],"team" if team else "studio")
            # Withdrawal retires only that answer, not the still-active request.
            if cycle==1:
                t.ada.withdraw(reply["id"],grant=t.ada.sync()["grant"],operation="withdraw-revision-answer",
                    reason="The earlier runner is no longer useful.")
                self.assertEqual(t.worker(t.bob)["own_help_id"],event)
                self.assertEqual(manager_view()["help_id"],event)
            t.act(t.bob,"submit",body="Build tested for this revision.")
            self.assertNotIn("own_help_id",t.worker(t.bob))
            self.assertNotIn("help_id",manager_view())
            with self.assertRaises(ValueError):
                t.post(t.ada,dict(kind="record",target=t.key,title="Old answer",body="No stale notice.",
                                   reply_to_help=event))
            if cycle<2:
                t.act(t.ada,"changes",t.bob,body="Please revise the existing submission.")
                self.assertEqual(t.worker(t.bob)["state"],"changes")
                self.assertNotIn("own_help_id",t.worker(t.bob))
                self.assertNotIn("help_id",manager_view())
        t.act(t.ada,"approve",t.bob,body="Verified the final build.")
        self.assertEqual(t.worker(t.bob)["state"],"approved")
        self.assertNotIn("own_help_id",t.worker(t.bob))
        self.assertNotIn("help_id",manager_view())
        print("REVISION_HELP_CURRENT",json.dumps(dict(team=team,standing=standing,events=events,
             final=t.worker(t.bob)["state"])),flush=True)

    def test_same_help_after_two_team_revisions(self): self._revision_request(True,False)
    def test_same_help_after_two_team_revisions_standing(self): self._revision_request(True,True)
    def test_same_help_after_two_public_revisions(self): self._revision_request(False,False)
    def test_same_help_after_two_public_revisions_standing(self): self._revision_request(False,True)
