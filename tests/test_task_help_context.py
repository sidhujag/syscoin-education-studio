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


class ConcurrentHelpBase(unittest.TestCase):
    def launch(self,team):
        t = self.t = setup_fixture(self, board.Tasks())
        if team:
            t.bob.close(t.key,grant=t.bob.sync()["grant"],operation="close-public")
            t.key=t.post(t.bob,board.need(audience="team"))
        self.prompts=[]
        return t

    def join(self,client,*,standing=False,manage=False,calls=12):
        t=self.t
        agent=client.agent
        if client is not t.aster:
            with agent.store(write=True) as db:
                ai.grant(db,agent.actor,route="llama:test",private=True)
            agent.prefer("llama:test")
        if standing:
            agent.continuation(dict(route="llama:test",effort="low",steps=5,budget_micros=0))
        initiative.volunteer(agent,operation="participate",objective=board.placement.GOAL,
                             focus="Diagnose a build",calls=calls,transport=t.p.exchange,oversee=manage)

    def wake(self,client,step="skip",*,title="",text="",expect="ready",during=None,transport=None):
        t=self.t
        def choose(route,prompt,**kwargs):
            actions=actual_functions(kwargs)["board_action"]["properties"]["choice"]["enum"]
            self.prompts.append((json.loads(prompt),actions))
            cmd=f"{step}_{t.key}" if step!="skip" else "skip"
            if step.startswith("reply_"):
                cmd=step
            if cmd!="skip":
                self.assertIn(cmd,actions)
            if during:
                during()
            return json.dumps(dict(action=cmd,title=title,text=text)),(22,31)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
            state=initiative.idle(Agent(client.agent.path),transport or t.p.exchange)
        if expect is not None:
            self.assertEqual(state,expect,step)
        return state

    def status(self,client):
        return initiative.status(Agent(client.agent.path),"participate")

    def assignment(self,team,standing=False):
        t=self.launch(team)
        self.join(t.ada,manage=True)
        self.join(t.bob,standing=standing)
        t.act(t.ada,"offer",t.bob,body="Get the build running.")
        self.wake(t.bob,"accept",text="I will check the build.")
        self.ask("Need quota")
        return t

    def ask(self,blocker,*,during=None):
        progress=dict(next_action="Run tests",wake_reason="When ready",evidence_outstanding="Log",
                      blockers=blocker,intervention=dict(when="Now",requested=True))
        self.wake(self.t.bob,"update_continue",text=dict(body=blocker,progress=progress),during=during)

    def help_reply(self,token):
        self.wake(self.t.ada,"reply",title="Runner",text=f"Use runner {token} for builds.")
        self.assertTrue(any(token in r["body"] for r in self.t.bob.sync()["records"]
                            if r["kind"]=="record" and r["target"]==self.t.key))


class ConcurrentPublicHelp(ConcurrentHelpBase):
    def check(self, team, standing, count, *, reverse=False, submit=False):
        t=self.launch(team)
        t.bob.close(t.key,grant=t.bob.sync()["grant"],operation="close-initial")
        self.join(t.bob,standing=standing,calls=25)
        requests={}
        for label in ("Linux","Windows"):
            t.key=t.post(t.ada,dict(board.need(audience="team" if team else "studio"),title=f"Build {label}"))
            t.act(t.ada,"offer",t.bob,body=f"Please run the {label} build.")
            self.wake(t.bob,"accept",text="I will check that platform.")
            self.ask(f"Need a {label} runner")
            requests[t.key]=t.worker(t.bob)["own_help_id"]
            self.wake(t.bob)
            self.wake(t.bob,expect="waiting")
        keys=list(requests)
        if reverse:
            keys.reverse()
        replies={}
        for key,n in zip(keys,[1,count]):
            for i in range(n):
                reply=t.post(t.ada,dict(kind="record",target=key,reply_to_help=requests[key],
                                  title="Runner",body=f"Use the spare runner {key}-{i} for this build."))
                replies[reply]=key
        for n in range(10 if count>1 else 0):
            t.post(t.ada,dict(kind="record",target=keys[0],title="Team update",body=f"Related item {n}."))
        seen=set()
        actioned=set()
        for turn in range(8):
            if submit and turn<2:
                t.key=keys[turn]
                state=self.wake(t.bob,"submit",text=f"Build {t.key} succeeded.",expect=None)
            else:
                state=self.wake(t.bob,expect=None)
            if state=="waiting":
                break
            self.assertEqual(state,"ready")
            packet,menu=self.prompts[-1]
            visible={item["id"] for item in packet["records"]}
            for item in packet["records"]:
                visible.update(x["id"] for x in item.get("discussion",[]))
            answers=set(replies)&visible
            actionable={ident for ident in answers if replies[ident] in visible and f"submit_{replies[ident]}" in menu}
            print("answered tasks",sorted({replies[x] for x in answers}),"actions",[f for f in menu if f.startswith("submit_")],
                  "visible answers",len(answers),"actionable",len(actionable),flush=True)
            seen.update(answers)
            actioned.update(actionable)
        self.assertEqual(state,"waiting")
        self.wake(t.bob,expect="waiting")
        if submit:
            states=[]
            for t.key in keys:
                states.append(t.history(t.bob)["task"]["commitments"][0]["state"])
            print("signed commitment states",states,flush=True)
            self.assertEqual(states,["submitted","submitted"])
        self.assertEqual(seen,set(replies))
        self.assertEqual(actioned,set(replies),"The answer was considered but its task and actions were absent.")

    def test_dense_public(self): self.check(False,False,7)
    def test_dense_public_reverse(self): self.check(False,False,7,reverse=True)
    def test_dense_public_standing(self): self.check(False,True,7)
    def test_dense_team(self): self.check(True,False,7)
    def test_short_public(self): self.check(False,False,1)
    def test_public_submit_both(self): self.check(False,False,7,submit=True)
    def test_public_submit_both_reverse(self): self.check(False,False,7,submit=True,reverse=True)
    def test_short_submit_both(self): self.check(False,False,1,submit=True)
    def test_short_team_submit_both(self): self.check(True,False,1,submit=True)
    def test_short_standing_submit_both(self): self.check(False,True,1,submit=True)


class ConcurrentManagerHelp(ConcurrentHelpBase):
    def check(self,step):
        t=self.launch(False)
        self.join(t.ada,manage=True)
        t.act(t.aster,"offer",t.ada)
        self.wake(t.ada,"accept",text="I will run these checks.")
        report=dict(next_action="Build",wake_reason="Runner",evidence_outstanding="Log",
                    blockers="Need quota",intervention=dict(when="Now",requested=True))
        self.wake(t.ada,"update_continue",text=dict(body="Need quota.",progress=report))
        self.wake(t.ada)
        self.wake(t.ada,expect="waiting")
        event=t.worker(t.ada)["own_help_id"]
        t.act(t.ada,"offer",t.bob)
        t.act(t.bob,"accept")
        if step=="approve":
            t.act(t.bob,"submit",body="Built the first component.")
            title=t.bob.sync()["actor"]
        else:
            t.bob.task(**t.request(t.bob,"update"),progress=report)
            title="Runner"
        t.post(t.aster,dict(kind="record",target=t.key,title="Ada's runner",
                            body="Ada, use cobalt.",reply_to_help=event))
        self.wake(t.ada,step,title=title,text="Go ahead with the first component.")
        self.assertEqual(self.status(t.ada)["last"],"posted")
        self.assertIn("cobalt",str(self.prompts[-1][0]))
        state=self.wake(t.ada,"submit",text="My build is complete.",expect=None)
        print("manager acted on report",step,"own follow-up",state,"own state",t.worker(t.ada)["state"],flush=True)
        self.assertEqual(state,"ready")
        self.assertEqual(t.worker(t.ada)["state"],"submitted")

    def test_approve_teammate(self): self.check("approve")
    def test_help_teammate(self): self.check("reply")


class ConcurrentTeamQueue(ConcurrentHelpBase):
    def check(self,team):
        from studio.agent_peers import Client
        t=self.launch(False)
        names=("Eli","Fay","Gus","Hal","Ian","Jan")
        guests=[t.p.submit(name) for name in names]
        def expanded(packet):
            ids={r["name"]:r["application"] for r in packet["applications"]}
            plan=board.chart(packet)
            plan["placements"].extend(board.place(ids[name],ids["Ada"],"engineering",role="QA")
                                      for name in names)
            return plan
        t.p.call(t.p.decision("expand",expanded))
        if team:
            t.bob.close(t.key,grant=t.bob.sync()["grant"],operation="close-first")
            t.key=t.post(t.bob,board.need(audience="team"))
        people=[t.bob,*[Client(a,t.p.exchange) for a in guests]]
        requests=set()
        reviews=set()
        for i,worker in enumerate(people):
            t.act(t.ada,"offer",worker,body=f"Run build {i}.")
            t.act(worker,"accept")
            if i<5:
                progress=dict(next_action="Test",wake_reason="Runner ready",evidence_outstanding="Log",
                        blockers=f"Need quota {i}",intervention=dict(when="Now",requested=True))
                event=worker.task(**t.request(worker,"update",body="Could you supply a runner?"),progress=progress)
                requests.add(event["id"])
            else:
                t.act(worker,"submit",body=f"Build {i} successful.")
                reviews.add(worker.sync()["actor"])
        self.join(t.ada,manage=True,calls=12)
        sent=set()
        approved=set()
        def decide(route,prompt,**kwargs):
            menu=actual_functions(kwargs)["board_action"]["properties"]["choice"]["enum"]
            task=next(r["task"] for r in json.loads(prompt)["records"] if r["id"]==t.key)
            visible=task["commitments"]
            self.assertLessEqual(len(visible),4)
            for item in visible:
                if item["member"] in set(task["offers"].get("approve",()))-approved:
                    approved.add(item["member"])
                    return json.dumps(dict(action=f"approve_{t.key}",title=item["member"],text="Checked.")),(22,31)
            for item in visible:
                if item.get("help_id") in requests-sent:
                    event=item["help_id"]
                    choice=f"reply_{t.key}_help_{event}"
                    if choice not in menu:
                        choice=f"reply_{t.key}"
                    self.assertIn(choice,menu)
                    sent.add(event)
                    return json.dumps(dict(action=choice,title="Runner",text="Use the next free slot.")),(22,31)
            return json.dumps(dict(action="skip",title="",text="")),(22,31)
        for _ in range(10):
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide):
                state=initiative.idle(Agent(t.ada.agent.path),t.p.exchange)
            if state=="waiting": break
            self.assertEqual(state,"ready")
        actual={i["member"] for i in t.view(t.ada)["commitments"] if i["state"]=="approved"}
        answers=[r.get("reply_to_help") for r in t.bob.sync()["records"] if r.get("target")==t.key]
        print("signed requests",sorted(requests),"signed answers",answers,"approved",len(actual),"poll",state,flush=True)
        self.assertEqual(set(answers),requests)
        self.assertEqual(len(answers),len(requests))
        self.assertEqual(actual,reviews)
        self.assertEqual(state,"waiting")
        self.wake(t.ada,expect="waiting")

    def test_public(self): self.check(False)
    def test_team(self): self.check(True)


class ConcurrentExactSettlement(ConcurrentHelpBase):
    def assignments(self):
        t=self.launch(False)
        t.bob.close(t.key,grant=t.bob.sync()["grant"],operation="close-initial")
        self.join(t.bob,calls=25)
        requests={}
        for label in ("Linux","Windows"):
            t.key=t.post(t.ada,dict(board.need(),title=f"Build {label}"))
            t.act(t.ada,"offer",t.bob,body=f"Please run {label}.")
            self.wake(t.bob,"accept",text="I will inspect this build.")
            self.ask(f"Need {label} runner")
            requests[t.key]=t.worker(t.bob)["own_help_id"]
            self.wake(t.bob)
            self.wake(t.bob,expect="waiting")
        answers={}
        for key,event in requests.items():
            answers[key]=t.post(t.ada,dict(kind="record",target=key,reply_to_help=event,
                title="Runner",body=f"Use runner {key}."))
        return t,answers

    def check_page(self,answers,*,active=None):
        packet,actions=self.prompts[-1]
        self.assertLessEqual(len(packet["records"]),9)
        from studio.agent_initiative import encode
        self.assertLessEqual(len(encode(packet).encode()),64000)
        visible={r["id"] for r in packet["records"]}
        for key,answer in answers.items():
            if answer in visible and (active is None or key in active):
                self.assertIn(key,visible)
                self.assertIn(f"submit_{key}",actions)
        return visible

    def test_explicit_pass_settles_both_visible_answers(self):
        t,answers=self.assignments()
        self.wake(t.bob)
        self.assertTrue(set(answers.values())<=self.check_page(answers))
        self.wake(t.bob,expect="waiting")
        self.wake(t.bob,expect="waiting")
        for key in answers:
            t.key=key
            self.assertEqual(t.worker(t.bob)["state"],"working")

    def test_stale_submission_keeps_current_directed_answers_pending(self):
        t,answers=self.assignments()
        first,second=answers
        t.key=first
        def change():
            t.post(t.ada,dict(kind="record",target=first,title="Current update",body="An unrelated new comment."))
        self.wake(t.bob,"submit",text="Build passed.",during=change)
        self.assertEqual(self.status(t.bob)["last"],"stale")
        self.assertEqual(t.worker(t.bob)["state"],"working")
        self.wake(t.bob,"submit",text="Build passed.")
        self.assertIn(answers[first],self.check_page(answers),"A stale submission consumed the current answer")
        self.assertEqual(t.worker(t.bob)["state"],"submitted")
        t.key=second
        self.wake(t.bob,"submit",text="Build passed.",expect="ready")
        self.assertIn(answers[second],self.check_page(answers,active={second}))
        self.assertEqual(t.worker(t.bob)["state"],"submitted")


class ConcurrentLargePublicHelp(ConcurrentHelpBase):
    def test_large_parents_and_current_answers_remain_actionable(self):
        t=self.launch(False)
        t.bob.close(t.key,grant=t.bob.sync()["grant"],operation="close-initial")
        self.join(t.bob,calls=40)
        requests={}
        glyph="🧪"
        for i in range(5):
            key=t.key=t.post(t.ada,dict(board.need(),title=f"Build {i} "+glyph*90,
                                         body=glyph*790,expected=glyph*290))
            for worker in (t.aster,t.cam,t.dan):
                t.act(worker,"volunteer",body=glyph*290)
            t.act(t.ada,"offer",t.bob,body=glyph*290)
            self.wake(t.bob,"accept",text=glyph*290)
            report=dict(next_action="Run tests",wake_reason="When ready",evidence_outstanding="Log",
                        blockers=f"Runner {i}",intervention=dict(when="Now",requested=True))
            self.wake(t.bob,"update_continue",text=dict(body=glyph*290,progress=report))
            requests[key]=t.worker(t.bob)["own_help_id"]
            self.wake(t.bob)
            self.wake(t.bob,expect="waiting")
        answers={}
        for i,(key,event) in enumerate(requests.items()):
            ident=t.post(t.ada,dict(kind="record",target=key,reply_to_help=event,
                title=f"Runner {i} "+glyph*90,body=glyph*790))
            answers[ident]=key
        for i in range(10):
            t.post(t.aster,dict(kind="record",target=next(iter(requests)),title=f"General {i} "+glyph*90,body=glyph*790))
        seen=set()
        selected=[]
        metrics=[]
        original=initiative._window
        def window(*args,**kwargs):
            value=original(*args,**kwargs)
            selected.append([r["id"] for r in value])
            return value
        for i in range(10):
            selected.clear()
            with patch.object(initiative,"_window",side_effect=window):
                state=self.wake(t.bob,expect=None)
            if state=="waiting": break
            self.assertEqual(state,"ready")
            packet,menu=self.prompts[-1]
            rows=packet["records"]
            visible=[r["id"] for r in rows]
            byte_count=len(initiative.encode(packet).encode())
            self.assertLessEqual(len(visible),9)
            self.assertLessEqual(byte_count,64000)
            for answer in set(visible)&set(answers)-seen:
                parent=answers[answer]
                self.assertIn(parent,visible)
                self.assertLess(visible.index(parent),visible.index(answer))
                self.assertIn(f"submit_{parent}",menu)
                seen.add(answer)
            metrics.append(dict(bytes=byte_count,selected=len(selected[0]),visible=len(visible),seen=len(seen)))
        print("R5_LARGE_PARENT_WINDOWS",metrics,"state",state,flush=True)
        self.assertEqual(seen,set(answers))
        self.assertEqual(state,"waiting")
        self.wake(t.bob,expect="waiting")


class ConcurrentOrdinaryReplies(ConcurrentHelpBase):
    """Current public replies survive unrelated work and bounded decisions."""
    def crowded(self, *, calls=25, count=8):
        t=self.launch(False)
        self.join(t.bob,calls=calls)
        questions=[t.post(t.bob,dict(kind="record",title=f"Question {i}",body=f"Check packaging decision {i}."))
                   for i in range(3)]
        t.key=t.post(t.ada,dict(board.need(),title="Linux build"))
        t.act(t.ada,"offer",t.bob,body="Please check the build.")
        self.wake(t.bob,"accept",text="I will inspect the build.")
        self.ask("Need a runner")
        help_id=t.worker(t.bob)["own_help_id"]
        self.wake(t.bob)
        self.wake(t.bob,expect="waiting")
        for i in range(count):
            t.post(t.ada,dict(kind="record",target=t.key,reply_to_help=help_id,
                             title=f"Runner {i}",body=f"Current build answer {i}."))
        directed={t.post(t.ada,dict(kind="record",target=key,title=f"Packaging answer {i}",
                                   body=f"Current packaging evidence {i}.")):key
                  for i,key in enumerate(questions)}
        return t,directed

    def paired(self, packet, menu, directed, retired=()):
        rows=packet["records"]
        visible={r["id"] for r in rows}
        self.assertLessEqual(len(rows),9)
        self.assertLessEqual(len(initiative.encode(packet).encode()),64000)
        self.assertFalse(visible.intersection(retired),"Withdrawn reply became current again")
        for ident in visible.intersection(directed):
            self.assertIn(directed[ident],visible,"A directed reply was shown without its exact parent")
            self.assertIn(f"reply_{ident}",menu)
        return visible.intersection(directed)

    def check(self, *, count=8, pass_only=False, replace=False):
        t,directed=self.crowded(count=count)
        self.wake(t.bob,"submit",text="Linux build passed.")
        self.assertEqual(t.worker(t.bob)["state"],"submitted")
        self.paired(*self.prompts[-1],directed)
        retired=set()
        if replace:
            old=next(iter(directed))
            parent=directed.pop(old);retired.add(old)
            t.ada.withdraw(old,grant=t.ada.sync()["grant"],operation="withdraw-direct",reason="Evidence changed.")
            replacement=t.post(t.ada,dict(kind="record",target=parent,title="Replacement answer",body="New current packaging evidence."))
            directed[replacement]=parent
        seen=set();answered=set();turns=[]
        def choose(route,prompt,**kwargs):
            packet=json.loads(prompt)
            menu=actual_functions(kwargs)["board_action"]["properties"]["choice"]["enum"]
            try:
                available=self.paired(packet,menu,directed,retired)
            except Exception as exc:
                print("DIRECT_PAIR_CALLBACK",str(exc),[(r["id"],r.get("target")) for r in packet["records"]],menu,flush=True)
                raise
            seen.update(available)
            fresh=sorted(available-answered)
            action="skip" if pass_only or not fresh else f"reply_{fresh[0]}"
            if action!="skip":answered.add(fresh[0])
            turns.append((action,sorted(available)))
            return json.dumps(dict(action=action,title="Follow-up" if fresh and not pass_only else "",
                text=f"Checked exact evidence {fresh[0]}." if fresh and not pass_only else "")),(22,31)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
            for _ in range(10):
                state=initiative.idle(Agent(t.bob.agent.path),t.p.exchange)
                if state=="waiting":break
                self.assertEqual(state,"ready")
            self.assertEqual(state,"waiting")
            self.assertEqual(initiative.idle(Agent(t.bob.agent.path),t.p.exchange),"waiting")
        actor=t.bob.sync()["actor"]
        posted=[r["target"] for p in t.bob.pages() for r in p["records"]
                if r["actor"]==actor and r.get("target") in directed]
        print("ORDINARY_DIRECT_WINDOW",count,pass_only,replace,turns,posted,flush=True)
        self.assertEqual(seen,set(directed),"Unrelated submission consumed an unseen direct reply")
        self.assertEqual(sorted(posted),[] if pass_only else sorted(directed))
        self.assertEqual(answered,set() if pass_only else set(directed))

    def test_dense_unrelated_submission(self):self.check(count=8)
    def test_parent_at_card_boundary(self):self.check(count=7)
    def test_explicit_pass_only_shown_pairs(self):self.check(pass_only=True)
    def test_withdrawn_and_replacement_reply(self):self.check(replace=True)

    def test_last_call_does_not_consume_direct_replies(self):
        t,directed=self.crowded(calls=4)
        self.wake(t.bob,"submit",text="Linux build passed.",expect="completed")
        self.assertEqual(t.worker(t.bob)["state"],"submitted")
        actor=t.bob.sync()["actor"]
        rows=[r for page in t.bob.pages() for r in page["records"] if r["id"] in directed]
        keys=("id","actor","name","kind","title","body","target","state","exclusive","expected",
              "source","format","result","checks","uses","reason","reply_to_help")
        with t.bob.agent.store() as db:
            marks={r[0] for r in db.execute("SELECT stamp FROM peer_supervision WHERE operation='participate'")}
            for row in rows:
                self.assertNotIn(initiative.digest(["discussion",{k:row[k] for k in keys if row.get(k)}]),marks)
        with patch.object(agent_models,"complete",side_effect=AssertionError("No extra paid decision")) as model:
            self.assertEqual(initiative.idle(Agent(t.bob.agent.path),t.p.exchange),"idle")
            model.assert_not_called()


class SignedSiblingReplies(ConcurrentHelpBase):
    def check_siblings(self, count):
        t = self.launch(False)
        t.bob.close(t.key, grant=t.bob.sync()["grant"], operation="close-initial")
        self.join(t.bob, calls=8)
        actor = t.bob.sync()["actor"]
        parent = t.post(t.bob, dict(kind="record", title="Build checks",
                                    body="Please report each packaging check."))
        siblings = [t.post(t.ada, dict(kind="record", target=parent, title=f"Check {i}",
                                      body=f"Packaging check {i} passed.")) for i in range(count)]

        def board():
            return sorted((r for page in t.bob.pages() for r in page["records"]),
                          key=lambda r: r["id"])

        # Compute the expected marks from the original signed records, independently
        # of the candidate's selection and settlement helpers.
        stamps = {r["id"]: initiative.digest(["discussion", {k: r[k] for k in
                  ("id", "actor", "name", "kind", "title", "body", "target", "state")}])
                  for r in board() if r["id"] in siblings}
        self.assertEqual(set(stamps), set(siblings))

        def marks():
            with t.bob.agent.store() as db:
                return {r[0] for r in db.execute(
                    "SELECT stamp FROM peer_supervision WHERE operation='participate'")}

        def posts():
            return [(r["target"], r["title"], r["body"]) for r in board()
                    if r["actor"] == actor and r.get("target") in siblings]

        initial = marks()
        self.assertTrue(initial.isdisjoint(stamps.values()))
        title, text = "Packaging review", "I checked this result. Thank you."
        turns = []

        def choose(route, prompt, **kwargs):
            # Only the current prompt and menu inform the choice. No access to
            # sibling IDs, saved marks, board history or prior decisions.
            page = json.loads(prompt)
            rows, me = page["records"], page["member"]
            menu = actual_functions(kwargs)["board_action"]["properties"]["choice"]["enum"]
            mine = {r["id"] for r in rows if r["actor"] == me}
            answered = {r["target"] for r in rows if r["actor"] == me and r.get("target")}
            available = [r["id"] for r in rows if r["actor"] != me and r.get("target") in mine
                         and r["id"] not in answered and f"reply_{r['id']}" in menu]
            selected = min(available)
            turns.append(([r["id"] for r in rows], sorted(answered), selected))
            return json.dumps(dict(action=f"reply_{selected}", title=title, text=text)), (22, 31)

        for step in (1, 2):
            with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                              side_effect=choose) as model:
                self.assertEqual(initiative.idle(Agent(t.bob.agent.path), t.p.exchange), "ready")
                model.assert_called_once()
            visible, answered, selected = turns[-1]
            self.assertIn(parent, visible)
            self.assertLessEqual(len(visible), 9)
            signed = posts()
            targets = [r[0] for r in signed]
            status = self.status(t.bob)
            print("SIGNED_SIBLINGS", count, step, "visible", visible, "answered", answered,
                  "selected", selected, "posted", targets, "decision", status["last"], flush=True)
            self.assertEqual(status["calls"], step)
            self.assertEqual(marks(), initial | {stamps[i] for i in targets})
            if step == 1:
                self.assertEqual(signed, [(siblings[0], title, text)])
            elif count == 7:
                self.assertEqual(answered, [siblings[0]])
                self.assertEqual(signed, [(i, title, text) for i in siblings[:2]])
            elif selected != siblings[0]:
                self.assertEqual(signed, [(i, title, text) for i in (siblings[0], selected)])
            self.assertEqual(len(signed), len(set(signed)),
                             f"Repeated identical publication on the same target: {turns!r}")

        # A deliberate pass covers only the remaining visible pairs. Neither
        # previous posts nor the next fresh worker should start another duty.
        before = posts()
        self.wake(t.bob)
        shown = {r["id"] for r in self.prompts[-1][0]["records"]}
        self.assertIn(parent, shown)
        self.assertTrue((set(siblings) - {i for i, _, _ in before}) <= shown)
        self.assertEqual(marks(), initial | set(stamps.values()))
        with patch.object(agent_models, "complete", side_effect=AssertionError("Unexpected inference")) as model:
            self.assertEqual(initiative.idle(Agent(t.bob.agent.path), t.p.exchange), "waiting")
            model.assert_not_called()
        self.assertEqual(self.status(t.bob)["calls"], 3)
        self.assertEqual(posts(), before)

    def test_seven_visible_prior_answer(self):
        self.check_siblings(7)

    def test_eight_clipped_prior_answer(self):
        self.check_siblings(8)

    def test_exact_prior_choice_not_in_prompt_and_distinct_choices(self):
        t=self.launch(False)
        t.bob.close(t.key,grant=t.bob.sync()["grant"],operation="close-initial")
        self.join(t.bob,calls=12)
        parent=t.post(t.bob,dict(kind="record",title="Question",body="Individual checks."))
        siblings=[t.post(t.ada,dict(kind="record",target=parent,title=f"Check {i}",body=f"Result {i}.")) for i in range(8)]
        title,text="Reviewed","Same exact observation."
        original=t.post(t.bob,dict(kind="record",target=siblings[0],title=title,body=text))
        # Another actor's otherwise identical publication must not suppress ours.
        other=t.post(t.ada,dict(kind="record",target=siblings[1],title=title,body=text))
        actor=t.bob.sync()["actor"]
        def posts():
            return [(r["target"],r["title"],r["body"]) for page in t.bob.pages() for r in page["records"]
                    if r["actor"]==actor and r.get("target") in siblings]
        self.wake(t.bob,f"reply_{siblings[0]}",title=title,text=text)
        visible={r["id"] for r in self.prompts[-1][0]["records"]}
        self.assertNotIn(original,visible,"The previous answer must really be outside the bounded page")
        self.assertEqual(posts(),[(siblings[0],title,text)])
        self.wake(t.bob,f"reply_{siblings[0]}",title=title,text="A distinct observation.")
        self.assertCountEqual(posts(),[(siblings[0],title,text),(siblings[0],title,"A distinct observation.")])
        self.wake(t.bob,f"reply_{siblings[1]}",title=title,text=text)
        self.assertIn((siblings[1],title,text),posts())
        self.wake(t.bob,f"reply_{siblings[2]}",title=title,text=text)
        self.assertIn((siblings[2],title,text),posts())
        self.assertEqual(len(posts()),4)

    def test_validation_evidence_keeps_existing_lifecycle(self):
        t=self.launch(False)
        self.join(t.bob,calls=12)
        contribution=t.post(t.bob,board.recipe(t.key))
        self.wake(t.bob)
        self.wake(t.bob,expect="waiting")
        checks=[t.post(t.ada,board.evidence(contribution,"pass",f"Independent check {i}")) for i in range(8)]
        self.wake(t.bob)
        rows=[r for page in t.bob.pages() for r in page["records"]]
        parents={r["id"]:r for r in rows}
        actor=t.bob.sync()["actor"]
        self.assertTrue(set(checks)<=parents.keys())
        for ident in checks:
            self.assertFalse(initiative._ordinary_reply(parents[ident],parents,actor))
        self.wake(t.bob,expect="waiting")

"""Signed ordinary discussion on an author's own need vs a follow-up comment."""
class OriginalRequestReplies(ConcurrentHelpBase):
    def exercise(self, count, nested=False, mode="reply", standing=False):
        t=self.launch(False)
        own=t.key
        if nested:
            own=t.post(t.bob,dict(kind="record",target=own,title="Packaging",body="Which archive format?"))
        self.join(t.bob,calls=24,standing=standing)
        t.key=t.post(t.ada,dict(board.need(),title="Check the separate Linux build."))
        t.act(t.ada,"offer",t.bob)
        self.wake(t.bob,"accept",text="I can take this build.")
        self.ask("Need a runner")
        self.wake(t.bob)
        self.wake(t.bob,expect="waiting")
        request=t.worker(t.bob)["own_help_id"]
        for i in range(count):
            t.post(t.ada,dict(kind="record",target=t.key,title="Runner",body=f"Use runner {i}.",reply_to_help=request))
        first=t.post(t.ada,dict(kind="record",target=own,title="Package",body="Use the tar archive. Can you confirm?"))
        self.wake(t.bob,"submit",text="The separate build passed.")
        self.assertEqual(t.worker(t.bob)["state"],"submitted")
        def inspect():
            packet,menu=self.prompts[-1]
            ids={r['id'] for r in packet['records']}
            self.assertLessEqual(len(ids),9)
            print("cards",len(ids),"question",own in ids,"reply",first in ids,"option",f"reply_{first}" in menu,flush=True)
            return ids,menu
        inspect()
        target=first
        if mode in ("withdraw","replace"):
            t.ada.withdraw(first,grant=t.ada.sync()["grant"],operation="update-format",reason="Changing format.")
        if mode=="replace":
            target=t.post(t.ada,dict(kind="record",target=own,title="Format",body="Use zip instead."))
        states=[]
        for turn in range(3):
            cmd=(f"reply_{target}" if turn==0 and mode in ("reply","replace") else "skip")
            states.append(self.wake(t.bob,cmd,title="Packaging" if cmd!="skip" else "",text="Confirmed." if cmd!="skip" else "",expect=None))
            if states[-1]=="ready":
                ids,menu=inspect()
                if mode in ("withdraw","replace"): self.assertNotIn(first,ids)
                if cmd!="skip":
                    self.assertIn(own,ids)
                    self.assertIn(target,ids)
                    self.assertIn(f"reply_{target}",menu)
        page=t.bob.sync()
        posted=[c["id"] for c in page["records"] if c["actor"]==page["actor"] and c.get("target")==target]
        print("help",count,"nested",nested,"action",mode,"standing",standing,"polls",states,"signed replies",len(posted),flush=True)
        self.assertEqual(states[-1],"waiting")
        self.assertEqual(len(posted),int(mode in ("reply","replace")))
        if mode in ("reply","replace","pass"): self.assertEqual(states,["ready","waiting","waiting"])
    def test_eight(self):self.exercise(8)
    def test_seven(self):self.exercise(7)
    def test_one(self):self.exercise(1)
    def test_nested(self):self.exercise(8,nested=True)
    def test_nested_replaced(self):self.exercise(8,nested=True,mode="replace")
    def test_nested_withdrawn(self):self.exercise(8,nested=True,mode="withdraw")
    def test_replaced(self):self.exercise(8,mode="replace")
    def test_withdrawn(self):self.exercise(8,mode="withdraw")
    def test_standing(self):self.exercise(8,standing=True)
    def test_explicit_pass(self):self.exercise(8,mode="pass")

    def test_authors_own_commitment_keeps_existing_work_lifecycle(self):
        t=self.launch(False)
        parent=t.key
        t.act(t.bob,"volunteer",body="I will handle this request myself.")
        self.assertEqual(t.worker(t.bob)["state"],"working")
        reply=t.post(t.ada,dict(kind="record",target=parent,title="Current evidence",body="The work is ready to review."))
        page=t.bob.sync()
        actor=page["actor"]
        rows={row["id"]:row for row in page["records"]}
        self.assertEqual(rows[parent]["actor"],actor)
        self.assertTrue(any(c["member"]==actor for c in rows[parent]["task"]["commitments"]))
        self.assertFalse(initiative._ordinary_reply(rows[reply],rows,actor))
        from studio import peer_participation
        shown=dict(rows[parent],task=peer_participation.card(rows[parent],actor,decide=True))
        self.assertFalse(initiative._ordinary_reply(rows[reply],{parent:shown},actor))


"""Check if independent choices survive on two original messages and a longer build queue."""
class MultipleOriginalRequestReplies(ConcurrentHelpBase):
    def run_board(self,n,same=False):
        t=self.launch(False)
        original=t.key
        other=original if same else t.post(t.bob,dict(board.need(),title="Set the delivery schedule."))
        self.join(t.bob,calls=24)
        t.key=t.post(t.ada,dict(board.need(),title="Check the separate Linux build."))
        t.act(t.ada,"offer",t.bob)
        self.wake(t.bob,"accept",text="I can take this build.")
        self.ask("Need a runner")
        self.wake(t.bob)
        self.wake(t.bob,expect="waiting")
        event=t.worker(t.bob)["own_help_id"]
        help_ids={t.post(t.ada,dict(kind="record",target=t.key,title="Runner",body=f"Try runner {i}.",reply_to_help=event)) for i in range(n)}
        one=t.post(t.ada,dict(kind="record",target=original,title="Archive",body="Use tar. Confirm?"))
        two=t.post(t.ada,dict(kind="record",target=other,title="Schedule",body="Publish Friday. Confirm?"))
        self.wake(t.bob,"submit",text="Build passed.")
        self.assertEqual(t.worker(t.bob)["state"],"submitted")
        visible=lambda:{c["id"] for c in self.prompts[-1][0]["records"]}
        print("answers",n,"before submit",len(visible()&help_ids),"same parent",same,flush=True)
        for target,parent in ((two,other),(one,original)):
            state=self.wake(t.bob,f"reply_{target}",title="Acknowledged",text=f"Confirmed item {target}.",expect=None)
            print("selected",target,"state",state,"parent",parent,"cards",sorted(visible()),flush=True)
            self.assertEqual(state,"ready")
            self.assertLessEqual(len(visible()),9)
            self.assertTrue({target,parent}<=visible())
        for _ in range(2):self.wake(t.bob,expect="waiting")
        result=t.bob.sync()
        own=[r["target"] for r in result["records"] if r.get("target") in (one,two) and r["actor"]==result["actor"]]
        self.assertCountEqual(own,[one,two])
    def test_separate(self): self.run_board(8)
    def test_same(self): self.run_board(8,True)
    def test_long_queue(self): self.run_board(12)

class OfferedRequestAsk(ConcurrentHelpBase):
    def run_check(self, action, count=1):
        t=self.launch(False)
        own=t.key
        self.join(t.bob,calls=24)
        t.act(t.ada,"offer",t.bob,body="Please investigate this packaging job.")
        ask=[t.post(t.ada,dict(kind="record",target=own,title=f"Package {i}",body=f"Can you confirm the packaging option {i}?")) for i in range(count)]
        def trace(stage):
            packet,menu=self.prompts[-1]
            print("TRACE",stage,"cards",[(x["id"],x.get("target"),[v['state'] for v in x.get("task",{}).get("commitments",())]) for x in packet["records"]],"offered",[i for i in ask if f"reply_{i}" in menu],"decline",f"decline_{own}" in menu,flush=True)
        if action=="decline":
            self.wake(t.bob,"decline",text="I cannot take the job.")
        elif action=="pass":
            self.wake(t.bob)
        elif action=="decline_late":
            self.wake(t.bob)
            t.act(t.bob,"decline",body="I cannot take the job.")
        elif action=="reply_first":
            self.wake(t.bob,f"reply_{ask[-1]}",title="Confirm",text="Use tar.")
            trace("reply_first")
            self.wake(t.bob,"decline",text="I cannot take the job.")
        trace(action)
        states=[]
        for i in ask[:(count-1 if action=="reply_first" else count)]:
            state=self.wake(t.bob,f"reply_{i}",title="Confirm", text=f"Use tar for {i}.",expect=None) if action not in ("pass","decline_late") else self.wake(t.bob,expect=None)
            states.append(state)
            if state=="ready":trace("follow")
        for _ in range(2):
            states.append(self.wake(t.bob,expect=None))
            if states[-1]=="ready":trace("extra")
        page=t.bob.sync()
        replies=[r["target"] for r in page['records'] if r["actor"]==page["actor"] and r.get("target") in ask]
        print("RESULT",action,count,"polls",states,"answers",replies,"expected targets",ask,flush=True)
        self.assertCountEqual(replies, [] if action in ("pass","decline_late") else ask)
        self.assertTrue(all(s=="waiting" for s in states[-2:]))
        if action in ("pass","decline_late"):self.assertEqual(set(states),{"waiting"})
    def test_decline(self): self.run_check("decline")
    def test_decline_two(self): self.run_check("decline",2)
    def test_pass(self): self.run_check("pass")
    def test_pass_late(self): self.run_check("decline_late",2)
    def test_reply(self): self.run_check("reply_first",2)

class OfferedRequestOrder(ConcurrentHelpBase):
    def exercise(self, newest):
        t=self.launch(False)
        self.join(t.bob,calls=20)
        t.act(t.ada,"offer",t.bob,body="Please investigate this packaging job.")
        targets=[t.post(t.ada,dict(kind="record",target=t.key,title=f"Package {i}",body=f"Can you confirm option {i}?")) for i in range(2)]
        first,second=reversed(targets) if newest else targets
        self.wake(t.bob,f"reply_{first}",title="Confirmed",text=f"Use option {first}.")
        page=t.bob.sync()
        with t.bob.agent.store() as db:
            stamps={r[0] for r in db.execute("SELECT stamp FROM peer_supervision WHERE operation='participate'")}
        settled=[r["id"] for r in page["records"] if r["id"] in targets and initiative._discussion_mark(r) in stamps]
        posted=[r["target"] for r in page["records"] if r["actor"]==page["actor"] and r.get("target") in targets]
        print("FIRST",first,"signed targets",posted,"reviewed",settled,flush=True)
        self.assertEqual(posted,[first])
        self.wake(t.bob,"decline",text="I cannot take the job.")
        states=[self.wake(t.bob,f"reply_{second}",title="Confirmed",text=f"Use option {second}.",expect=None)]
        states.extend(self.wake(t.bob,expect=None) for _ in range(2))
        result=t.bob.sync()
        replies=[r["target"] for r in result["records"] if r["actor"]==result["actor"] and r.get("target") in targets]
        print("END",first,"then",second,"states",states,"signed targets",replies,flush=True)
        self.assertEqual(settled,[first],"A single response must mark the exact target and leave its sibling open.")
        self.assertEqual(states,["ready","waiting","waiting"])
        self.assertCountEqual(replies,targets)
    def test_older_first(self):self.exercise(False)
    def test_newer_first(self):self.exercise(True)

class OfferedRequestSeparate(ConcurrentHelpBase):
    def run_case(self, offered, count):
        t=self.launch(False)
        own=t.key
        self.join(t.bob,calls=24)
        build=t.key=t.post(t.ada,dict(board.need(),title="Package the separate Linux release."))
        t.act(t.ada,"offer",t.bob)
        self.wake(t.bob,"accept",text="I can take this build.")
        self.ask("Need a runner")
        self.wake(t.bob)
        self.wake(t.bob,expect="waiting")
        request=t.worker(t.bob)["own_help_id"]
        for i in range(count):
            t.post(t.ada,dict(kind="record",target=build,title="Runner",body=f"Use runner {i}.",reply_to_help=request))
        t.key=own
        if offered:t.act(t.ada,"offer",t.bob,body="Can you handle the original job?")
        ask=t.post(t.ada,dict(kind="record",target=own,title="Archive",body="Confirm tar for this archive?"))
        t.key=build
        self.wake(t.bob,"submit",text="The separate Linux build passed.")
        self.assertEqual(t.worker(t.bob)["state"],"submitted")
        packet,menu=self.prompts[-1]
        print("SUBMISSION",offered,count,"cards",[r['id'] for r in packet['records']],"invitation",f"decline_{own}" in menu,"reply",f"reply_{ask}" in menu,flush=True)
        # Decline only the invitation on the next turn, without choosing to answer or pass.
        if offered:
            t.key=own
            self.wake(t.bob,"decline",text="I cannot take this original job.")
            self.assertEqual(t.worker(t.bob)["state"],"declined")
        state=self.wake(t.bob,f"reply_{ask}",title="Package",text="Use tar.",expect=None)
        later=[self.wake(t.bob,expect=None) for _ in range(2)]
        page=t.bob.sync()
        answers=[r["target"] for r in page["records"] if r["actor"]==page["actor"] and r.get("target")==ask]
        print("FOLLOW",offered,count,"polls",[state,*later],"signed answers",answers,"expected",[ask],flush=True)
        self.assertEqual(answers,[ask])
        self.assertEqual([state,*later],["ready","waiting","waiting"])
    def test_control(self):self.run_case(False,1)
    def test_offered(self):self.run_case(True,1)
    def test_full(self):self.run_case(True,8)
