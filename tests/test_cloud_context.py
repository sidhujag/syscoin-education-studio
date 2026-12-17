"""Offline wire samples from synthetic hosted work. No account, provider, network or PG."""
import json
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch
from tests import test_org_runtime as runtime, test_cloud_provider as wire
from studio import cloud_provider, org_chat, org_store as store

MODEL="gpt-6.3-astra"
QUESTION="Good morning! Are you available?"
INVESTIGATE="Please compare Cassiopeia against the Saffron diagram. Explain what evidence would distinguish the results."


def content(payload):
    rows=payload["input"]
    return json.loads(rows if isinstance(rows,str) else next(m["content"] for m in rows if m.get("role")=="user"))


class Packet(TestCase):
    def setUp(self):
        f=self.f=runtime.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.swarm.org_api_model=MODEL
        f.swarm.org_cloud_engineering=True
        f.swarm.org_api_request=cloud_provider.Provider(lambda:"fixture")
        f.update("UPDATE org_api_start SET model=?",MODEL)
        self.packets=[]
        self.sizes=[]
        self.notes=[]
        self.memory=""
        self.lookup=""
        self.during=lambda: None
        http=self.enterContext(patch.object(cloud_provider,"HTTPSConnection")).return_value
        http.request.side_effect=self.send
        self.http=http

    def send(self, method,path,*,body,headers):
        data=json.loads(body)
        self.sizes.append(len(body))
        self.packets.append(data)
        self.during()
        if self.lookup and data.get("tools") and data.get("tool_choice")!="none":
            self.http.getresponse.return_value=wire.reply(wire.response(output=[
                dict(type="reasoning",id="rs_2",summary=[],encrypted_content="synthetic"),
                dict(type="function_call",id="fc_1",call_id="call_1",status="completed",
                     arguments=json.dumps(dict(query=self.lookup)),name="search_studio")]))
            return
        fields=data["text"]["format"]["schema"]["properties"]
        result=dict(title="Question received",report="Checking the example.",signal="progress",
                    focus="Inspect the example.",outlook="",memory=self.memory,revisit_minutes=60,
                    messages=[],read="",reference="",
                    project=dict(action="",id=0,title="",body="",status="",lead_id=""),
                    deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0))
        if "management" in fields:
            result.update(team_lesson="",management=dict(action="",member_id="",rank="",role="",region="",reason=""))
        if "group_reply" in fields:
            result.update(group_reply="Reviewing the evidence.")
        self.http.getresponse.return_value=wire.reply(wire.response(result))

    def seed(self,actor):
        with store.database(self.f.path,write=True) as db:
            target=store.member(db,actor)
            for i in range(3):
                for scope,kind in (("personal","note"),("shared","core"),("team","lesson")):
                    title=f"{scope} example {i}"
                    text=(("Cassiopeia descriptor. " if i==0 else "Lavender register. ")+
                          ("Woodcut annotations remain provisional. "*21)+f"End {scope} {i}.")
                    who=store.member(db,target["parent_id"] or actor) if scope=="team" else target
                    self.notes.append(store.remember(db,self.f.now-90+i,"owner",scope,who,kind,title,text,"Fixture"))

    def turn(self,actor="coordinator",question=QUESTION,*,group=False):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+85000)
        f.update("UPDATE org_minds SET next_at=0 WHERE id=?",actor)
        if group:
            with store.database(f.path,write=True) as db:
                g=org_chat.change(db,f.now,dict(action="create_group",title="Examples",
                   members=[actor,"marketing"]),actor="owner")["group_id"]
                org_chat.post(db,f.now,dict(group_id=g,revision=1,body=question),actor="owner",opening=True)
        elif question:
            f.ask(actor,question)
        self.assertTrue(f.tick())
        self.assertTrue(self.packets)
        self.assertEqual(content(self.packets[-1])["you"]["id"],actor)
        self.assertEqual(f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"completed")
        return self.packets[0]

    def managed(self,*,preferences=True):
        from studio import cloud_memory, cloud_sessions, org_sessions
        from threading import Event
        from types import SimpleNamespace
        self.turn()
        f=self.f
        swarm=f.swarm
        swarm.org_parallelism=1
        swarm.org_shutdown=Event()
        now=f.now+1
        with store.database(f.path,write=True) as db:
            actor=store.member(db,"coordinator")
            org_sessions.configure(db,now,dict(revision=0,daily=100,model=MODEL,key_revision=1,confirm_spend=True),
                                   model=MODEL,key_revision=1)
            if preferences:
                items={f"preferences/ref{i}.md":("n_"+str(i),1,("Independent red thread. "*24)+str(i)) for i in range(4)}
                cloud_memory.reconcile(db,actor,now,(items,None),[])
            context={}
            org_sessions.attach(db,actor,now,context,dict(properties={},required=[]))
            org_sessions.stage(db,actor,1,now,context,
                dict(kind="review",title="Synthetic test",brief="Review the example.",helpers=0,cents=20))
        job=cloud_sessions._claim(swarm,lambda:now)
        self.assertTrue(cloud_sessions._begin(SimpleNamespace(swarm=swarm),job,lambda:now))
        return job

    def managed_packet(self,job):
        from studio import cloud_agents
        try:
            import openai, httpx2
        except ImportError:
            self.skipTest("Requires the worker SDK")
        sent=[]
        def receive(request):
            self.assertEqual(request.url.path,"/v1/agents/sessions")
            self.assertEqual(request.method,"POST")
            sent.append(bytes(request.content))
            body=json.loads(request.content)
            row=dict(body,id="sess_fixture",object="agent.session",status="in_progress",
                     required_actions=[],vault_ids=[],created_at=self.f.now,last_active_at=self.f.now)
            return httpx2.Response(201,json=row)
        def fake(**opts):
            return httpx2.Client(transport=httpx2.MockTransport(receive),**opts)
        with patch.object(openai,"DefaultHttpxClient",side_effect=fake), cloud_agents.connection("fixture") as api:
            observed=cloud_agents.create(api.sessions,job)
            self.assertEqual(observed.session,"sess_fixture")
            self.assertEqual(observed.state,"running")
        self.assertEqual(len(sent),1)
        return sent[0]

    def test_light_dm_skips_ambient_and_tracks_no_unseen_evidence(self):
        self.seed("coordinator")
        packet=self.turn()
        context=content(packet)
        self.assertEqual(context["messages"][0]["body"],QUESTION)
        self.assertEqual(context["memory"],[])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_recalled")[0],0)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_notes")[0],9)
        self.assertTrue(context["work_scope"] and context["funding"]["review"])
        self.assertTrue(context["contacts"] and context["you"]["direct_reports"])
        self.assertEqual(self.f.one("SELECT sum(charged) FROM org_turns")[0],1)
        self.assertEqual(packet["prompt_cache_options"],{"mode":"explicit"})
        self.assertIn("@core",str(packet))
        self.assertIn('Use "" to skip',str(packet))
        self.assertEqual([v["type"] for v in packet["text"]["format"]["schema"]["properties"]["memory"]["anyOf"]],
                         ["string","object"])

    def test_complex_group_keeps_direct_matches_and_current_recipients(self):
        self.seed("coordinator")
        context=content(self.turn(question=INVESTIGATE,group=True))
        self.assertEqual(context["group_request"]["posts"],[context["group_chats"][0]["posts"][0]["id"]])
        self.assertIn(INVESTIGATE,str(context["group_chats"]))
        self.assertIn("marketing",str(context["group_chats"]))
        self.assertEqual({r["scope"] for r in context["memory"]},{"personal","shared","group"})
        self.assertTrue(all(r["body"].startswith("Cassiopeia") for r in context["memory"]))
        self.assertNotIn("Lavender",str(context))
        self.assertEqual(self.f.one("SELECT count(*) FROM org_recalled")[0],3)

    def test_exact_requested_notes_include_last_bytes_and_never_a_neighbors_notes(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            def note(actor,body):
                return store.remember(db,f.now-60,"owner","personal",store.member(db,actor),"note","Label",body,"Guide")
            mine=note("coordinator","A"*2440+" last byte.")
            other=note("marketing","colleague-only")
        self.lookup=f"@notes:{other},{mine}"
        self.turn()
        first,second=self.packets
        self.assertEqual(first["input"],second["input"][:2])
        self.assertEqual([t["name"] for t in first["tools"]], ["search_studio","infer"])
        self.assertEqual(second["tools"],first["tools"][:1])
        self.assertEqual(second["tool_choice"],"none")
        self.assertEqual(second["input"][2]["encrypted_content"],"synthetic")
        self.assertNotIn("last byte.",str(first))
        self.assertNotIn("colleague-only",str(second))
        items=json.loads(second["input"][-1]["output"])["matches"]
        self.assertEqual([n["id"] for n in items],[mine])
        self.assertTrue(items[0]["body"].endswith("last byte."))
        self.assertEqual(self.f.one("SELECT count(*) FROM org_recalled")[0],1)
        self.assertEqual(tuple(f.one("SELECT sum(charged),sum(input_tokens),sum(output_tokens) FROM org_turns")),(2,250,68))

    def test_no_lookup_keeps_ordinary_fallback(self):
        self.seed("coordinator")
        self.f.update("UPDATE org_control SET budget=1")
        self.f.update("UPDATE org_api_start SET budget=1")
        packet=self.turn()
        self.assertNotIn("tools",packet)
        self.assertNotIn("@notes:",str(packet))
        self.assertIn("Lavender",str(content(packet)["memory"]))
        self.assertIn("Dario Moss",str(content(packet)["org_chart"]))

    def test_group_or_dm_specific_person_preserves_the_reporting_path(self):
        c=content(self.turn(question="Does Dario report to you?",group=True))
        self.assertIn("Dario Moss",str(c["org_chart"]["direct_reports_by_manager"]["Mika Soren"]))
        self.assertTrue(c["org_chart"]["partial"])
        self.assertNotIn("Romi Tejada",str(c["org_chart"]))

    def test_telephone_continuity_and_explicit_structured_perspective(self):
        from studio import org_spoken
        f=self.f
        with store.database(f.path,write=True) as db:
            org_spoken.install(db)
            db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,deployment)
                       VALUES('fixture','coordinator','Studio call','studio',?,?,'ended',1,'')""",(f.now-5,f.now+10))
            call=db.execute("SELECT * FROM org_calls").fetchone()
            org_spoken.write(db,call,store.member(db,"coordinator"),
                 [dict(id="part_01",role="user",text="Give me the lavender panel.",to=900,**{"from":0})],f.now)
            key=db.execute("SELECT note FROM org_spoken").fetchone()[0]
        self.memory=dict(kind="insight",subject="Panel choice",thought="Wait for a sample before revising.",
                         why="Verify the request.",attention="active",confidence="tentative",
                         evidence="voice:"+str(key),replaces=0)
        c=content(self.turn(question="What did we discuss?"))
        self.assertIn("lavender panel",str(c["recent_dialogue"]))
        self.assertEqual(f.one("SELECT evidence FROM org_perspectives")[0],"voice:"+str(key))

    def test_short_note_can_be_recalled_on_demand(self):
        self.memory="Keep demonstrations brief."
        self.turn()
        self.assertEqual(self.f.one("SELECT body FROM org_notes WHERE source='Personal reflection'")[0],self.memory)
        self.memory=""
        self.lookup="@reflections"
        self.packets.clear()
        self.f.now+=600
        self.turn()
        self.assertNotIn("Keep demonstrations brief.",str(self.packets[0]))
        self.assertIn("Keep demonstrations brief.",str(self.packets[1]["input"][-1]))

    def test_withdrawal_mid_lookup_interrupts_after_accounting(self):
        from studio import org_knowledge
        self.seed("coordinator")
        self.lookup="@shared"
        def revoke():
            if len(self.packets)==2:
                with store.database(self.f.path,write=True) as db:
                    org_knowledge.withdraw(db,self.notes[1],now=self.f.now)
        self.during=revoke
        self.f.ask("coordinator",QUESTION)
        self.assertTrue(self.f.tick())
        self.assertEqual(list(map(tuple,self.f.rows("SELECT status,charged FROM org_turns ORDER BY id"))),
                         [("completed",1),("interrupted",1)])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_chat_answers")[0],0)

    def test_managed_identity_keeps_current_priorities_and_fetches_preferences_only_on_request(self):
        from studio import cloud_sessions,org_knowledge,org_sessions
        self.memory=dict(kind="goal",subject="Continuity",thought="Keep examples accurate.",why="Clear requests.",
                         attention="active",confidence="likely",evidence="",replaces=0)
        job=self.managed()
        data=json.loads(self.managed_packet(job))
        self.assertNotIn("Independent red thread",str(data))
        self.assertIn("Keep examples accurate.",str(data))
        self.assertIn("@preferences",str(data))
        self.assertEqual(data["spend_control"]["limit"],20)
        self.assertEqual(data["input"],job["brief"])
        calls=[("turn","call","@preferences")]
        output=cloud_sessions._lookup(self.f.swarm,job,lambda:self.f.now+2,calls)
        self.assertEqual(len(json.loads(output[0])["matches"]),4)
        self.assertEqual(cloud_sessions._lookup(self.f.swarm,job,lambda:self.f.now+3,calls),output)
        with store.database(self.f.path,write=True) as db:
            refs=org_sessions.references(db,job)
            self.assertEqual(len(refs),5)
            org_knowledge.withdraw(db,json.loads(output[0])["matches"][0]["id"],now=self.f.now+4)
            self.assertFalse(org_sessions.valid(db,job,self.f.now+4,self.f.swarm))

    def test_current_roster_rechecked_after_explicit_lookup(self):
        from studio import cloud_tools, org_lineage
        with store.database(self.f.path,write=True) as db:
            inputs=org_lineage.Inputs()
            actor=store.member(db,"coordinator")
            rows=cloud_tools.search(db,actor,"@roster",None,inputs,[],self.f.now)
            self.assertIn("Dario Moss",str(rows["people"]))
            self.assertTrue(inputs.current(db,self.f.now))
            db.execute("UPDATE org_members SET name='Updated manager' WHERE id='engineering-team'")
            self.assertFalse(inputs.current(db,self.f.now))

    def test_discovery_bounds_scopes_and_ordinary_search(self):
        from studio import cloud_tools,org_lineage
        self.seed("auxpow")
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,"auxpow")
            def lookup(q,actor=who):
                return cloud_tools.search(db,actor,q,None,org_lineage.Inputs(),[],self.f.now)
            sector=store.remember(db,self.f.now-1,"owner","sector",who,"note","Guide","One fact.","Example")
            for query,ids in (("@team",self.notes[2::3]),("@personal",self.notes[::3]),
                              ("@core",self.notes[1::3]),("@shared",self.notes[1::3]),("@sector",[sector]),
                              ("Cassiopeia",self.notes[:3])):
                with self.subTest(query=query):
                    self.assertEqual({m["id"] for m in lookup(query)["matches"]},set(ids))
                    self.assertEqual(lookup(query,dict(who,reading_project=2)),{"matches":[]})
            self.assertIn("earning",lookup("@examples")["funding"])
            self.assertNotIn("markets",lookup("@examples"))
            self.assertIn("platforms",lookup("@examples",store.member(db,"coordinator"))["markets"])
            self.assertEqual(lookup("@team",store.member(db,"marketing"))["matches"],[])
            for q in ("@notes:","@notes:Cassiopeia","@notes:0","@notes:1,2,3,4,5,6,7"):
                self.assertEqual(lookup(q)["matches"],[])
            trace=[("note",sector,"gist","One","First seen.")]
            cloud_tools.search(db,who,"@notes:"+str(sector),None,org_lineage.Inputs(),trace,self.f.now)
            self.assertEqual([t[:4] for t in trace],[("note",sector,"full","One fact.")])

    def test_prefix_stable_as_topics_change(self):
        self.seed("coordinator")
        first=self.turn()
        self.packets.clear()
        self.f.now+=600
        second=self.turn(question=INVESTIGATE)
        self.assertEqual(first["input"][0],second["input"][0])
        self.assertEqual(first["text"],second["text"])
        self.assertNotEqual(content(first)["memory"],content(second)["memory"])
        self.assertIn(QUESTION,str(content(second)))


def measure():
    for name,actor,question,group,seed in (("cold","coordinator",QUESTION,False,False),
            ("DM","coordinator",QUESTION,False,True),("complex","coordinator",INVESTIGATE,False,True),
            ("group","coordinator",QUESTION,True,True),("group-long","coordinator",INVESTIGATE,True,True),
            ("staff","auxpow",QUESTION,False,True),("staff-focus","auxpow",INVESTIGATE,False,True),
            ("routine","coordinator","",False,True)):
        f=Packet()
        f.setUp()
        try:
            if seed:
                f.seed(actor)
            doc=f.turn(actor,question,group=group)
            inp=content(doc)
            marker=doc["input"][0]["content"][0]["text"] if isinstance(doc["input"],list) else ""
            size=lambda v:len(cloud_provider._json(v).encode())
            print(name,"packet",f.sizes[0],"prefix",len(marker.encode()),sha256(marker.encode()).hexdigest()[:12],
                  "context",size(inp),"schema",size(doc["text"]))
        finally:
            f.doCleanups()
    for preferences in (False,True):
        f=Packet()
        f.setUp()
        try:
            job=f.managed(preferences=preferences)
            body=f.managed_packet(job)
            print("managed",preferences,"packet",len(body),"identity",size(job["identity"]))
        finally:
            f.doCleanups()


if __name__=="__main__":
    measure()
