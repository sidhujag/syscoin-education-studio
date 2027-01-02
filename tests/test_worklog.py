"""Ordinary signed clients and the owner share assignment references, never audiences."""
import json
import os
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests import historical_work_receipts
from studio import agent_arrival, cloud, cloud_briefing, cloud_view, org_chat
from studio import org_store as store, org_worklog as log
from studio.agent_resources import Client
from tests.borrowed_fixture import setup_fixture
from tests import test_peer_tasks as tasks
from tests.native_pg_metrics import measure_reads, index_exists, advance_fixture_identity
from tests.test_peer_records import need, recipe


class Worklog(TestCase):
    def setUp(self):
        t = self.t = setup_fixture(self,tasks.Tasks())
        self.p = t.p
        self.p.service.pool = self.p.path.pool
        self.enterContext(patch.object(cloud,"time",SimpleNamespace(time=lambda:self.p.now)))
        self.enterContext(patch.object(cloud_briefing,"time",SimpleNamespace(time=lambda:self.p.now)))
        self.aster,self.ada,self.bob,self.cam,self.dan = [
            Client(c.agent,self.p.exchange) for c in (t.aster,t.ada,t.bob,t.cam,t.dan)]
        self.person = self.bob.sync()["actor"]
        self.other = self.dan.sync()["actor"]
        self.thread = f"dm:{self.person}"
        self.key = f"peer:{t.key}"

    def owner(self, member="", op="worklog", **data):
        result = cloud.Service.owner_action(self.p.service,op,data,member)
        return json.loads(result.body)

    def send(self, text="Check the second target."):
        with self.p.db() as db:
            return store.event(db,self.p.now,"owner","message","Question",text,peer=self.person)

    def test_signed_member_page_does_not_project_unrelated_retained_tasks(self):
        from studio import org_peer_tasks

        def sample():
            with measure_reads() as reads, patch.object(
                    org_peer_tasks,"_project",wraps=org_peer_tasks._project) as project:
                page=self.bob.worklog(member=self.person)
            return page,project.call_count,reads.blocks

        before,small,initial_blocks=sample()
        self.assertEqual([c["key"] for c in before["items"]],[self.key])
        self.assertFalse(before["before"])
        self.t.archive_tasks()  # 12,000 unrelated same-goal roots and task receipts
        after,large,blocks=sample()
        self.assertEqual(after,before)
        self.assertEqual((small,large),(1,1))
        print(f"Signed member work page: {small} -> {large} projections, {initial_blocks} -> {blocks} shared blocks")

    def test_signed_candidate_pages_match_full_board_across_audiences_and_ties(self):
        from studio import agent_arrival
        t=self.t
        # The genuine output, accepted work, current project and public tasks
        # share one visible ordering, including string-key ties across 9/10.
        t.act(t.dan,"volunteer")
        t.post(t.dan,recipe(t.key))
        retired=t.post(t.dan,dict(need(),title="Later retired author"))
        t.dan.close(retired,grant=t.dan.sync()["grant"],operation="close-retired")
        for i in range(20):
            t.post(t.bob,dict(need(),title=f"Public {i:02d}"))
        with self.p.db() as db:
            from studio import org_projects
            manager=store.member(db,store.member(db,self.person)["parent_id"])
            project=historical_work_receipts.seed_project_update(db,manager,self.p.now,dict(action="create",id=0,title="Current project",
                body="Maintain the exact visibility.",status="active",lead_id=self.person))
        self.p.now+=1
        private=[]
        for i in range(38):
            private.append(t.post(t.cam,dict(need(audience="team"),title=f"Private {i:02d}")))
        t.cam.close(private[0],grant=t.cam.sync()["grant"],operation="close-private")
        # A hidden candidate prefix is larger than one whole hydration batch.
        # Its current manager/participant and coordinator must still see the
        # same permitted branches, not only the public results.
        page=log.View.page
        def full(view,*args,**kwargs):
            view.board
            return page(view,*args,**kwargs)
        def collect(client,member=""):
            pages=[]
            cursor=""
            while True:
                current=client.worklog(member=member,before=cursor)
                pages.append(current)
                cursor=current["before"]
                if not cursor:
                    return pages
                self.assertLess(len(pages),10)
        routes=[(self.bob,""),(self.bob,self.person),(self.bob,self.other),
                (self.ada,""),(self.cam,""),(self.aster,""),(self.aster,self.other)]
        for client,member in routes:
            with self.subTest(member=member,agent=client.agent.actor):
                actual=collect(client,member)
                with patch.object(log.View,"page",full):
                    self.assertEqual(actual,collect(client,member))
                keys=[c["key"] for p in actual for c in p["items"]]
                self.assertEqual(len(keys),len(set(keys)))
        bob=collect(self.bob)
        self.assertGreater(len(bob),1)
        keys={c["key"] for p in bob for c in p["items"]}
        self.assertIn(f"project:{project}",keys)
        self.assertFalse(keys & {f"peer:{key}" for key in private})
        self.assertIn(f"peer:{private[0]}",{c["key"] for p in collect(self.cam) for c in p["items"]})
        # Departure changes current claims/output states, not signed history.
        agent_arrival.call(self.dan.agent,"leave",{},self.p.exchange)
        self.assertEqual(next(c["state"] for p in collect(self.bob) for c in p["items"]
                              if c["key"]==f"peer:{retired}"),"held")
        for client,member in ((self.bob,""),(self.bob,self.other),(self.aster,"")):
            actual=collect(client,member)
            with patch.object(log.View,"page",full):
                self.assertEqual(actual,collect(client,member))

    def _title_search(self):
        from studio import org_peer_tasks, org_projects
        query="CAFE\u0301"
        keys=[]
        for i in range(21):
            keys.append(self.t.post(self.t.bob,dict(need(),title=f"Café check {i:02d}")))
        for i in range(40):
            self.t.post(self.t.ada,dict(need(),title=f"Café other team {i:02d}"))
        with self.p.db() as db:
            # Retained actual project source is in the same owner list.
            manager=store.member(db,store.member(db,self.person)["parent_id"])
            project=historical_work_receipts.seed_project_update(db,manager,self.p.now,dict(action="create",id=0,title="Café project review",
                body="Keep synthetic results together.",status="active",lead_id=self.person))
        self.t.post(self.t.bob,dict(need(),title=f"Reference peer:{keys[0]}"))
        expected={f"peer:{k}" for k in keys}|{f"project:{project}"}
        def read(before="",member=self.person,search=query):
            return self.owner(member,search=search,**({"before":before} if before else {}))
        baseline=read()
        self.assertEqual(len(baseline["items"]),16)
        self.assertTrue(baseline["before"])
        self.t.archive_tasks()  # 12,000 unrelated retained roots and task events
        with patch.object(org_peer_tasks,"_project",wraps=org_peer_tasks._project) as projected:
            first=read();second=read(first["before"])
        self.assertEqual(first,baseline)
        self.assertEqual(first["search"],query)
        self.assertEqual({r["key"] for r in first["items"]+second["items"]},expected)
        self.assertEqual(len(first["items"]+second["items"]),len(expected))
        self.assertFalse(second["before"])
        self.assertLess(projected.call_count,130)  # only matching branches; no archive projection
        self.assertEqual(read(search=f"peer:{keys[0]}")["items"],[self.owner(item=f"peer:{keys[0]}")["card"]])
        self.assertEqual(read(search="Café check 00")["items"],[self.owner(item=f"peer:{keys[0]}")["card"]])
        self.assertFalse(read(search="Keep synthetic results together")["items"])  # titles only
        self.assertEqual(read(search=f"project:{project}")["items"],[self.owner(item=f"project:{project}")["card"]])
        # Query, goal and member changes cannot reuse a search position.
        for change in (dict(search="other"),dict(member=self.other)):
            with self.assertRaises(ValueError):read(first["before"],**change)
        with self.assertRaises(ValueError):self.owner(member=self.person,before=first["before"])
        with self.assertRaises(ValueError):self.bob.worklog(search=query)
        event=self.send("Known current question")
        card=first["items"][0]
        linked=dict(op="task-link",key=card["key"],event=event,thread=self.thread,
                    stamp=card["stamp"],operation="search-link",link=True)
        self.assertTrue(self.owner(**linked)["linked"])
        self.assertTrue(self.owner(**linked)["replay"])
        self.p.share(False)
        self.p.share(True)
        with self.assertRaises(ValueError):read(first["before"])
        new=read()
        self.assertTrue(new["before"])
        with self.p.db() as db:
            db.execute("UPDATE org_control SET goal='Current new goal'")
        with self.assertRaises(ValueError):read(new["before"])

    def test_signed_project_pages_bound_current_branch_card_reads(self):
        from studio import org_activity, org_projects, org_work
        from studio.pg_org import Database
        for index in range(8):
            self.t.post(self.t.bob,dict(need(),title=f"Shared peer {index}"))
        now = self.p.now
        with self.p.db() as db:
            person = store.member(db,self.person)
            manager = store.member(db,person["parent_id"])
            db.executemany("""INSERT INTO org_projects(proposer_id,manager_id,lead_id,title,body,status,created_at,updated_at)
                VALUES(%s,%s,%s,%s,'Synthetic project','active',%s,%s)""",
                ((manager["id"],manager["id"],self.person,f"Participant {i}",now,now) for i in range(64)))
            rows = db.execute("SELECT * FROM org_projects WHERE title LIKE 'Participant %%'").fetchall()
            ordered = sorted(rows,key=lambda r:f"project:{r['id']}",reverse=True)
            hidden = ordered[:4]
            for row in hidden:
                db.execute("""INSERT INTO org_project_updates(project_id,member_id,kind,title,body,status,manager_id,lead_id,created_at)
                    VALUES(%s,NULL,'reassign',%s,'Simulated reading · private','active',%s,%s,%s)""",
                    (row["id"],row["title"],row["manager_id"],row["lead_id"],now))
            other = store.member(db,self.other)["parent_id"]
            outsider = db.execute("""INSERT INTO org_projects(proposer_id,manager_id,lead_id,title,body,status,created_at,updated_at)
                VALUES(%s,%s,%s,'Outside branch','Synthetic','active',%s,%s) RETURNING id""",
                (other,other,self.other,now,now)).fetchone()[0]
            project = historical_work_receipts.seed_project_update(db,manager,now+1,dict(action="create",id=0,title="Attached current",
                body="Exact current attachment.",status="active",lead_id=self.person))
            spec = org_work.prepare(dict(kind="brief",title="Current evidence",body="Synthetic evidence.",revision_of=0,code="",fixture=""),None)
            work = org_work.save(db,now+1,person,spec,[])
            historical_work_receipts.seed_project_update(db,person,now+1,dict(action="update",id=project,title="",body="Submitted evidence.",status="active",lead_id=""),work)
            org_work.save(db,now+2,person,dict(spec,revision_of=work,title="Private later revision"),[])
        self.p.now += 2
        expected = [f"project:{project}"]+[f"project:{row['id']}" for row in ordered[len(hidden):]]
        hydrations, scopes = [], []
        original_stream = Database.stream
        def stream(db,query,params=None):
            if "FROM org_projects p" in query and "ORDER BY p.updated_at DESC,key DESC" in query:
                scopes.append((db.write,db.scoped,db.repeatable_snapshot))
            return original_stream(db,query,params)
        for member in ("",self.person,self.other):
            cursor, cards = "", []
            while True:
                with patch.object(org_activity,"card",wraps=org_activity.card) as opened, patch.object(Database,"stream",stream):
                    page = self.bob.worklog(member=member,before=cursor)
                hydrations.append(opened.call_count)
                cards.extend(page["items"])
                cursor = page["before"]
                if not cursor:
                    break
            keys = [card["key"] for card in cards]
            self.assertEqual(len(keys),len(set(keys)))
            self.assertEqual([key for key in keys if key.startswith("project:")],expected if member!=self.other else [])
            self.assertNotIn(f"project:{outsider}",keys)
            self.assertFalse(any(key.startswith("work:") for key in keys))
            if not member:
                self.assertGreater(sum(key.startswith("peer:") for key in keys),1)
                attached = next(card for card in cards if card["key"]==f"project:{project}")
                self.assertEqual(self.bob.worklog(item=f"project:{project}")["card"],attached)
        self.assertLessEqual(max(hydrations),log._PAGE+1+len(hidden))
        self.assertTrue(scopes)
        self.assertTrue(all(write and not scoped for write,scoped,_ in scopes))
        # A scoped writer lacks the exclusive project ordering guarantee.
        # Keep its original full point-card enumeration, without streaming.
        stream_count = len(scopes)
        with store.database(self.p.path,write=True,scoped=True) as db:
            self.assertTrue(db.scoped)
            self.assertFalse(db.repeatable_snapshot)
            with patch.object(Database,"stream",stream):
                original = list(log.View(db,self.p.now,self.person)._legacy("",None))
            self.assertEqual([c["key"] for c in sorted(original,key=log._order,reverse=True)],expected)
        self.assertEqual(len(scopes),stream_count)

    def test_title_search_pages_before_limit(self):
        self._title_search()





    def _historical_title_search(self):
        from studio import cloud_assembly, sdk
        from tests.peer_workspace import peer_workspace
        with peer_workspace() as team:
            author=Client(team.agents[1],team.transport)
            current=author.sync()
            member=current["actor"]
            root=author.publish(dict(need(),title="Archived Café decision"),
                                grant=current["grant"],operation="prior-root")["id"]
            author.withdraw(root,grant=current["grant"],operation="withdraw-root")
            team.now+=1
            status=cloud_assembly.status(team.service)
            token=cloud_assembly.change(team.service,dict(action="succession_invite",batch=status["batch"],
                founder_revision=status["founder_revision"]),authorize=lambda:True)["invitation"]
            successor=sdk.Client.create(team.root/"next-coordinator",team.transport)
            self.assertEqual(successor.join(token,dict(name="Successor",role="Coordinator",region="Global",
                qualifications="Synthetic checks",introduction="I coordinate checks."))["state"],"placed")
            team.share(True)
            key=f"peer:{root}"
            # Signed ordinary list retained this exact historical root before
            # candidate selection, including the original withdrawn state.
            signed=author.worklog(member=member)
            self.assertTrue(next(c for c in signed["items"] if c["key"]==key)["historical"])
            page=log.View.page
            def full(view,*args,**kwargs):
                view.board
                return page(view,*args,**kwargs)
            with patch.object(log.View,"page",full):
                self.assertEqual(author.worklog(member=member),signed)
            with team.db() as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                view=log.View(db,team.now,"owner")
                previous=next(c for c in view.page(member=member)["items"] if c["key"]==key)
                self.assertTrue(previous["historical"])
                self.assertEqual(view.page(member=member,search="Cafe\u0301")["items"],[previous])
                self.assertEqual(view.page(member=member,search=key)["items"],[previous])
                self.assertEqual(view.detail(key)["card"],previous)
                self.assertFalse(log.View(db,team.now,"owner").page(search="Cafe\u0301")["items"])
            with team.db(True) as db:
                event=store.event(db,team.now,"owner","message","Question","Current message",peer=member)
                with self.assertRaises(ValueError):
                    log.View(db,team.now,"owner").change(dict(key=key,thread=f"dm:{member}",event=event,
                        stamp=previous["stamp"],link=True,operation="historic-link"))

    def test_historical_member_title_search_matches_existing_list(self):
        self._historical_title_search()


    def _title_search_http(self):
        from types import MethodType
        from unittest.mock import Mock
        from studio import cloud_identity
        from tests.peer_workspace import peer_workspace
        with peer_workspace() as w:
            writer=Client(w.agents[0],w.transport)
            key=writer.publish(dict(need(audience="team"),title="Known Café task"),
                               grant=writer.sync()["grant"],operation="known-title")["id"]
            if not hasattr(w.service,"handle"):
                w.service.handle=MethodType(cloud.Service.handle,w.service)
                w.service.owner_action=MethodType(cloud.Service.owner_action,w.service)
            w.service.identity=Mock()
            w.service.identity.validate.return_value=cloud_identity.Principal(
                "owner@example.invalid","owner",w.now+900,w.now+300)
            headers={"X-Studio-Request":"1","Origin":w.service.config.origin}
            def get(**params):
                return w._http.get("/api/studio",params=dict(op="worklog",**params),headers=headers)
            reply=get(search="Cafe\u0301")
            self.assertEqual(reply.status_code,200,reply.text)
            item,=reply.json()["items"]
            self.assertEqual((item["key"],item["title"]),(f"peer:{key}","Known Café task"))
            self.assertEqual(get(search=f"peer:{key}").json()["items"],[item])
            self.assertEqual(get(search="x"*101).status_code,400)
            self.assertEqual(get(search="Café",item=f"peer:{key}").status_code,400)
            w.service.identity.validate.return_value=cloud_identity.Principal(
                "viewer@example.invalid","viewer",w.now+900,w.now+300)
            self.assertEqual(get(search="Café").status_code,403)
            # The signed Work list and participant audience are not extended.
            from tests.test_peer_records import HTTPStatusError
            with self.assertRaises(HTTPStatusError) as error:
                w.leads["marketing"].work.worklog(search="Café")
            self.assertIn(error.exception.response.status_code,(400,403,409))

    def test_title_search_owner_http(self):
        self._title_search_http()


    def test_cross_team_work_does_not_move_a_member_or_open_their_dms(self):
        before = self.dan.sync()["grant"]
        self.t.act(self.t.dan,"interest",body="I would like to learn more.")
        self.assertEqual(self.owner(self.other)["items"],[])
        self.t.act(self.t.ada,"offer",self.t.dan)
        self.assertEqual(self.owner(self.other)["items"],[])
        self.p.now += 12
        self.t.act(self.t.dan,"accept")
        self.p.now += 49
        self.t.act(self.t.dan,"update",body="Both runners now compile.")
        card = self.owner(self.other)["items"][0]
        self.assertEqual((card["assignees"],card["updated"]),([self.other],self.p.now))
        self.assertEqual(self.owner(item=self.key)["events"][0]["body"],"Both runners now compile.")
        self.assertEqual(self.cam.worklog(item=self.key)["card"]["assignees"],[self.other])
        self.assertEqual(self.dan.sync()["grant"],before)
        self.assertNotIn("cost",str(card))
        self.assertEqual(self.aster.worklog(item=self.key)["links"]["items"],[])

    def test_owner_link_lost_receipt_removal_and_signed_boundaries(self):
        event = self.send()
        card = self.owner()["items"][0]
        request = dict(op="task-link",key=self.key,event=event,thread=self.thread,
                       stamp=card["stamp"],operation="add-row",link=True)
        self.assertTrue(self.owner(**request)["linked"])
        self.assertTrue(self.owner(**request)["replay"])
        by_id = self.owner(thread=self.thread,events=str(event))["tasks"]
        self.assertEqual(by_id[str(event)],[dict(key=self.key,title=card["title"])])
        self.assertEqual(self.bob.worklog(item=self.key)["links"]["items"][0]["id"],event)
        self.assertEqual(self.bob.worklog(thread=self.thread,events=[event])["tasks"],by_id)
        for c in (self.ada,self.dan,self.cam,self.aster):
            self.assertEqual(c.worklog(item=self.key)["links"]["items"],[])
            self.assertEqual(c.worklog(thread=self.thread,events=[event])["tasks"],{})
        self.assertRaises(ValueError,self.owner,**dict(request,link=False))
        self.owner(**dict(request,link=False,operation="remove-row"))
        self.assertTrue(self.owner(**request)["replay"])
        self.assertEqual(self.owner(item=self.key)["links"]["items"],[])

    def test_chat_and_conversation_use_the_same_current_link_for_older_messages(self):
        msg = self.send("One specific question.")
        next_msg = self.send("Separate question.")
        card = self.owner(item=self.key)["card"]
        request = dict(op="task-link",key=self.key,event=msg,thread=self.thread,
                       stamp=card["stamp"],operation="first",link=True)
        self.owner(**request)
        for op,thread in (("messages",self.person),("conversation",self.thread)):
            page = self.owner(thread,op)["items"]
            self.assertEqual([m["id"] for m in page if m.get("tasks")],[msg])
            older = self.owner(thread,op,before=str(next_msg))["items"]
            self.assertEqual(older[-1]["tasks"],[dict(key=self.key,title=card["title"])])
        self.owner(**dict(request,operation="second",link=False))
        for op,thread in (("messages",self.person),("conversation",self.thread)):
            self.assertFalse(any(m.get("tasks") for m in self.owner(thread,op)["items"]))

    def test_snapshot_distinguishes_offer_acceptance_and_finished_work(self):
        def teammate(*, owner=True):
            roster = cloud_view.snapshot(self.p.service.swarm,self.p.now,owner=owner)["members"]
            return next(m for m in roster if m["id"]==self.other)
        self.t.act(self.t.ada,"offer",self.t.dan)
        self.assertNotIn("assignment",teammate())
        self.t.act(self.t.dan,"accept")
        self.assertTrue(teammate()["assignment"]["active"])
        self.p.now += 900
        self.t.act(self.t.dan,"update",body="A fresh checkout passed.")
        at = self.p.now
        self.p.now += 123
        self.send()
        self.assertEqual(teammate()["assignment"]["at"],at)
        self.assertNotIn("assignment",teammate(owner=False))
        self.t.post(self.t.dan,recipe(self.t.key))
        self.t.act(self.t.ada,"approve",self.t.dan)
        snapshot = teammate()
        self.assertTrue(snapshot["independent"])
        self.assertFalse(snapshot["assignment"]["active"])
        self.assertEqual(snapshot["assignment"]["key"],self.key)
        self.assertFalse(snapshot["working"])

    def test_headlines_select_only_possible_assignee_branches(self):
        from studio import org_peers
        t=self.t
        # Three independent evidence paths: an accepted commitment, an
        # output alone, and an exclusive reservation without a task log.
        t.act(t.dan,"volunteer")
        output_root=t.post(t.ada,need())
        t.post(t.bob,recipe(output_root))
        exclusive=t.post(t.cam,need(exclusive=True))
        t.ada.claim(exclusive,grant=t.ada.sync()["grant"],operation="headline-claim")
        empty=t.post(t.cam,need())
        original=org_peers.Board
        seen=[]
        def narrowed(*args,**kwargs):
            seen.extend(kwargs.get("opportunities",()))
            return original(*args,**kwargs)
        def broad(*args,**kwargs):
            kwargs.pop("opportunities",None)
            return original(*args,**kwargs)
        with self.p.db() as db:
            with patch.object(org_peers,"Board",narrowed):
                actual=log.headlines(db,self.p.now)
            with patch.object(org_peers,"Board",broad):
                self.assertEqual(log.headlines(db,self.p.now),actual)
        self.assertEqual(set(seen),{t.key,output_root,exclusive})
        self.assertNotIn(empty,seen)
        self.assertEqual(actual[self.other]["key"],self.key)
        self.assertEqual(actual[self.person]["key"],f"peer:{output_root}")
        self.assertEqual(actual[t.ada.sync()["actor"]]["key"],f"peer:{exclusive}")

    def _headline_indexless(self, *, large_archive=False):
        from studio import org_peers
        t=self.t
        t.act(t.dan,"volunteer")
        output=t.post(t.ada,need())
        contribution=t.post(t.bob,recipe(output))
        reservation=t.post(t.cam,need(exclusive=True))
        t.ada.claim(reservation,grant=t.ada.sync()["grant"],operation="headline-reservation")
        empty=t.post(t.cam,need())

        original=org_peers.Board
        def read():
            roots=[]
            def selected(*args,**kw):
                roots.extend(kw["opportunities"])
                return original(*args,**kw)
            with store.database(self.p.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                with measure_reads() as work, patch.object(org_peers,"Board",selected):
                    result=log.headlines(db,self.p.now)
                self.assertFalse(any(q.lstrip().upper().startswith(("CREATE ","ALTER ","DROP ","INSERT ","UPDATE ","DELETE "))
                                     for q in work.statements))
            self.assertCountEqual(roots,[t.key,output,reservation])
            return result,work.blocks

        small,_=read()
        self.assertEqual(small[self.other]["key"],self.key)
        self.assertEqual(small[self.person]["key"],f"peer:{output}")
        with self.p.db() as db:
            def clone(key,count,**changes):
                row=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=%s",(key,)).fetchone())
                columns=[k for k in row if k!="id"]
                db.executemany(f"INSERT INTO org_peer_entries({','.join(columns)}) VALUES({','.join('%s' for _ in columns)})",
                    [tuple(dict(row,**changes)[k] for k in columns)]*count)
            # Many empty roots, a dense relevant contribution branch and
            # old-goal roots are valid retained shapes, not new assignments.
            clone(empty,1000)
            clone(contribution,300)
            other_goal="a"*64
            clone(empty,1000,goal=other_goal)
            old_root=db.execute("SELECT id FROM org_peer_entries WHERE goal=%s LIMIT 1",(other_goal,)).fetchone()[0]
            clone(contribution,3000 if large_archive else 300,goal=other_goal,target=old_root)
            # A retained contribution from a different objective may have
            # the same numeric target as an empty current root. It cannot
            # supply that root's assignment signal.
            clone(contribution,1,goal=other_goal,target=empty)
            event=dict(db.execute("SELECT * FROM org_peer_task_events WHERE target=%s LIMIT 1",(t.key,)).fetchone())
            columns=[k for k in event if k!="id"]
            db.executemany(f"INSERT INTO org_peer_task_events({','.join(columns)}) VALUES({','.join('%s' for _ in columns)})",
                [tuple(dict(event,target=key)[k] for k in columns) for key in [t.key]*500+[old_root]*(12000 if large_archive else 1000)])
            db.execute("ANALYZE org_peer_entries,org_peer_task_events")

        expected,indexed=read()
        self.assertEqual(set(expected),set(small))
        if large_archive:
            # Three branches and 1k empty current roots must not read the
            # 12k receipts and 3k outputs belonging to another objective.
            self.assertLess(indexed,1200)
        owner=cloud_view.snapshot(self.p.service.swarm,self.p.now,owner=True)
        with self.p.db() as db:
            db.execute("DROP INDEX org_peer_references")
        partial,partial_work=read()
        self.assertEqual(partial,expected)
        self.assertLess(partial_work,8000 if large_archive else indexed*2)
        with self.p.db() as db:
            db.execute("DROP INDEX org_peer_task")
        legacy,work=read()
        self.assertEqual(legacy,expected)
        if large_archive:
            # The indexless image needs one pass over the retained events,
            # not another full pass per opportunity.
            self.assertLess(work,8000)
        else:
            self.assertLess(work,indexed*2)
        self.assertEqual(cloud_view.snapshot(self.p.service.swarm,self.p.now,owner=True),owner)
        with store.database(self.p.path) as db:
            self.assertFalse(any(index_exists(db,name) for name in ("org_peer_references","org_peer_task")))
        print(f"owner headline native shared blocks: indexed {indexed}, restored {work}")

    def test_headline_candidates_stay_bounded_without_optional_target_indexes(self):
        self._headline_indexless()


    def test_headline_indexed_bounds_unrelated_retained_history(self):
        self._headline_indexless(large_archive=True)

    def test_headline_branch_keeps_replaced_outputs_and_disputed_evidence(self):
        from studio import org_peers
        from tests.test_peer_records import evidence
        t=self.t
        t.act(t.dan,"volunteer")
        old=t.post(t.dan,recipe(t.key))
        current=t.post(t.dan,recipe(t.key,replaces=old))
        t.act(t.ada,"approve",t.dan)
        with store.database(self.p.path) as db:
            self.assertEqual(log.headlines(db,self.p.now)[self.other]["state"],"approved")
        check=t.post(t.bob,evidence(current,"fail","Another runner"))
        t.post(t.cam,need())
        original=org_peers.Board
        def compare(scope,**kw):
            board=original(scope,**kw)
            expected=original(scope,opportunities=[t.key],task_order=True)
            self.assertEqual(set(board.records),{t.key,old,current,check})
            self.assertEqual(board.records,expected.records)
            self.assertEqual(board.task_receipts,expected.task_receipts)
            return board
        with store.database(self.p.path) as db, patch.object(org_peers,"Board",compare):
            item=log.headlines(db,self.p.now)[self.other]
            self.assertEqual((item["key"],item["state"],item["active"]),(self.key,"submitted",True))

    def test_headlines_seek_both_sides_of_an_intervening_goal(self):
        t=self.t
        first=t.key
        t.act(t.dan,"volunteer")
        t.archive_tasks()
        with self.p.db() as db:
            db.execute("UPDATE org_peer_entries SET goal=%s WHERE id>%s",("a"*64,first))
        t.key=t.post(t.ada,dict(need(),title="Back to the first objective"))
        t.act(t.bob,"volunteer")
        with self.p.db() as db:
            # A thousand empty opportunities after the interruption also
            # rule out one index probe per possible assignment.
            db.execute("""INSERT INTO org_peer_entries
                (goal,actor,seat,name,created,kind,target,audience,circle,details,state,title_key)
                SELECT goal,actor,seat,name,created,kind,target,audience,circle,details,state,title_key
                FROM org_peer_entries CROSS JOIN generate_series(1,1000) WHERE id=%s""",(t.key,))
            db.execute("ANALYZE org_peer_entries,org_peer_task_events")
        with store.database(self.p.path) as db, measure_reads() as work:
            result=log.headlines(db,self.p.now)
        self.assertEqual({actor:r["key"] for actor,r in result.items()},
                         {self.other:f"peer:{first}", self.person:f"peer:{t.key}"})
        self.assertLess(work.blocks,1200)
        with self.p.db() as db:
            db.execute("DROP INDEX org_peer_task")
        with store.database(self.p.path) as db, measure_reads() as restored:
            self.assertEqual(log.headlines(db,self.p.now),result)
        self.assertLess(restored.blocks,8000)

    def test_exact_signed_worklog_projects_only_requested_branches(self):
        self._exact_branches()


    def _exact_branches(self):
        from studio import agent_arrival, org_peer_tasks, org_peers
        from tests.test_peer_records import evidence
        t=self.t
        t.act(t.dan,"volunteer")
        prior=t.post(t.dan,recipe(t.key))
        output=t.post(t.dan,recipe(t.key,replaces=prior))
        t.post(t.bob,evidence(output,"fail","Another runner"))
        hidden="peer:"+str(t.post(t.bob,dict(need(audience="team"),title="Private branch")))
        event=self.send()
        for i,key in enumerate((self.key,hidden)):
            card=self.owner(item=key)["card"]
            self.owner(op="task-link",key=key,event=event,thread=self.thread,stamp=card["stamp"],
                       operation=f"branch-link-{i}",link=True)
        self.assertRaises(ValueError,self.dan.worklog,item=hidden)
        # Exact visibility, full evidence/versions, and current supervisor
        # grants must agree with a complete board for each selected root.
        def sample():
            return (self.bob.worklog(item=self.key), self.bob.worklog(item=hidden),
                    self.aster.worklog(item=hidden), self.bob.worklog(thread=self.thread,events=[event]))
        expected=sample()
        with patch.object(log.View,"_selection",lambda view,keys:view.board):
            self.assertEqual(sample(),expected)
        self.assertTrue(expected[0]["outputs"][0]["contested"])
        self.assertEqual({r["key"] for r in expected[-1]["tasks"][str(event)]},{self.key,hidden})
        # Retired participant's history and current negative evidence still
        # resolve from the same selected branch, never an unrelated task.
        agent_arrival.call(self.dan.agent,"leave",{},self.p.exchange)
        expected=sample()
        with patch.object(log.View,"_selection",lambda view,keys:view.board):
            self.assertEqual(sample(),expected)
        def direct(db):
            return log.View(db,self.p.now,self.person).detail(self.key)
        with self.p.db() as db:
            with measure_reads() as work:
                ordinary=direct(db)
            ticks=work.blocks
            row=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=%s",(t.key,)).fetchone())
            cols=[k for k in row if k!="id"]
            db.executemany("INSERT INTO org_peer_entries("+",".join(cols)+") VALUES("+",".join("%s" for _ in cols)+")",
                           (tuple(row[k] for k in cols) for _ in range(12000)))
            db.execute("ANALYZE org_peer_entries")
            with measure_reads() as work:
                current=direct(db)
            large=work.blocks
            self.assertEqual(current,ordinary)
            self.assertLess(large,ticks+100)
        with patch.object(org_peer_tasks,"_project",wraps=org_peer_tasks._project) as project:
            self.assertEqual(sample(),expected)
            self.assertEqual(project.call_count,5)
        self.assertRaises(ValueError,self.cam.worklog,item=hidden)
        # A full list still enumerates all currently visible roots, and the
        # exact branch remains accessible when reached through its own link.
        with self.p.db() as db:
            view=log.View(db,self.p.now,self.person)
            self.assertGreater(len(view.board.records),12000)
            self.assertEqual(view.detail(self.key),ordinary)

    def test_explicit_task_links_seek_current_cursor(self):
        self._explicit_task_links()

    def test_explicit_task_links_continue_past_a_whole_hidden_candidate_page(self):
        key=self.key;card=self.owner(item=key)["card"]
        def link(event,thread):
            self.assertTrue(self.owner(op="task-link",key=key,event=event,thread=thread,
                stamp=card["stamp"],operation=f"batch-link-{event}",link=True)["linked"])
        original=[self.send(f"Retained direct observation {i}.") for i in range(3)]
        for event in original:
            link(event,self.thread)
        expected=self.bob.worklog(item=key)["links"]
        self.assertEqual([r["id"] for r in expected["items"]],original[::-1])
        self.assertFalse(expected["before"])
        ada=self.ada.sync()["actor"]
        with self.p.db() as db:
            room=org_chat.change(db,self.p.now,dict(action="create_group",members=[self.person,ada],
                title="Candidate page group"))["group_id"]
            events=[org_chat.post(db,self.p.now,dict(group_id=room,revision=1,body=f"Group observation {i}."))["event_id"]
                    for i in range(45)]
        for event in events:
            link(event,f"group:{room}")
        initial=self.bob.worklog(item=key)["links"]
        self.assertEqual([r["id"] for r in initial["items"]],events[-20:][::-1])
        self.assertTrue(initial["before"])
        with self.p.db() as db:
            org_chat.change(db,self.p.now,dict(action="remove_group",group_id=room,revision=1,members=[self.person]))
        # Two entirely hidden candidate batches do not terminate visible
        # paging, and a hidden old cursor still cannot reopen that room.
        actual=self.bob.worklog(item=key)["links"]
        self.assertEqual(actual,expected)
        self.assertEqual(self.bob.worklog(item=key,linked_before=initial["before"])["links"],expected)
        visible=self.owner(item=key)["links"]
        self.assertEqual([r["id"] for r in visible["items"]],events[-20:][::-1])


    def _explicit_task_links(self):
        from studio import org_task_threads as threads
        key=self.key;card=self.owner(item=key)['card']
        def link(event,thread=self.thread,link=True,operation=None):
            return self.owner(op='task-link',key=key,event=event,thread=thread,stamp=card['stamp'],
                operation=operation or 'link-'+str(event),link=link)
        old=[]
        for i in range(25):
            event=self.send(f'Original observation {i}.');old.append(event);self.assertTrue(link(event)['linked'])
        ada=self.ada.sync()['actor']
        with self.p.db() as db:
            private=store.event(db,self.p.now,'owner','message','Question','Dan separate observation.',peer=self.other)
            room=org_chat.change(db,self.p.now,dict(action='create_group',members=[self.person,ada],title='Task branch group'))['group_id']
            group=org_chat.post(db,self.p.now,dict(group_id=room,revision=1,body='Visible group fixture.'))['event_id']
        group_thread='group:'+str(room)
        self.assertTrue(link(private,'dm:'+self.other)['linked']);self.assertTrue(link(group,group_thread)['linked'])
        def measured(read):
            with measure_reads() as work:
                value=read()
            return value,work.blocks
        def bob(before=0):return self.bob.worklog(item=key,linked_before=before)
        def owner(before=0):return self.owner(item=key,linked_before=before)
        first,small_first=measured(bob);cursor=first['links']['before'];self.assertTrue(cursor)
        older,small_older=measured(lambda:bob(cursor))
        self.assertEqual([r['id'] for r in first['links']['items']+older['links']['items']],[group,*old[::-1]])
        owner_older=owner(cursor)
        dan_before,dan_small=measured(lambda:self.dan.worklog(item=key))
        coordinator_before,coordinator_small=measured(lambda:self.aster.worklog(item=key))
        with self.p.db() as db:
            sample=dict(db.execute('SELECT * FROM org_events WHERE id=%s',(old[-1],)).fetchone())
            row=dict(db.execute('SELECT * FROM org_task_threads WHERE task=%s AND event=%s',(key,old[-1])).fetchone())
            base=db.execute('SELECT max(id) FROM org_events').fetchone()[0]
            db.executemany('INSERT INTO org_events('+','.join(sample)+') VALUES('+','.join('%('+k+')s' for k in sample)+')',
                           (dict(sample,id=base+i+1) for i in range(12000)))
            db.executemany('INSERT INTO org_chat_log(event_id,thread,inferred) VALUES(%s,%s,0)',
                           ((base+i+1,self.thread) for i in range(12000)))
            db.executemany('INSERT INTO org_task_threads('+','.join(row)+') VALUES('+','.join('%('+k+')s' for k in row)+')',
                           (dict(row,event=base+i+1) for i in range(12000)))
            db.execute('UPDATE org_chat_log SET inferred=1 WHERE event_id=%s',(base+12000,))
            advance_fixture_identity(db,'org_events')
            db.execute('ANALYZE org_events,org_chat_log,org_task_threads')
        current,large_first=measured(bob);same,large_older=measured(lambda:bob(cursor))
        self.assertEqual(same,older);self.assertEqual(owner(cursor),owner_older)
        self.assertEqual([r['id'] for r in current['links']['items']],list(range(base+11999,base+11979,-1)))
        self.assertLessEqual(large_first,small_first+100)
        self.assertLessEqual(large_older,small_older+100)
        # These current participants can never see Bob's private DM,
        # even when the coordinator can inspect an unrelated pair or group.
        dan_after,dan_work=measured(lambda:self.dan.worklog(item=key))
        coordinator_after,coordinator_work=measured(lambda:self.aster.worklog(item=key))
        self.assertEqual(dan_after,dan_before)
        self.assertEqual(coordinator_after,coordinator_before)
        self.assertEqual([r['id'] for r in dan_after['links']['items']],[private])
        self.assertLessEqual(dan_work,dan_small+1600)
        self.assertLessEqual(coordinator_work,coordinator_small+1600)
        self.assertEqual(bob(base+1),first)
        with self.p.db() as db:
            org_chat.change(db,self.p.now,dict(action='remove_group',group_id=room,revision=1,members=[self.person]))
        self.assertNotIn(group,{r['id'] for r in bob(base+1)['links']['items']})
        self.assertIn(group,{r['id'] for r in owner(base+1)['links']['items']})
        self.assertFalse(link(old[0],link=False,operation='unlink-original')['linked'])
        current_older=bob(cursor)['links']
        self.assertNotIn(old[0],{r['id'] for r in current_older['items']})
        with self.p.db() as db:
            db.execute('DROP INDEX org_message_tasks')
            self.assertEqual(threads.linked(db,self.p.now,self.person,key,cursor),current_older)
            self.assertEqual(threads.linked(db,self.p.now,self.other,key),dan_after['links'])
            self.assertFalse(index_exists(db,'org_message_tasks'))
            case='case:123'
            threads.bind(db,self.p.now,'owner',case,self.thread,old[1])
            threads.bind(db,self.p.now,'owner',case,group_thread,group)
            self.assertEqual([r['id'] for r in threads.linked(db,self.p.now,self.person,case)['items']],[old[1]])
            self.assertEqual([r['id'] for r in threads.linked(db,self.p.now,'owner',case)['items']],[group,old[1]])

    def test_long_multilingual_discussions_remain_pageable_on_signed_channel(self):
        # Simulate a full page of long messages on the storage boundary.
        # Exercise both the actual signed exchange and the next cursor.
        body = "📬" * 3100
        ids = list(range(20,0,-1))
        def batch(db, now, actor, key, before):
            return dict(items=[dict(id=i,body=body,member_id=actor) for i in ids if not before or i<before],before=0)
        with patch.object(log.threads,"linked",batch):
            first = self.bob.worklog(item=self.key)["links"]
            self.assertTrue(first["before"])
            second = self.bob.worklog(item=self.key,linked_before=first["before"])["links"]
            self.assertFalse(second["before"])
            self.assertEqual([m["id"] for m in first["items"]+second["items"]],ids)
            self.assertEqual(len(self.owner(item=self.key)["links"]["items"]),len(ids))

    def test_bound_card_does_not_touch_unrelated_task_or_reused_id(self):
        card = self.owner()["items"][0]
        event = self.send()
        second = self.t.post(self.t.bob,need())
        request = dict(op="task-link",key=self.key,event=event,thread=self.thread,
                       stamp=card["stamp"],operation="picked",link=True)
        self.assertRaises(ValueError,self.owner,**dict(request,key=f"peer:{second}"))
        self.t.act(self.t.bob,"volunteer")
        self.assertRaises(ValueError,self.owner,**request)
        self.assertEqual(self.owner(thread=self.thread,events=str(event))["tasks"],{})

    def test_new_progress_in_the_same_second_requires_a_fresh_link(self):
        self.t.act(self.t.dan,"volunteer")
        event = self.send("This note is about the first check.")
        before = self.owner(item=self.key)["card"]
        self.t.act(self.t.dan,"update",body="The previous attempt used the wrong build.")
        after = self.owner(item=self.key)["card"]
        self.assertEqual(before["updated"],after["updated"])
        request = dict(op="task-link",key=self.key,event=event,thread=self.thread,
                       operation="first-progress",link=True)
        self.assertRaises(store.Conflict,self.owner,**request,stamp=before["stamp"])
        self.assertTrue(self.owner(**request,stamp=after["stamp"])["linked"])

    def test_former_assignee_can_remove_their_link_without_claiming_the_task_again(self):
        t = self.t
        t.act(t.ada,"offer",t.dan)
        t.act(t.dan,"accept")
        with self.p.db() as db:
            event = store.event(db,self.p.now,self.other,"handoff","Build","Test the new target.",peer=self.person)
        link = dict(thread=org_chat.pair(self.person,self.other),event=event)
        def card(client):
            return client.worklog(item=self.key)["card"]
        self.dan.link_message(card(self.dan),operation="add",**link)
        t.act(t.dan,"transfer",t.bob)
        t.act(t.bob,"accept")
        self.assertRaises(store.Conflict,self.bob.link_message,card(self.bob),operation="erase",link=False,**link)
        self.assertFalse(self.dan.link_message(card(self.dan),operation="my-link",link=False,**link)["linked"])
        self.assertRaises(store.Conflict,self.dan.link_message,card(self.dan),operation="again",**link)
        self.assertEqual(card(self.dan)["assignees"],[self.person])
        self.assertFalse(self.bob.worklog(item=self.key)["links"]["items"])

    def test_only_participants_link_and_only_aster_can_inspect_an_unrelated_pair(self):
        with self.p.db() as db:
            event=store.event(db,self.p.now,self.person,"handoff","Build","Try a fresh checkout.",peer=self.other)
        thread=org_chat.pair(self.person,self.other)
        card = self.dan.worklog(item=self.key)["card"]
        self.assertRaises(ValueError,self.dan.link_message,card,thread=thread,event=event,operation="not-mine")
        card = self.bob.worklog(item=self.key)["card"]
        self.bob.link_message(card,thread=thread,event=event,operation="mine")
        self.assertEqual(self.dan.worklog(item=self.key)["links"]["items"][0]["thread"],thread)
        self.assertEqual(self.aster.worklog(item=self.key)["links"]["items"][0]["id"],event)
        self.assertEqual(self.ada.worklog(item=self.key)["links"]["items"],[])
        self.assertEqual(self.cam.worklog(item=self.key)["links"]["items"],[])
        self.assertRaises(ValueError,self.aster.link_message,card,thread=thread,event=event,operation="wrong")

    def test_scoped_team_opportunity_discussion_lookup_rechecks_link_at_commit(self):
        key = "peer:"+str(self.t.post(self.t.bob,need(audience="team")))
        with self.p.db() as db:
            event=store.event(db,self.p.now,self.person,"handoff","Build","The compact target passes.",peer=self.other)
        thread=org_chat.pair(self.person,self.other)
        op = dict(op="task-link",key=key,thread=thread,event=event,
                  stamp=self.owner(item=key)["card"]["stamp"],link=True,operation="link")
        self.owner(**op)
        self.assertRaises(ValueError,self.dan.worklog,item=key)
        self.assertEqual(self.dan.worklog(thread=thread,events=[event])["tasks"],{})
        # The signed worker can read the linked page, but an owner answer
        # must still use a current page when the worker returns.
        with self.p.db() as db:
            question=store.event(db,self.p.now,"owner","message","Question",
                                 "How did the build go?",peer="coordinator",notify=True)

        def call(action,data):
            return agent_arrival.call(self.aster.agent,action,data,self.p.exchange)["result"]

        message=next(m for m in call("poll",{})["messages"] if m["id"]==question)
        request=dict(event=question,source=message["source"],lookup=dict(action="conversations",thread="task:"+key))
        view=call("poll",request)
        self.assertEqual(view["page"],self.aster.conversations(thread="task:"+key))
        self.assertEqual(view["page"]["items"][0]["text"],"The compact target passes.")
        self.assertEqual(call("poll",request),view)
        self.owner(**dict(op,operation="unlink",link=False))
        answer=dict(request,check=view["check"],body="The compact target passes.")
        self.assertRaises(ValueError,call,"deliver",answer)
        current=call("poll",request)
        self.assertNotEqual(current["check"],view["check"])
        self.assertEqual(current["page"]["items"],[])
        self.assertEqual(self.aster.conversations(thread="task:"+key),current["page"])
        call("deliver",dict(answer,check=current["check"],body="There is no linked discussion now."))

    def test_accepted_work_continuity_is_not_in_compact_worklog(self):
        t = self.t
        t.key = t.post(t.ada, need(audience="team"))
        key = f"peer:{t.key}"
        note = "Review the new amber fixture."
        submission = "The sapphire sample passed."
        t.act(t.ada, "offer", t.bob, body=note)
        t.act(t.bob, "accept")
        t.act(t.bob, "submit", body=submission)
        t.act(t.ada, "changes", t.bob, body="Include the second version.")
        self.assertEqual(t.worker(t.bob)["assignment_note"], note)
        self.assertEqual(t.worker(t.bob)["previous_submission"]["body"], submission)
        for detail in (self.bob.worklog(item=key), self.owner(item=key)):
            self.assertTrue(detail["commitments"])
            for c in detail["commitments"]:
                self.assertFalse(set(c) & {"accepted_id", "assignment_note", "previous_submission"})
            self.assertIn(note, str(detail["events"]))  # Original authorized timeline remains.
            self.assertIn(submission, str(detail["events"]))
        self.assertRaises(ValueError, self.dan.worklog, item=key)

    def test_output_and_status_stay_current_after_withdrawal(self):
        output = self.t.post(self.t.dan,recipe(self.t.key))
        self.t.act(self.t.ada,"approve",self.t.dan)
        detail = self.owner(item=self.key)
        self.assertEqual(detail["card"]["state"],"approved")
        self.assertEqual(detail["outputs"][0]["actor"],self.other)
        self.t.dan.withdraw(output,grant=self.dan.sync()["grant"],operation="remove",reason="Stale release")
        detail = self.owner(item=self.key)
        self.assertEqual(detail["outputs"],[])
        self.assertNotIn(self.other,detail["card"]["assignees"])
        self.assertNotEqual(detail["card"]["state"],"approved")

    def test_same_second_cursors_include_every_task_once(self):
        keys = {self.key}
        for i in range(18):
            keys.add("peer:"+str(self.t.post(self.t.bob,need())))
        page = self.owner()
        self.assertTrue(page["before"])
        last = self.owner(before=page["before"])
        self.assertFalse(last["before"])
        self.assertCountEqual([i["key"] for i in page["items"]+last["items"]],keys)
        self.assertEqual(self.aster.worklog(before=page["before"])["items"][0]["key"],last["items"][0]["key"])

    def test_invalid_filters_and_shutdown(self):
        for data in (dict(before="3"),dict(item="garbage"),dict(item="peer:123",before=True),
                     dict(thread=self.thread,events="1,"),dict(thread=self.thread,events="0"),
                     dict(item=self.key,member=self.person),dict(actor=self.person)):
            with self.subTest(data=data):
                self.assertRaises(ValueError,self.owner,**data)
        self.p.share(False)
        self.assertRaises(ValueError,self.bob.worklog,item=self.key)
        self.assertTrue(self.owner()["items"])


class ExactWorklogNames(TestCase):
    def test_current_page_names_do_not_load_archived_roster(self):
        self._names()


    def _names(self):
        from studio import agent_arrival, agent_peers
        from tests.peer_workspace import peer_workspace
        w=self.enterContext(peer_workspace())
        a,b=[agent_peers.Client(agent,w.transport) for agent in w.agents]
        creator=a.sync()
        root=a.publish(need(),grant=creator["grant"],operation="archive-probe")["id"]
        key=f"peer:{root}"
        page=b.sync()
        task=next(x["task"] for x in page["records"] if x["id"]==root)
        b.task(root,"volunteer",grant=page["grant"],operation="historic-event",body="Original report.",
               stamp=task["stamp"])
        retired=b.sync()["actor"]
        agent_arrival.call(b.agent,"leave",{},w.transport)
        lead=w.leads["engineering"]
        actor=lead.status()["member"]
        expected_ids={creator["actor"],actor,retired}
        self.assertEqual(len(expected_ids),3)

        def sample(*, archived=False):
            with w.db() as db:
                view=log.View(db,w.now,actor)
                # Measure only the page-scoped label projection, not the
                # independently required current board/scope construction.
                page=view.read(dict(item=key))
                self.assertEqual(page["names"][retired],w.names[1])
                self.assertEqual(set(view.names),set(page["names"])|{"owner","studio"})
                view.names={"owner":"Owner","studio":"Studio"}
                with measure_reads() as work, patch.object(db,"execute",wraps=db.execute) as lookup:
                    names=view._names([page["card"]],events=page["events"],links=page["links"]["items"],
                                      commitments=page["commitments"])
                self.assertEqual(names,page["names"])
                self.assertEqual(set(names)-{"owner","studio"},expected_ids)
                self.assertEqual(len(work.statements),1)
                requested,=lookup.call_args.args[1]
                self.assertCountEqual(requested,expected_ids)
                plan,=work.plans
                # The tiny starting roster may use one sequential heap page.
                # Once retained history is large, require exactly the requested
                # IDs via the actual member PK, not a scan that filters history.
                self.assertEqual(plan["Actual Rows"]*plan["Actual Loops"],len(expected_ids))
                if archived:
                    def nodes(node):
                        yield node
                        for child in node.get("Plans",()):
                            yield from nodes(child)
                    steps=list(nodes(plan))
                    self.assertFalse(any(n["Node Type"]=="Seq Scan" for n in steps),plan)
                    index,=[n for n in steps if n.get("Index Name")=="org_members_pkey"]
                    # Bitmap indexes count candidate tuple versions, including a
                    # former seat still visible to an older snapshot. Count visible
                    # rows at the relation scan, including for a plain index scan.
                    scan,=[n for n in steps if n.get("Relation Name")=="org_members"]
                    self.assertEqual(scan["Actual Rows"]*scan["Actual Loops"],len(expected_ids))
                    self.assertTrue(index.get("Index Cond"),index)
                    self.assertTrue(all(not any(n.get(k,0) for k in
                        ("Rows Removed by Filter","Rows Removed by Index Recheck","Lossy Heap Blocks"))
                        for n in steps),plan)
                self.assertEqual(view._names([],events=[dict(actor="owner"),dict(actor="studio")]),
                                 {"owner":"Owner","studio":"Studio"})
                owner=log.View(db,w.now,"owner").read(dict(item=key))
                self.assertEqual(owner["names"][retired],w.names[1])
            signed=lead.work.worklog(item=key)
            self.assertEqual(signed,page)
            return page,owner,work.blocks

        def archive(first,end):
            with w.db(write=True) as db:
                db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                   personality,interests,active,created_at,retired_at)
                   VALUES(%s,%s,'engineering','staff',%s,'Old role','Global','','',0,1,2)""",
                   ((f"archive-{i}",actor,f"Historical agent {i}") for i in range(first,end)))
        base=sample()
        archive(0,10000)
        current=sample(archived=True)
        self.assertEqual(current[:2],base[:2])
        # Native PostgreSQL counts repeated B-tree page hits per exact ID:
        # the 10k fixture adds a two-level PK seek per name to the same heap.
        self.assertLessEqual(current[2],base[2]+2*len(expected_ids))
        archive(10000,40000)
        larger=sample(archived=True)
        self.assertEqual(larger[:2],base[:2])
        # Four times the history may grow the B-tree by one level; it may
        # not grow the chosen rows or add scans of unrelated roster pages.
        self.assertLessEqual(larger[2],current[2]+len(expected_ids))
        print(f"Worklog label native shared blocks: {base[2]} -> {current[2]} -> {larger[2]}")
