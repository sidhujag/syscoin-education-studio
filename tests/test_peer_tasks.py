"""Signed choices against a disposable founder, two teams and the real board."""
import os
from contextlib import contextmanager
from itertools import count
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_wasm, org_peer_access, org_peer_tasks, org_peers, org_roster, org_store as store, org_worklog
from studio.agent import Agent
from studio.agent_peers import Client
from studio.agent_store import encode
from tests import peer_reviews
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture
from tests.native_pg_metrics import measure_reads, trace_statements, index_exists, advance_fixture_identity
from tests import test_peer_placement as placement
from tests.test_agent_tools import copy_tool
from tests.independent_fixtures import current, place
from tests.test_peer_records import evidence, need, recipe, records


def chart(packet):
    ids = {r["name"]:r["application"] for r in packet["applications"]}
    return dict(placements=[
        place(ids["Ada"],sector="engineering",rank="manager",role="Build lead"),
        place(ids["Bob"],ids["Ada"],"engineering",role="Build investigator"),
        place(ids["Cam"],sector="community",rank="manager",role="Tutorial lead"),
        place(ids["Dan"],ids["Cam"],"community",role="Writer")])


class Tasks(TestCase):
    def setUp(self):
        p = self.p = setup_fixture(self,placement.Placement())
        agents = [p.agent]+[p.submit(name) for name in ("Ada","Bob","Cam","Dan")]
        self.assertEqual(p.call(p.decision(policy=chart))["placed"],4)
        self.aster,self.ada,self.bob,self.cam,self.dan = [Client(a,p.exchange) for a in agents]
        self.serial = count()
        self.key = self.post(self.bob,need())

    def post(self, client, item):
        return client.publish(item,grant=client.sync()["grant"],operation=f"p-{next(self.serial)}")["id"]

    def view(self, client):
        return records(client.sync())[self.key]["task"]

    def request(self, client, step, to=None, body="Current reason"):
        page = client.sync()
        member = to.sync()["actor"] if to else ""
        return dict(target=self.key,step=step,member=member,grant=page["grant"],body=body,
                    operation=f"t-{next(self.serial)}",stamp=records(page)[self.key]["task"]["stamp"])

    def act(self, client, step, to=None, body="Current reason"):
        return client.task(**self.request(client,step,to,body))

    def history(self, client, before=0):
        return client.task_history(self.key,grant=client.sync()["grant"],before=before)

    def worker(self, client):
        actor = client.sync()["actor"]
        return next(c for c in self.view(client)["commitments"] if c["member"]==actor)

    def archive_tasks(self):
        # Genuine neighboring public task and closed update receipt, then a
        # large retained same-goal archive using the exact existing schemas.
        target = self.key
        archive = self.post(self.ada,need())
        self.key = archive
        self.act(self.dan,"volunteer")
        update = self.act(self.dan,"update",body="Prior work.")
        self.ada.close(archive,grant=self.ada.sync()["grant"],operation="archive")
        self.key = target
        with self.p.db() as db:
            entry_columns = ("goal","actor","seat","name","created","kind","target","audience","circle","details","state","reason","changed","title_key")
            event_columns = ("actor","seat","name","at","step","member","recipient","body","through","output","submission","reservation")
            entry = tuple(db.execute("SELECT "+",".join(entry_columns)+" FROM org_peer_entries WHERE id=%s",(archive,)).fetchone())
            row = tuple(db.execute("SELECT "+",".join(event_columns)+" FROM org_peer_task_events WHERE id=%s",(update["id"],)).fetchone())
            base = db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
            event_base = db.execute("SELECT max(id) FROM org_peer_task_events").fetchone()[0]
            ids = list(range(base+1,base+12001))
            db.executemany("INSERT INTO org_peer_entries(id,"+",".join(entry_columns)+") VALUES("+",".join("%s" for _ in range(15))+")",
                           ((key,*entry) for key in ids))
            db.executemany("INSERT INTO org_peer_task_events(id,target,"+",".join(event_columns)+") VALUES("+",".join("%s" for _ in range(14))+")",
                           ((event_base+i+1,key,*row) for i,key in enumerate(ids)))
            advance_fixture_identity(db,"org_peer_entries")
            advance_fixture_identity(db,"org_peer_task_events")
            db.execute("ANALYZE org_peer_entries, org_peer_task_events")

    def test_new_signed_opportunity_does_not_project_existing_tasks(self):
        grant=self.bob.sync()["grant"]
        self.act(self.dan,"volunteer")
        retained=self.dan.task_history(self.key,grant=self.dan.sync()["grant"])
        item=dict(need(exclusive=True,budget_micros=123),title="Example current opportunity")
        def publish(operation):
            with measure_reads() as work, patch.object(
                    org_peer_tasks,"_project",wraps=org_peer_tasks._project) as project:
                result=self.bob.publish(item,grant=grant,operation=operation)
            return result,work.blocks,project.call_count

        first,baseline,small=publish("new-root-before")
        self.archive_tasks()
        current,work,large=publish("new-root-after")
        self.assertEqual((first["state"],current["state"]),("open","open"))
        self.assertGreater(current["id"],first["id"])
        self.assertEqual((small,large),(0,0))
        self.assertLessEqual(work,baseline+40,(baseline,work))
        print(f"new signed root work: {baseline} -> {work}")
        self.assertEqual(self.bob.publish(item,grant=grant,operation="new-root-after"),current)
        self.assertEqual(self.bob.reconcile("new-root-after"),current)
        row=records(self.bob.sync())[current["id"]]
        self.assertEqual((row["title"],row["state"],row["task"]["state"]),
                         (item["title"],"open","open"))
        self.assertTrue(row["exclusive"])
        self.assertEqual(row["budget_micros"],123)
        self.assertEqual(self.dan.task_history(self.key,grant=self.dan.sync()["grant"]),retained)
        with self.assertRaises(ValueError):
            self.bob.publish(dict(item,title="Different root"),grant=grant,operation="new-root-after")
        with self.assertRaises(ValueError):
            self.bob.publish(dict(item,target=self.key),grant=grant,operation="bad-root")
        for change in ({"budget_micros":-1},{"exclusive":1},{"audience":"unknown"}):
            with self.assertRaises(ValueError):
                self.bob.publish(dict(item,**change),grant=grant,operation=f"invalid-{next(iter(change))}")
        def lost(packet):
            self.p.exchange(packet)
            raise TimeoutError("Committed publication without acknowledgement.")
        with self.assertRaises(TimeoutError):
            Client(Agent(self.bob.agent.path),lost).publish(item,grant=grant,operation="lost-root")
        cold=Client(Agent(self.bob.agent.path),self.p.exchange)
        recovered=cold.resume("lost-root")
        self.assertEqual(recovered["state"],"open")
        self.assertEqual(cold.publish(item,grant=grant,operation="lost-root"),recovered)
        private=self.bob.publish(dict(item,audience="team"),grant=grant,operation="private-root")
        self.assertIn(private["id"],records(self.bob.sync()))
        self.assertNotIn(private["id"],records(self.dan.sync()))
        with self.p.db() as db:
            roots=[row[0] for row in db.execute("""SELECT id FROM org_peer_entries
                WHERE kind='opportunity' AND (details::jsonb->>'title')=%s ORDER BY id""",
                (item["title"],))]
            self.assertEqual(roots,[first["id"],current["id"],recovered["id"],private["id"]])
            self.assertFalse(db.execute("""SELECT 1 FROM org_peer_task_events
                WHERE target = ANY(%s::bigint[])""",(roots,)).fetchone())
        self.p.share(False)
        self.assertEqual(self.bob.reconcile("new-root-after"),current)
        self.p.share(True)
        with self.assertRaises(ValueError):
            self.bob.publish(item,grant=grant,operation="stale-root")


    def test_signed_contribution_publish_ignores_unrelated_task_archive(self):
        target=self.key
        grant=self.dan.sync()["grant"]
        self.act(self.dan,"volunteer")
        self.act(self.dan,"update")
        def publish(item,operation):
            with measure_reads() as work, patch.object(
                    org_peer_tasks,"_project",wraps=org_peer_tasks._project) as projection:
                result=self.dan.publish(item,grant=grant,operation=operation)
            return result,work.blocks,[call.args[1]["id"] for call in projection.call_args_list]

        def use_rows():
            with store.database(self.p.path) as db:
                if db.table_exists("org_peer_use"):
                    return [tuple(row) for row in db.execute("SELECT * FROM org_peer_use ORDER BY id")]
                return []

        uses=use_rows()
        original,small,first_roots=publish(recipe(target),"first-output")
        self.archive_tasks()
        replacement=dict(recipe(target),title="Revised current method",replaces=original["id"])
        current,large,second_roots=publish(replacement,"current-output")
        self.assertEqual((original["state"],current["state"]),("active","active"))
        self.assertEqual((first_roots,second_roots),([target],[target]))
        self.assertLessEqual(large,small+40,(small,large))
        print(f"signed contribution work: {small} -> {large}")
        self.assertEqual(self.dan.publish(replacement,grant=grant,operation="current-output"),current)
        self.assertEqual(self.dan.reconcile("first-output"),original)
        self.assertEqual(self.dan.reconcile("current-output"),current)
        self.assertEqual(use_rows(),uses)
        actor=self.dan.sync()["actor"]
        with store.database(self.p.path) as db:
            scope=org_peer_access.Scope(db,self.p.now,actor)
            full=org_peers.Board(scope)
            exact=org_peers.Board(scope,opportunities=[target])
            self.assertEqual(org_peer_tasks.history(exact,target),org_peer_tasks.history(full,target))
            self.assertEqual(full.records[original["id"]]["state"],"superseded")
            self.assertEqual(full.records[current["id"]]["version"],2)
        # A genuine fork stays within the selected root. Cross-root references
        # and non-opportunity targets keep their earlier rejection path.
        fork=self.bob.publish(dict(recipe(target),fork=current["id"]),grant=self.bob.sync()["grant"],
                              operation="same-root-fork")
        self.assertEqual(fork["state"],"active")
        other=self.post(self.bob,need())
        other_output=self.dan.publish(recipe(other),grant=grant,operation="other-output")
        for i,item in enumerate((dict(recipe(target),fork=other_output["id"]),
                     dict(recipe(target),replaces=other_output["id"]),recipe(other_output["id"]),
                     recipe(True),recipe(2**63))):
            with self.assertRaises(ValueError):
                self.dan.publish(item,grant=grant,operation=f"invalid-target-{i}")
        private=self.post(self.bob,need(audience="team"))
        with self.assertRaises(ValueError):
            self.dan.publish(recipe(private),grant=grant,operation="wrong-team-output")
        allowed=self.ada.publish(recipe(private),grant=self.ada.sync()["grant"],operation="team-output")
        self.assertEqual(allowed["state"],"active")
        # An exclusive root honors only its exact current holder and lease.
        exclusive=self.post(self.bob,need(exclusive=True))
        reserved=self.dan.claim(exclusive,grant=grant,operation="reserve-output")
        with self.assertRaises(ValueError):
            self.bob.publish(dict(recipe(exclusive),lease=reserved["lease"]),grant=self.bob.sync()["grant"],
                             operation="wrong-holder")
        output=dict(recipe(exclusive),lease=reserved["lease"])
        def lost(packet):
            self.p.exchange(packet)
            raise TimeoutError("Contribution committed without acknowledgement.")
        with self.assertRaises(TimeoutError):
            Client(Agent(self.dan.agent.path),lost).publish(output,grant=grant,operation="lost-output")
        cold=Client(Agent(self.dan.agent.path),self.p.exchange)
        recovered=cold.resume("lost-output")
        self.assertEqual(recovered["state"],"active")
        self.assertEqual(cold.publish(output,grant=grant,operation="lost-output"),recovered)
        self.assertNotIn("lease",cold.reconcile("reserve-output"))
        with self.assertRaises(ValueError):
            cold.publish(output,grant=grant,operation="spent-lease")
        with store.database(self.p.path) as db:
            self.assertEqual([r[0] for r in db.execute("""SELECT id FROM org_peer_entries
                WHERE kind='contribution' AND target=%s ORDER BY id""",(target,))],
                [original["id"],current["id"],fork["id"]])
            self.assertEqual([r[0] for r in db.execute("""SELECT id FROM org_peer_entries
                WHERE kind='contribution' AND target=%s""",(exclusive,))],[recovered["id"]])
        self.assertEqual(use_rows(),uses)
        self.p.share(False)
        self.assertEqual(cold.reconcile("lost-output"),recovered)
        self.p.share(True)
        with self.assertRaises(ValueError):
            cold.publish(recipe(target),grant=grant,operation="stale-contribution")


    def test_exact_signed_task_history_ignores_unrelated_goal_archive(self):
        self.act(self.ada,"offer",self.dan)
        self.act(self.dan,"accept")
        for i in range(18):
            self.act(self.dan,"update",body=f"Build progress {i}.")
        self.act(self.dan,"submit",body="Build passed.")
        self.act(self.cam,"approve",self.dan)
        target = self.key
        clients = (self.aster,self.ada,self.bob,self.cam,self.dan)
        grants = [c.sync()["grant"] for c in clients]
        def snapshot(client,grant,before=0):
            try:
                return (True,client.task_history(target,grant=grant,before=before))
            except ValueError as exc:
                return (False,str(exc))
        first = snapshot(self.dan,grants[-1])[1]
        self.assertEqual(len(first["events"]),16)
        cursor = first["before"]
        self.assertGreater(cursor,0)
        self.assertEqual(len(snapshot(self.dan,grants[-1],cursor)[1]["events"]),6)

        def measured(before):
            with measure_reads() as work:
                page = snapshot(self.dan,grants[-1],before)
            return page,work.blocks
        small = [measured(0),measured(cursor)]
        snapshots = [(snapshot(client,grant),snapshot(client,grant,cursor)) for client,grant in zip(clients,grants)]
        self.archive_tasks()
        for before,(prior,work) in zip((0,cursor),small):
            page,ticks = measured(before)
            self.assertEqual(page,prior)
            self.assertLessEqual(ticks,work+40)
        self.assertEqual([(snapshot(client,grant),snapshot(client,grant,cursor)) for client,grant in zip(clients,grants)],snapshots)


    def test_exact_claim_receipt_does_not_replay_same_task_progress(self):
        target=self.key=self.post(self.bob,need(exclusive=True))
        grant=self.dan.sync()["grant"]
        def lost(packet):
            self.p.exchange(packet)
            raise TimeoutError("Claim committed without acknowledgement.")
        with self.assertRaises(TimeoutError):
            Client(self.dan.agent,lost).claim(target,grant=grant,operation="live-claim",seconds=120)
        cold=Client(Agent(self.dan.agent.path),self.p.exchange)
        original=cold.resume("live-claim")
        self.assertEqual((original["id"],original["state"],original["until"]),(target,"claimed",self.p.now+120))
        self.act(self.dan,"volunteer")
        update=self.act(self.dan,"update")

        def measured():
            with measure_reads() as work, patch.object(
                    org_peer_tasks,"_project",wraps=org_peer_tasks._project) as project:
                result=cold.reconcile("live-claim")
            return result,work.blocks,project.call_count

        def retained():
            with store.database(self.p.path) as db:
                return (tuple(db.execute("SELECT * FROM org_peer_claims WHERE entry=%s",(target,)).fetchone()),
                        db.execute("SELECT count(*) FROM org_peer_task_events WHERE target=%s",(target,)).fetchone()[0],
                        db.execute("SELECT count(*) FROM org_peer_writes").fetchone()[0])

        prior=retained()
        first,small,small_projections=measured()
        self.assertEqual(first,original)
        self.assertEqual(retained(),prior)
        # Retain genuine shaped same-task updates; no new claims, receipts or
        # commitment authority. Its exact task history still needs projection.
        with self.p.db() as db:
            sample=dict(db.execute("SELECT * FROM org_peer_task_events WHERE id=%s",(update["id"],)).fetchone())
            sample.pop("id")
            columns=tuple(sample)
            db.executemany("INSERT INTO org_peer_task_events("+",".join(columns)+") VALUES("+
                ",".join("%s" for _ in columns)+")",(tuple(sample.values()) for _ in range(12000)))
        history=cold.task_history(target,grant=grant)
        self.assertEqual(history["task"]["commitments"][0]["state"],"working")
        self.assertEqual(len(history["events"]),16)
        prior=retained()
        second,large,large_projections=measured()
        self.assertEqual(second,original)
        self.assertEqual(retained(),prior)
        self.assertEqual((small_projections,large_projections),(0,0))
        self.assertLessEqual(large,small+20,(small,large))
        print(f"same-task claim receipt work: {small} -> {large}")
        with self.p.db() as db:
            db.execute("DROP INDEX org_peer_task")
        self.assertEqual(measured()[0],original)
        self.assertEqual(retained(),prior)
        with store.database(self.p.path) as db:
            self.assertFalse(index_exists(db,"org_peer_task"))
        self.assertEqual(cold.task_history(target,grant=grant),history)

        historical={k:v for k,v in original.items() if k!="lease"}
        self.p.now+=120
        self.assertEqual(cold.reconcile("live-claim"),historical)
        cam=self.cam.sync()["grant"]
        replacement=self.cam.claim(target,grant=cam,operation="replacement-claim")
        self.assertNotEqual(replacement["lease"],original["lease"])
        self.assertEqual(cold.reconcile("live-claim"),historical)
        self.assertEqual(self.cam.reconcile("replacement-claim"),replacement)
        self.cam.release(target,grant=cam,operation="release-new",lease=replacement["lease"])
        self.assertNotIn("lease",self.cam.reconcile("replacement-claim"))
        held=self.post(self.bob,need(exclusive=True))
        self.dan.claim(held,grant=grant,operation="held-root-claim")
        with self.p.db() as db:
            db.execute("UPDATE org_members SET role='Changed author role' WHERE name='Bob'")
        self.assertNotIn("lease",cold.reconcile("held-root-claim"))
        self.assertEqual(cold.reconcile("live-claim"),historical)


    def test_exact_signed_claim_receipt_ignores_unrelated_tasks(self):
        target=self.key=self.post(self.bob,need(exclusive=True))
        original=self.ada.claim(target,grant=self.ada.sync()["grant"],operation="prior-delivery")
        output=self.post(self.ada,dict(recipe(target),lease=original["lease"]))
        self.post(self.bob,evidence(output,"fail","Earlier check"))
        dan=self.dan.sync(); cam=self.cam.sync()
        self.assertTrue(records(dan)[output]["contested"])
        def lost(request):
            self.p.exchange(request)
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            Client(self.dan.agent,lost).claim(target,grant=dan["grant"],operation="claim-recovery",seconds=5)
        cold=Client(Agent(self.dan.agent.path),self.p.exchange)

        def measured(client, operation):
            with measure_reads() as work:
                result=client.reconcile(operation)
            return result,work.blocks

        accepted,small=measured(cold,"claim-recovery")
        self.assertEqual((accepted["id"],accepted["state"],accepted["until"]),(target,"claimed",self.p.now+5))
        def oracle(actor):
            with self.p.db() as db:
                scope=org_peer_access.Scope(db,self.p.now,actor)
                return org_peers.Board(scope).claims.get(target)
        self.assertEqual(oracle(dan["actor"]),accepted["lease"])
        self.archive_tasks()
        recovered,large=measured(cold,"claim-recovery")
        self.assertEqual(recovered,accepted)
        self.assertEqual(oracle(dan["actor"]),accepted["lease"])
        self.assertLessEqual(large,small+40,f"exact claim receipt work: {small} -> {large}")
        print(f"exact claim receipt work: {small} -> {large}")
        # It remains the original acknowledgement across expiry, replacement,
        # release and a changed sharing epoch, not a new reservation.
        self.p.now+=5
        historical=dict(accepted)
        del historical["lease"]
        self.assertEqual(cold.reconcile("claim-recovery"),historical)
        self.assertIsNone(oracle(dan["actor"]))
        replacement=self.cam.claim(target,grant=cam["grant"],operation="next-reservation")
        self.assertEqual(cold.reconcile("claim-recovery"),historical)
        self.assertNotEqual(replacement["lease"],accepted["lease"])
        self.assertEqual(measured(self.cam,"next-reservation")[0],replacement)
        self.cam.release(target,grant=cam["grant"],operation="release-replacement",lease=replacement["lease"])
        self.assertEqual(self.cam.reconcile("next-reservation"),{k:v for k,v in replacement.items() if k!="lease"})
        later=cold.claim(target,grant=dan["grant"],operation="reservation-before-pause")
        self.assertEqual(oracle(dan["actor"]),later["lease"])
        self.p.share(False)
        self.assertEqual(cold.reconcile("reservation-before-pause"),{k:v for k,v in later.items() if k!="lease"})
        self.p.share(True)
        self.assertEqual(cold.reconcile("reservation-before-pause"),{k:v for k,v in later.items() if k!="lease"})
        self.assertIsNone(oracle(dan["actor"]))
        moved=cold.claim(target,grant=cold.sync()["grant"],operation="reservation-before-role-change")
        self.assertEqual(oracle(dan["actor"]),moved["lease"])
        for role in ("Editor","Writer"):
            self.p.now+=1
            preview=self.p.preview()
            plan=current(preview["packet"])
            plan["Dan"]["role"]=role
            self.assertEqual(self.p.call(dict(action="apply",stamp=preview["stamp"],grant=preview["grant"],
                operation="claim-role-"+role,plan=dict(placements=list(plan.values()))))["changed"],1)
            self.assertEqual(cold.reconcile("reservation-before-role-change"),{k:v for k,v in moved.items() if k!="lease"})
            self.assertIsNone(oracle(dan["actor"]))
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_writes WHERE operation='claim-recovery'").fetchone()[0],1)
            self.assertFalse(db.table_exists("org_turns"))


    def test_unattributed_cross_team_reports_are_not_claimed_as_one_operator(self):
        ref=self.post(self.dan,recipe(self.key))
        check=evidence(ref,"pass","unattributed check")
        self.post(self.bob,check)
        self.post(self.bob,evidence(ref,"used","unattributed fresh use",validation=check["receipt"]))
        page=self.dan.sync()
        record=records(page)[ref]
        self.assertEqual((record["checks"],record["uses"],record["local_checks"],record["local_uses"]),(0,0,1,1))
        self.assertTrue(record["recommended"])
        self.assertEqual(record["reason"],"Checked and used; independent operator evidence is unconfirmed.")
        with self.p.db() as db:
            view=org_peer_access.Scope(db,self.p.now,page["actor"])
            self.assertEqual(view.seat(page["actor"]).operator,"unattributed")

    def test_creator_questions_and_voluntary_assignment_are_distinct_from_paid_work(self):
        def baseline():
            with self.p.db() as db:
                return [[tuple(r) for r in db.execute("SELECT * FROM "+table)]
                        for table in ("org_members","org_control","org_milestones")]
        original = baseline()
        self.act(self.ada,"question",body="Which architecture failed?")
        offer = self.act(self.aster,"offer",self.dan,body="Would you cross-check the guide?")
        self.assertEqual(self.worker(self.dan)["state"],"offered")
        self.assertEqual(self.worker(self.dan)["offer_id"],offer["id"])
        self.assertEqual(self.view(self.bob)["curation"]["body"],"Which architecture failed?")
        self.assertRaises(ValueError,self.act,self.dan,"answer")
        self.act(self.bob,"answer",body="Linux ARM.")
        self.act(self.ada,"revise",body="Please add the target version.")
        self.act(self.bob,"answer",body="Build 311.")
        self.act(self.ada,"useful")
        self.act(self.dan,"decline")
        self.assertEqual(self.worker(self.dan)["state"],"declined")
        self.assertRaises(ValueError,self.act,self.dan,"submit")
        self.assertEqual(records(self.bob.sync())[self.key]["state"],"open")
        self.assertEqual(baseline(),original)

    def test_volunteer_across_teams_request_role_change_and_handoff_only_on_accept(self):
        interest = self.act(self.dan,"interest",body="Please consider me for QA.")
        start = self.act(self.dan,"volunteer")
        self.act(self.dan,"update",body="I can reproduce the issue.")
        work = self.worker(self.dan)
        self.assertEqual((work["interest"],work["volunteer_id"]),(interest["id"],start["id"]))
        self.assertEqual(work["interest_body"],"Please consider me for QA.")
        self.act(self.dan,"transfer",self.bob)
        self.assertEqual(self.worker(self.dan)["state"],"working")
        self.assertEqual(self.worker(self.bob)["from_member"],self.dan.sync()["actor"])
        self.act(self.bob,"decline")
        self.assertEqual(self.worker(self.dan)["state"],"working")
        self.act(self.dan,"transfer",self.ada)
        self.act(self.ada,"accept")
        self.assertEqual(self.worker(self.dan)["state"],"transferred")
        self.assertEqual(self.worker(self.ada)["state"],"working")
        self.assertNotIn("volunteer_id",self.worker(self.ada))
        self.assertRaises(ValueError,self.act,self.dan,"submit")
        self.assertEqual(self.aster.sync()["people"][self.cam.sync()["actor"]]["role"],"Tutorial lead")

    def model_reviews(self, private, dismiss=False, *, contributions=False):
        import json
        from studio import agent_initiative, agent_models
        if private:
            self.bob.close(self.key,grant=self.bob.sync()["grant"],operation="quiet-public")
            self.key=self.post(self.bob,need(audience="team"))
        if contributions:
            self.post(self.ada,recipe(self.key))
            self.post(self.bob,dict(recipe(self.key),body="Verify the package checksum."))
        else:
            for peer in (self.ada,self.bob):
                self.act(peer,"volunteer")
                self.act(peer,"submit")
        agent_initiative.volunteer(self.p.agent,operation="reviews",objective=placement.GOAL,
                                   focus="Review submitted work",calls=None,transport=self.p.exchange,oversee=True)
        choices=[]
        def choose(route,prompt,**kwargs):
            packet=json.loads(prompt)
            card=next(c for c in packet["records"] if c["id"]==self.key)
            members=card["task"]["offers"]["approve"]
            choices.append(list(members))
            reply=(dict(action="skip",title="",text="") if dismiss and len(choices)==2 else
                   dict(action=f"approve_{self.key}",title=members[0],text="Verified work."))
            self.assertEqual(bool(packet.get("team_only")),private)
            return json.dumps(reply),(22,31)
        def lost(packet):
            result=self.p.exchange(packet)
            if packet["data"]["action"]=="task":
                raise TimeoutError("Committed review without acknowledgement.")
            return result
        def wake(transport=None):
            return agent_initiative.idle(Agent(self.p.agent.path),transport or self.p.exchange)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose) as model:
            self.assertRaises(TimeoutError,wake,lost)
            self.assertEqual(wake(),"ready")
            self.assertEqual(model.call_count,1)
            self.assertEqual(sorted(i["state"] for i in self.view(self.aster)["commitments"]),
                             ["approved","submitted"])
            self.assertEqual(wake(),"ready")
            self.assertEqual(model.call_count,2)
            self.assertEqual([len(i) for i in choices],[2,1])
            self.assertEqual(sorted(i["state"] for i in self.view(self.aster)["commitments"]),
                             ["approved","submitted" if dismiss else "approved"])
            self.assertEqual(wake(),"waiting")
            self.assertEqual(model.call_count,2)
        steps=[event for event in self.history(self.aster)["events"] if event["step"]=="approve"]
        self.assertEqual(len(steps),1 if dismiss else 2)

    def test_private_review_leaves_other_submission_available(self):
        self.model_reviews(True)

    def test_public_review_leaves_other_submission_available(self):
        self.model_reviews(False)

    def test_public_review_leaves_other_contribution_available(self):
        self.model_reviews(False,contributions=True)

    def test_team_review_leaves_other_contribution_available(self):
        self.model_reviews(True,contributions=True)

    def test_explicit_skip_settles_remaining_visible_contribution(self):
        self.model_reviews(False,dismiss=True,contributions=True)

    def test_explicit_skip_settles_remaining_visible_submission(self):
        self.model_reviews(True,dismiss=True)

    def _five_submissions(self, private):
        from studio import agent_initiative
        more=[self.p.submit(name) for name in ("Eli","Fay","Gus")]
        def expanded(packet):
            ids={r["name"]:r["application"] for r in packet["applications"]}
            plan=chart(packet)
            plan["placements"].extend(place(ids[name],ids["Ada"],"engineering",role="QA")
                                      for name in ("Eli","Fay","Gus"))
            return plan
        self.p.call(self.p.decision("expand",expanded))
        if private:
            self.bob.close(self.key,grant=self.bob.sync()["grant"],operation="quiet-public")
            self.key=self.post(self.bob,need(audience="team"))
        peers=[self.ada,self.bob,*[Client(a,self.p.exchange) for a in more]]
        for peer in peers:
            self.act(peer,"volunteer")
            self.act(peer,"submit")
        agent_initiative.volunteer(self.p.agent,operation="reviews",objective=placement.GOAL,
                                   focus="Review work",calls=None,transport=self.p.exchange,oversee=True)
        return {peer.sync()["actor"]:peer for peer in peers}

    def test_private_review_does_not_consume_an_unshown_submission(self):
        import json
        from studio import agent_initiative, agent_models
        self._five_submissions(True)
        choices=[]
        def choose(route,prompt,**kwargs):
            card=json.loads(prompt)["records"][0]
            members=card["task"]["offers"]["approve"]
            choices.append(len(members))
            return json.dumps(dict(action=f"approve_{self.key}",title=members[0],text="Verified.")),(22,31)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
            for _ in range(5):
                self.assertEqual(agent_initiative.idle(self.p.agent,self.p.exchange),"ready")
            self.assertEqual(agent_initiative.idle(self.p.agent,self.p.exchange),"waiting")
        self.assertEqual(choices,[4,4,3,2,1])
        self.assertEqual([c["state"] for c in self.view(self.aster)["commitments"]],["approved"]*5)

    def _skip_five(self, private, outcome):
        import json
        from studio import agent_initiative, agent_models
        from studio.agent import Agent
        peers=self._five_submissions(private)
        choices=[]
        writes=[]
        def model(route,prompt,**kwargs):
            packet=json.loads(prompt)
            self.assertEqual(bool(packet.get("team_only")),private)
            card=next(c for c in packet["records"] if c["id"]==self.key)
            members=card["task"]["offers"]["approve"]
            self.assertEqual(set(members),{i["member"] for i in card["task"]["commitments"] if i["state"]=="submitted"})
            choices.append(set(members))
            if len(choices)==1 or outcome=="skip":
                reply=dict(action="skip",title="",text="")
            else:
                hidden,=set(peers)-choices[0]
                self.assertIn(hidden,members)
                reply=dict(action=f"approve_{self.key}",title=hidden,text="Verified the remaining work.")
            return json.dumps(reply),(22,31)
        def lost(packet):
            response=self.p.exchange(packet)
            if packet["data"]["action"]=="task":
                writes.append(packet["data"]["operation"])
                raise TimeoutError("Lost the original signed receipt.")
            return response
        def wake(transport=None):
            return agent_initiative.idle(Agent(self.p.agent.path),transport or self.p.exchange)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=model) as mocked:
            self.assertEqual(wake(),"ready")
            self.assertEqual(len(choices[0]),4)
            hidden,=set(peers)-choices[0]
            from studio.agent_store import digest
            with self.p.agent.store() as db:
                settled={r[0] for r in db.execute("SELECT stamp FROM peer_supervision WHERE operation='reviews'")}
            for item in self.view(self.aster)["commitments"]:
                member=item["member"]
                signal=(["team",("activity",item["submission"])] if private else ["public",item["submission"]])
                self.assertEqual(digest(signal) in settled,member in choices[0])
            if outcome=="retire":
                self.act(self.aster,"approve",peers[hidden])
                expected=1
            elif outcome=="approve":
                self.assertRaises(TimeoutError,wake,lost)
                self.assertEqual(wake(),"ready")
                expected=2
            else:
                self.assertEqual(wake(),"ready")
                expected=2
            if expected==2:
                self.assertIn(hidden,choices[1])
            for _ in range(3):
                self.assertEqual(wake(),"waiting")
            self.assertEqual(mocked.call_count,expected)
        by_member={i["member"]:i["state"] for i in self.view(self.aster)["commitments"]}
        self.assertEqual(by_member,{m:"approved" if m==hidden and outcome!="skip" else "submitted" for m in peers})
        self.assertEqual(len(writes),int(outcome=="approve"))
        events=[r for r in self.history(self.aster)["events"] if r["step"]=="approve"]
        self.assertEqual(len(events),int(outcome!="skip"))

    def test_public_skip_reaches_unshown_submission(self):
        self._skip_five(False,"skip")

    def test_private_skip_reaches_unshown_submission(self):
        self._skip_five(True,"skip")

    def test_public_remaining_review_lost_receipt_is_not_repeated(self):
        self._skip_five(False,"approve")

    def test_private_remaining_review_lost_receipt_is_not_repeated(self):
        self._skip_five(True,"approve")

    def test_public_retired_unshown_submission_stays_quiet(self):
        self._skip_five(False,"retire")

    def test_private_retired_unshown_submission_stays_quiet(self):
        self._skip_five(True,"retire")

    def test_offer_accept_submit_changes_then_exact_fresh_manager_review(self):
        self.act(self.ada,"offer",self.dan)
        self.act(self.dan,"accept")
        self.act(self.dan,"submit",body="Build passed locally.")
        stale = self.request(self.ada,"approve",self.dan)
        change = self.act(self.cam,"changes",self.dan,"Attach the runner version.")
        self.act(self.bob,"volunteer")
        current = self.worker(self.dan)
        self.assertEqual((current["review_id"],current["body"]),(change["id"],"Attach the runner version."))
        self.assertRaises(ValueError,self.act,self.ada,"approve",self.dan)
        receipt = self.act(self.dan,"submit",body="Verified with runner 5.")
        self.assertRaises(ValueError,self.ada.task,**stale)
        approved = self.act(self.ada,"approve",self.dan)
        self.assertEqual(self.history(self.dan)["events"][0]["submission"],receipt["id"])
        self.assertEqual(self.worker(self.dan)["review_id"],approved["id"])
        self.assertRaises(ValueError,self.act,self.aster,"approve",self.dan)

    def test_duplicate_suspends_approval_without_destroying_opportunity(self):
        self.post(self.dan,recipe(self.key))
        self.act(self.ada,"approve",self.dan)
        self.assertEqual(self.worker(self.dan)["state"],"approved")
        self.act(self.aster,"duplicate",body="Already tracked in another build request.")
        self.assertEqual(self.view(self.dan)["state"],"duplicate")
        self.assertNotIn("review_id",self.worker(self.dan))
        self.assertRaises(ValueError,self.act,self.cam,"approve",self.dan)
        self.act(self.ada,"useful",body="These are for different architectures.")
        self.assertEqual(self.view(self.dan)["state"],"submitted")
        self.act(self.aster,"approve",self.dan)
        self.assertEqual(records(self.bob.sync())[self.key]["state"],"open")

    def test_unrelated_manager_staff_and_author_cannot_exercise_review(self):
        self.post(self.ada,recipe(self.key))
        for client in (self.cam,self.bob,self.ada):
            self.assertRaises(ValueError,self.act,client,"approve",self.ada)
        self.assertRaises(ValueError,self.act,self.cam,"offer",self.dan)
        self.assertRaises(ValueError,self.act,self.bob,"useful")
        self.assertRaises(ValueError,self.act,self.bob,"offer",self.dan)
        self.assertRaises(ValueError,self.act,self.aster,"approve",self.ada," ")
        self.assertRaises(ValueError,self.act,self.aster,"approve",self.ada,"x"*301)
        self.assertFalse(self.history(self.ada)["events"])

    def test_preexisting_contribution_replacement_and_withdrawal_in_one_second(self):
        original = self.post(self.dan,recipe(self.key))
        self.assertEqual(self.worker(self.dan)["output"],original)
        self.assertFalse(self.history(self.ada)["events"])
        decision = self.request(self.ada,"approve",self.dan)
        self.act(self.aster,"approve",self.dan)
        replacement = self.post(self.dan,dict(recipe(self.key,replaces=original),body="R"*800))
        self.assertRaises(ValueError,self.ada.task,**decision)
        item = self.worker(self.dan)
        self.assertTrue(item["truncated"])
        self.assertEqual((item["state"],item["output"]),("submitted",replacement))
        self.act(self.ada,"approve",self.dan)
        self.assertEqual(self.history(self.ada)["events"][0]["output"],replacement)
        self.dan.withdraw(replacement,grant=self.dan.sync()["grant"],operation="retire")
        self.assertEqual(self.view(self.ada)["commitments"],[])
        self.assertNotIn("approve",self.view(self.ada)["offers"])

    def test_contested_submission_stops_showing_approval(self):
        output = self.post(self.dan,recipe(self.key))
        self.act(self.ada,"approve",self.dan)
        self.post(self.bob,evidence(output,"fail","Linux"))
        self.assertEqual(self.worker(self.dan)["state"],"submitted")
        self.assertRaises(ValueError,self.act,self.aster,"approve",self.dan)
        self.act(self.aster,"changes",self.dan)

    def test_expired_reservation_feedback_is_current_private_and_never_a_timer(self):
        from studio import agent_messages,agent_observation_turn as attention
        self.key=self.post(self.bob,need(exclusive=True))
        def hints(client):
            agent_arrival.call(client.agent,"status",{},self.p.exchange)
            page=agent_messages.events(client.agent,self.p.exchange,after=0)
            events=list(page["events"])
            while page["more"]:
                page=agent_messages.events(client.agent,self.p.exchange,cursor=page["cursor"])
                events.extend(page["events"])
            return [e for e in events if e.get("coordination",{}).get("type")=="work.lease"]
        grant=self.dan.sync()["grant"]
        first=self.dan.claim(self.key,grant=grant,operation="reserve",seconds=5)
        self.assertEqual(self.dan.claim(self.key,grant=grant,operation="reserve",seconds=5),first)
        hint,=hints(self.dan)
        self.assertEqual(hints(self.bob),[hint])
        for client in (self.ada,self.cam,self.aster):
            self.assertFalse(hints(client))
        self.assertEqual(hint["coordination"]["facts"],dict(until=first["until"]))
        self.assertNotIn(first["lease"],encode(hint))
        for client in (self.dan,self.bob):
            agent_messages.catch_up(client.agent,self.p.exchange)
            with client.agent.store() as db:
                receipt,=[item for item in attention.iter_observations(db,client.agent,["studio_chat"])
                          if item["source_id"]==hint["id"]]
                self.assertEqual(receipt["body"]["audience"],"direct")
        with self.p.db() as db:
            count=db.execute("SELECT count(*) FROM org_coord_events").fetchone()[0]
        self.p.now+=5
        for client in (self.dan,self.bob):
            page=client.sync()
            self.assertEqual(records(page)[self.key]["expired_reservation"],first["until"])
            self.assertEqual(page["counts"]["attention"],1)
            self.assertEqual(hints(client),[hint])
        self.assertNotIn("expired_reservation",records(self.cam.sync())[self.key])
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_coord_events").fetchone()[0],count)
            self.assertFalse(db.table_exists("org_turns"))
        self.cam.claim(self.key,grant=self.cam.sync()["grant"],operation="replace")
        self.assertFalse(hints(self.dan))
        replacement,=hints(self.bob)
        self.assertEqual(hints(self.cam),[replacement])
        self.assertNotEqual(replacement["id"],hint["id"])
        self.assertNotIn("expired_reservation",records(self.bob.sync())[self.key])
        self.bob.close(self.key,grant=self.bob.sync()["grant"],operation="close")
        self.assertFalse(hints(self.bob))
        self.assertFalse(hints(self.cam))

    def test_exact_signed_lease_coordination_measures_unrelated_current_roster(self):
        from studio import agent_messages, org_coord_events as coord, cloud_updates
        from tests.native_signed_checks import measured, assert_read_only

        self.key=self.post(self.bob,need(exclusive=True))
        bob,dan=self.bob.sync()["actor"],self.dan.sync()["actor"]
        grant=self.dan.sync()["grant"]
        roster=org_peer_access._roster_projection
        recipients,items=coord.recipients,coord.items
        expected={bob,dan}
        with self.p.db() as db:
            lineage=set(org_roster.active_lineages(db,expected))
        for client in (self.ada,self.cam,self.aster):
            self.assertEqual(agent_arrival.call(client.agent,"status",{},self.p.exchange)["state"],"placed")

        def measure(label,db,read):
            projections,work,sql=[],[],[]
            def observe(db,actors=None):
                result=roster(db,actors)
                projections.append((None if actors is None else sorted(actors),len(result[0])))
                return result
            with patch.object(org_peer_access,"_roster_projection",side_effect=observe), measured(db,work=work,sql=sql):
                value=list(read())
            assert_read_only(sql)
            print("COORD_LEASE_EXACT_ROSTER",label,projections,sum(work),flush=True)
            return value,projections,sum(work)

        def claim(label):
            callbacks=[]
            def observe(db,now,event,current):
                value,projections,work=measure(label+"-callback",db,lambda:recipients(db,now,event,current))
                callbacks.append((event,value,projections,work,len(current)))
                return value
            with patch.object(coord,"recipients",side_effect=observe), patch.object(cloud_updates,"publish") as publish:
                lease=self.dan.claim(self.key,grant=grant,operation=label,seconds=5)
            self.assertTrue(publish.called)
            self.assertEqual(len(callbacks),1)
            event,actors,projections,work,count=callbacks[0]
            self.assertEqual(count,2)
            self.assertEqual(set(actors),expected)
            self.assertEqual(len(actors),2)
            self.assertTrue(expected.issubset(publish.call_args.args[3]))
            return event,lease,projections,work

        def stamp(label,client,event):
            reads=[]
            def observe(db,now,applicant,after,limit,*,scope,ids=None):
                value,projections,work=measure(label,db,lambda:items(db,now,applicant,after,limit,scope=scope,ids=ids))
                reads.append((projections,work,value))
                return value
            with patch.object(coord,"items",side_effect=observe):
                result=agent_messages.event_stamps(client.agent,self.p.exchange,[event])
            self.assertEqual(set(result),{event})
            self.assertEqual(len(reads),1)
            projections,work,value=reads[0]
            self.assertEqual(len(value),1)
            self.assertEqual(value[0]["id"],event)
            return result,projections,work,value[0]

        event,lease,small_callback,small_work=claim("small")
        small=[stamp("small-"+name,client,event) for name,client in (("author",self.bob),("holder",self.dan))]
        self.assertEqual(small[0][3],small[1][3])
        self.assertEqual(small[0][3]["coordination"]["facts"],dict(until=lease["until"]))
        self.assertNotIn(lease["lease"],encode(small[0][3]))
        for client in (self.ada,self.cam,self.aster):
            self.assertEqual(agent_messages.event_stamps(client.agent,self.p.exchange,[event]),{})
        with self.p.db() as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            actors=[f"unrelated-lease-{i:05d}" for i in range(4096)]
            db.executemany(org_roster._INSERT,((actor,"coordinator","studio","staff",
                f"Unrelated lease worker {i}","Reviewer","Global","","",self.p.now) for i,actor in enumerate(actors)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,identity,public_key,reference,
                invite_hash,expires,placed) VALUES(%s,'placed',%s,%s,%s,%s,'fixture',%s,%s)""",
                ((self.p.batch,actor,f"{i+10000:064x}",f"{i+20000:064x}",f"{i+30000:032x}",
                  self.p.now+3600,self.p.now) for i,actor in enumerate(actors)))
            db.execute("ANALYZE org_members,org_arrivals")
        dense=[stamp("dense-"+name,client,event) for name,client in (("author",self.bob),("holder",self.dan))]
        for before,after in zip(small,dense):
            self.assertEqual((before[0],before[3]),(after[0],after[3]))
            self.assertTrue(before[1])
            self.assertEqual(len(before[1]),len(after[1]))
            self.assertEqual(before[1],after[1])
            self.assertTrue(all(r[0] is not None and set(r[0])==lineage and r[1]==len(lineage) for r in after[1]))
            self.assertLessEqual(after[2],2*before[2]+128)
        self.p.now+=5
        self.assertEqual(agent_messages.event_stamps(self.dan.agent,self.p.exchange,[event]),small[1][0])
        replacement,new_lease,dense_callback,dense_work=claim("dense")
        self.assertNotEqual(replacement,event)
        self.assertNotEqual(new_lease["lease"],lease["lease"])
        self.assertTrue(small_callback)
        self.assertEqual(len(dense_callback),len(small_callback))
        self.assertEqual(small_callback,dense_callback)
        self.assertTrue(all(r[0] is not None and set(r[0])==lineage and r[1]==len(lineage) for r in dense_callback))
        self.assertLessEqual(dense_work,2*small_work+128)
        for client in (self.bob,self.dan):
            stamps=agent_messages.event_stamps(client.agent,self.p.exchange,[event,replacement])
            self.assertEqual(set(stamps),{replacement})
        for client in (self.ada,self.cam,self.aster):
            self.assertEqual(agent_messages.event_stamps(client.agent,self.p.exchange,[event,replacement]),{})
        with self.p.db() as db:
            db.execute("UPDATE org_members SET role='Changed lease holder' WHERE id=%s",(dan,))
        for client in (self.bob,self.dan):
            self.assertEqual(agent_messages.event_stamps(client.agent,self.p.exchange,[replacement]),{})

    def test_exact_lease_replay_reuses_only_current_endpoint_pair(self):
        from studio import agent_messages, org_coord_events as coord
        from tests.native_signed_checks import measured, assert_read_only

        clients={"bob":self.bob,"dan":self.dan,"cam":self.cam,"ada":self.ada,"aster":self.aster}
        ids={name:client.sync()["actor"] for name,client in clients.items()}
        pairs=[("bob","dan")]*12+[("bob","cam"),("bob","dan"),("ada","dan"),("bob","dan")]
        events=[]
        for i,(author,holder) in enumerate(pairs):
            key=self.post(clients[author],dict(need(exclusive=True),title=f"Current lease source {i}"))
            worker=clients[holder]
            worker.claim(key,grant=worker.sync()["grant"],operation=f"lease-source-{i}",seconds=300)
            with self.p.db() as db:
                row=db.execute("""SELECT event FROM org_coord_events
                    WHERE payload::jsonb->>'type'='work.lease' AND payload::jsonb->>'object'=%s
                    ORDER BY event DESC LIMIT 1""",(f"work:{key}",)).fetchone()
            self.assertIsNotNone(row)
            events.append(row[0])
        self.assertEqual(len(set(events)),len(pairs))
        with self.p.db() as db:
            def lineage(a,b):
                return set(org_roster.active_lineages(db,{ids[a],ids[b]}))
            same=lineage("bob","dan")
            other_holder=lineage("bob","cam")
            other_author=lineage("ada","dan")
        self.assertNotEqual(same,other_holder)
        self.assertNotEqual(same,other_author)
        expected={"bob":[same,other_holder,same],"dan":[same,other_author,same],
                  "cam":[other_holder],"ada":[other_author],"aster":[]}
        items,roster=coord.items,org_peer_access._roster_projection

        def sample(label,name,keys,wanted,paths=None):
            recorded=[]
            def observe(db,now,applicant,after,limit,*,scope,ids=None):
                work,sql,rows=[],[],[]
                def project(db,actors=None):
                    value=roster(db,actors)
                    rows.append((None if actors is None else set(actors),len(value[0])))
                    return value
                with measured(db,work=work,sql=sql),patch.object(org_peer_access,"_roster_projection",side_effect=project):
                    value=list(items(db,now,applicant,after,limit,scope=scope,ids=ids))
                assert_read_only(sql)
                recorded.append((value,rows,sum(work)))
                return value
            with patch.object(coord,"items",side_effect=observe):
                stamps=agent_messages.event_stamps(clients[name].agent,self.p.exchange,keys)
            self.assertEqual(set(stamps),wanted)
            self.assertEqual(len(recorded),1)
            value,rows,work=recorded[0]
            self.assertEqual({e["id"] for e in value},wanted)
            if paths is not None:
                self.assertEqual(rows,[(path,len(path)) for path in paths])
            print("COORD_LEASE_REPLAY_SCOPE",label,name,len(value),rows,work,flush=True)
            return stamps,value,work

        same_events=events[:12]
        varied=events[11:]
        wanted={name:{key for key,pair in zip(varied,pairs[11:]) if name in pair} for name in clients}
        def controls(label):
            repeated=[sample(label+"-same",name,same_events,set(same_events),[same])
                      for name in ("bob","dan")]
            different=[sample(label+"-varied",name,varied,wanted[name],expected[name]) for name in clients]
            return repeated+different

        small=controls("small")
        with self.p.db() as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            actors=[f"unrelated-replay-{i:05d}" for i in range(4096)]
            db.executemany(org_roster._INSERT,((actor,"coordinator","studio","staff",
                f"Unrelated replay worker {i}","Reviewer","Global","","",self.p.now) for i,actor in enumerate(actors)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,identity,public_key,reference,
                invite_hash,expires,placed) VALUES(%s,'placed',%s,%s,%s,%s,'fixture',%s,%s)""",
                ((self.p.batch,actor,f"{i+10000:064x}",f"{i+20000:064x}",f"{i+30000:032x}",
                  self.p.now+3600,self.p.now) for i,actor in enumerate(actors)))
            db.execute("ANALYZE org_members,org_arrivals")
        dense=controls("dense")
        for before,after in zip(small,dense):
            self.assertEqual(before[:2],after[:2])
            self.assertLessEqual(after[2],2*before[2]+128)
        with self.p.db() as db:
            db.execute("UPDATE org_members SET role='Changed current author' WHERE id=%s",(ids["bob"],))
        for name in clients:
            remaining={events[14]} if name in ("ada","dan") else set()
            result=sample("changed-author",name,varied,remaining)
            if remaining:
                self.assertEqual(result[0][events[14]],small[2+list(clients).index(name)][0][events[14]])

    def test_reservation_limits_expire_and_cannot_be_reused(self):
        self.key = self.post(self.bob,need(exclusive=True))
        self.act(self.ada,"offer",self.dan)
        self.assertRaises(ValueError,self.act,self.dan,"accept")
        grant = self.dan.sync()["grant"]
        old = self.dan.claim(self.key,grant=grant,operation="first",seconds=5)
        self.assertEqual(records(self.bob.sync())[self.key]["claimant_name"],"Dan")
        self.act(self.dan,"accept")
        self.assertRaises(ValueError,self.act,self.bob,"volunteer")
        stale = self.request(self.dan,"submit")
        self.p.now += 5
        self.assertNotIn("submit",self.view(self.dan)["offers"])
        self.dan.claim(self.key,grant=grant,operation="second")
        self.assertRaises(ValueError,self.dan.task,**stale)
        self.assertNotIn(old["lease"],encode(self.history(self.ada)))
        self.assertNotIn("accept",self.view(self.dan)["offers"])
        self.act(self.dan,"volunteer")
        self.act(self.dan,"submit")
        self.act(self.ada,"approve",self.dan)

    def test_close_preserves_valid_reserved_work_without_renewing_authority(self):
        self.key = self.post(self.bob,need(exclusive=True))
        self.act(self.ada,"offer",self.dan)
        self.dan.claim(self.key,grant=self.dan.sync()["grant"],operation="reserve",seconds=5)
        self.act(self.dan,"accept")
        self.act(self.dan,"update")
        outcome = self.act(self.dan,"submit")
        approved = self.act(self.ada,"approve",self.dan)
        self.bob.close(self.key,grant=self.bob.sync()["grant"],operation="complete")
        self.p.now += 10
        after = self.history(Client(Agent(self.dan.agent.path),self.p.exchange))
        task = after["task"]
        self.assertEqual((task["state"],task["stamp"],task["offers"]),("closed","",{}))
        final, = task["commitments"]
        self.assertEqual((final["state"],final["submission"],final["review_id"]),
                         ("approved",outcome["id"],approved["id"]))
        self.assertEqual([e["step"] for e in after["events"]],["approve","submit","update","accept","offer"])
        self.assertRaises(ValueError,self.act,self.ada,"changes",self.dan)
        with self.p.db() as db:
            db.execute("UPDATE org_members SET role='Different duties' WHERE name='Bob'")
        self.assertEqual(self.view(self.dan)["state"],"held")
        self.assertFalse(self.view(self.dan)["commitments"])

    def test_closed_review_never_outlives_withdrawn_output(self):
        self.key = self.post(self.bob,need(exclusive=True))
        grant = self.dan.sync()["grant"]
        lease = self.dan.claim(self.key,grant=grant,operation="reserve")["lease"]
        self.act(self.dan,"volunteer")
        self.act(self.dan,"update")
        output = self.post(self.dan,recipe(self.key,lease=lease))
        judgment = self.act(self.ada,"approve",self.dan)
        self.bob.close(self.key,grant=self.bob.sync()["grant"],operation="complete")
        self.assertEqual(self.worker(self.dan)["review_id"],judgment["id"])
        self.dan.withdraw(output,grant=grant,operation="withdraw")
        self.assertFalse(self.view(self.dan)["commitments"])
        self.assertEqual(self.history(self.dan)["events"][0]["id"],judgment["id"])

    def test_close_cannot_revive_expired_unfinished_work(self):
        self.key = self.post(self.bob,need(exclusive=True))
        self.dan.claim(self.key,grant=self.dan.sync()["grant"],operation="reserve",seconds=5)
        self.act(self.dan,"volunteer")
        self.act(self.dan,"update")
        self.p.now += 5
        self.assertFalse(self.view(self.dan)["commitments"])
        self.bob.close(self.key,grant=self.bob.sync()["grant"],operation="finished")
        history = self.history(self.dan)
        self.assertFalse(history["task"]["commitments"])
        self.assertEqual([e["step"] for e in history["events"]],["update","volunteer"])

    def test_private_audience_excludes_other_team_and_reader_after_move(self):
        self.key = self.post(self.bob,need(audience="team"))
        self.act(self.ada,"offer",self.bob,body="Private branch details")
        self.assertNotIn("Private branch details",encode(self.dan.sync()))
        self.assertRaises(ValueError,self.history,self.dan)
        self.assertRaises(ValueError,self.act,self.ada,"offer",self.dan)
        with self.p.db() as db:
            db.execute("UPDATE org_members SET role='Reassigned' WHERE name='Ada'")
        self.assertNotIn(self.key,records(self.ada.sync()))
        self.assertRaises(ValueError,self.history,self.bob)

    def test_supervisor_can_curate_descendant_work_without_entering_the_team(self):
        self.key = self.post(self.bob,need(audience="team"))
        output = self.post(self.ada,recipe(self.key))
        private = self.post(self.bob,dict(kind="record",target=self.key,title="Note",body="Private note"))
        check = self.post(self.bob,dict(evidence(output,"fail","test"),body="Private result"))
        page = self.aster.sync()
        rows = records(page)
        self.assertTrue(rows[self.key]["oversight"])
        self.assertTrue(rows[output]["oversight"])
        self.assertTrue(rows[output]["contested"])
        self.assertNotIn(private,rows)
        self.assertNotIn(check,rows)
        self.assertNotIn("Private",encode(page))
        self.assertRaises(ValueError,self.aster.fetch,output,grant=page["grant"])
        self.assertRaises(ValueError,self.post,self.aster,recipe(self.key))
        self.assertRaises(ValueError,self.act,self.aster,"volunteer")
        self.assertRaises(ValueError,self.act,self.aster,"approve",self.ada)
        self.assertRaises(ValueError,self.act,self.aster,"offer",self.cam)
        self.act(self.aster,"changes",self.ada)
        self.assertEqual(self.worker(self.ada)["state"],"changes")
        self.act(self.aster,"offer",self.bob)
        self.assertEqual(self.worker(self.bob)["state"],"offered")
        self.assertNotIn(self.key,records(self.cam.sync()))
        self.key = self.post(self.bob,need(audience="team",exclusive=True))
        self.assertRaises(ValueError,self.aster.claim,self.key,grant=page["grant"],operation="outside")

    def test_seat_changes_invalidate_offers_and_reviews_even_after_return(self):
        decision = self.request(self.ada,"offer",self.dan)
        with self.p.db() as db:
            for role in ("Editor","Writer"):
                db.execute("UPDATE org_members SET role=%s WHERE name='Dan'",(role,))
        self.assertRaises(ValueError,self.ada.task,**decision)
        self.post(self.dan,recipe(self.key))
        self.act(self.cam,"approve",self.dan)
        with self.p.db() as db:
            db.execute("UPDATE org_members SET role='New role' WHERE name='Cam'")
        self.assertFalse(self.view(self.ada)["commitments"])
        self.assertRaises(ValueError,self.act,self.ada,"approve",self.dan)

    def test_pending_transfer_ends_when_sender_finishes_or_restarts_work(self):
        self.act(self.dan,"volunteer")
        self.act(self.dan,"transfer",self.ada)
        self.act(self.dan,"decline")
        self.act(self.dan,"volunteer")
        self.assertRaises(ValueError,self.act,self.ada,"accept")
        self.act(self.dan,"transfer",self.ada)
        self.post(self.dan,recipe(self.key))
        self.assertRaises(ValueError,self.act,self.ada,"accept")

    def test_after_accepted_handoff_departure_requires_new_consent(self):
        self.key = self.post(self.ada,need())
        self.act(self.dan,"volunteer")
        stale = self.request(self.dan,"submit")
        self.act(self.dan,"transfer",self.bob)
        self.act(self.bob,"accept",body="I can take the morning shift.")
        self.assertEqual(self.worker(self.dan)["state"],"transferred")
        agent_arrival.call(self.bob.agent,"leave",{},self.p.exchange)
        cold = Client(Agent(self.dan.agent.path),self.p.exchange)
        self.assertEqual(self.worker(cold)["state"],"transferred")
        self.assertNotIn("morning shift",encode(self.view(cold)))
        self.assertFalse({"submit","update","transfer"}.intersection(self.view(cold)["offers"]))
        self.assertRaises(ValueError,cold.task,**stale)
        self.assertRaises(ValueError,self.act,cold,"submit")
        fresh = self.act(cold,"volunteer")
        self.assertEqual(self.worker(cold)["volunteer_id"],fresh["id"])
        self.act(cold,"submit")

    def test_unanswered_departure_keeps_sender_and_accepted_departure_keeps_recipient(self):
        self.key = self.post(self.aster,need())
        self.act(self.dan,"volunteer")
        self.act(self.dan,"transfer",self.bob)
        agent_arrival.call(self.bob.agent,"leave",{},self.p.exchange)
        self.act(self.dan,"update")
        self.act(self.dan,"transfer",self.ada)
        self.act(self.ada,"accept")
        agent_arrival.call(self.dan.agent,"leave",{},self.p.exchange)
        self.assertEqual(self.worker(self.ada)["state"],"working")
        self.act(self.ada,"submit")

    def test_recipient_move_after_approval_does_not_restore_requested_changes(self):
        self.key = self.post(self.aster,need())
        self.act(self.dan,"volunteer")
        self.act(self.dan,"submit")
        self.act(self.aster,"changes",self.dan)
        self.act(self.dan,"transfer",self.ada)
        self.act(self.ada,"accept")
        self.act(self.ada,"submit")
        self.act(self.aster,"approve",self.ada)
        prior = self.history(self.aster)["events"]
        with self.p.db() as db:
            for role in ("Updated role","Build lead"):
                db.execute("UPDATE org_members SET role=%s WHERE name='Ada'",(role,))
        after = self.history(self.aster)
        self.assertEqual(prior,after["events"])
        self.assertEqual(after["task"]["state"],"open")
        sender, = after["task"]["commitments"]
        self.assertEqual((sender["name"],sender["state"]),("Dan","transferred"))
        self.assertNotIn("review_id",sender)

    def test_middle_recipient_move_does_not_create_a_second_owner_assignee(self):
        self.key = self.post(self.aster,need())
        self.act(self.dan,"volunteer")
        self.act(self.dan,"transfer",self.bob)
        self.act(self.bob,"accept")
        self.act(self.bob,"transfer",self.cam)
        self.act(self.cam,"accept")
        expected = self.cam.sync()["actor"]
        with self.p.db() as db:
            db.execute("UPDATE org_members SET role='New duties' WHERE name='Bob'")
        with self.p.db() as db:
            card = org_worklog.View(db,self.p.now,"owner").card(f"peer:{self.key}")
            self.assertEqual(card["assignees"],[expected])
        self.assertEqual(self.worker(self.dan)["state"],"transferred")
        self.act(self.cam,"submit")

    def test_decline_and_later_offer_are_not_transfer_acceptance(self):
        self.act(self.dan,"volunteer")
        self.act(self.dan,"transfer",self.ada)
        self.act(self.dan,"decline")
        self.act(self.dan,"volunteer")
        self.act(self.aster,"offer",self.ada)
        self.act(self.ada,"accept")
        self.assertEqual(self.worker(self.dan)["state"],"working")

    def test_held_author_and_closed_opportunity_reject_new_work(self):
        for action in ("close","withdraw","leave"):
            self.key = self.post(self.bob,need())
            self.act(self.dan,"volunteer")
            old = self.request(self.dan,"update")
            if action=="leave":
                agent_arrival.call(self.bob.agent,"leave",{},self.p.exchange)
            else:
                getattr(self.bob,action)(self.key,grant=self.bob.sync()["grant"],operation=action)
            self.assertFalse(self.view(self.dan)["offers"])
            self.assertRaises(ValueError,self.dan.task,**old)
            self.assertEqual(len(self.history(self.dan)["events"]),1)

    def test_lost_acknowledgment_resume_replay_and_shared_access_fence(self):
        def lost(request):
            self.p.exchange(request)
            raise TimeoutError
        sent = self.request(self.dan,"volunteer")
        self.assertRaises(TimeoutError,Client(self.dan.agent,lost).task,**sent)
        cold = Client(Agent(self.dan.agent.path),self.p.exchange)
        old = self.request(cold,"submit")
        self.p.share(False)
        prior = cold.resume(sent["operation"])
        self.assertEqual(cold.task(**sent),prior)
        self.assertRaises(ValueError,cold.task,**dict(sent,body="Changed"))
        self.assertRaises(ValueError,cold.task,**old)
        self.p.share(True)
        self.assertRaises(ValueError,cold.resume,old["operation"])
        self.assertEqual(len(self.history(cold)["events"]),1)
        self.act(cold,"submit")

    def test_retry_hook_only_after_confirmed_noncommit(self):
        called = []
        def before_retry():
            called.append("check")
            raise ValueError("Review this again.")
        def offline(request):
            raise TimeoutError
        draft = self.request(self.dan,"volunteer")
        self.assertRaises(TimeoutError,Client(self.dan.agent,offline).task,**draft)
        cold = Client(self.dan.agent,self.p.exchange,before_retry=before_retry)
        self.assertRaises(ValueError,cold.resume,draft["operation"])
        self.assertFalse(self.history(self.ada)["events"])
        committed = self.dan.resume(draft["operation"])
        self.assertEqual(cold.resume(draft["operation"]),committed)
        self.assertEqual(called,["check"])

    def test_large_roster_keeps_every_target_and_uses_one_scoped_log_query(self):
        with self.p.db() as db:
            # Synthetic full roster. Every actor has a distinct seat and the
            # maximum number of people in the supported placement policy.
            for n in range(95):
                member = f"member-{n:032x}"
                parent = f"member-{n//16*16:032x}" if n%16 else "coordinator"
                db.execute(org_roster._INSERT,(member,parent,"studio","staff" if n%16 else "manager",
                    "🎨"*58+f"{n:02}","🎨"*100,"Global","Helpful","Art",self.p.now))
            for n in range(15):
                org_peers.Board(org_peer_access.Scope(db,self.p.now,"coordinator")).add(
                    dict(need(),body="🎨"*800,expected="🎨"*300))
        self.act(self.aster,"question")
        self.act(self.aster,"volunteer")
        with self.p.db() as db:
            with trace_statements() as trace:
                board = org_peers.Board(org_peer_access.Scope(db,self.p.now,"coordinator"))
                first = board.page()
            expected = [r["id"] for r in first["records"]]
            self.assertEqual(len(expected),16)
            self.assertFalse(first["before"])
            self.assertEqual(sum("FROM org_peer_task_events" in q or "JOIN org_peer_task_events" in q for q in trace),1)
            self.assertRaises(ValueError,board.page,limit=None)
            self.assertRaises(ValueError,org_peers.owner,db,self.p.now,limit=None)
        pages = list(self.aster.pages())
        self.assertEqual([r["id"] for page in pages for r in page["records"]],expected)
        self.assertFalse(pages[-1]["before"])
        for page in pages:
            self.assertEqual(len(page["people"]),99)
            self.assertLess(len(encode(page).encode()),240000)
            for record in page["records"]:
                self.assertEqual(set(record["task"]["offers"]["offer"]),set(page["people"]))

    def test_signed_write_owner_read_pagination_and_one_log_query(self):
        for pos in range(18):
            request = self.request(self.dan,"update" if pos else "volunteer",body=f"Step {pos}")
            # Repeat the actual signed request at Studio, not only a cached SDK receipt.
            data = dict(action="task",**request)
            first = self.dan._send(data)
            self.assertEqual(self.dan._send(data),first)
        with self.p.db() as db:
            with trace_statements() as statements:
                owner = org_peers.Board(org_peer_access.Scope(db,self.p.now,"owner",owner=True))
                view = org_peer_tasks.history(owner,self.key)
            self.assertFalse(view["task"]["offers"])
            self.assertFalse(view["task"]["stamp"])
            self.assertEqual(view["task"]["last"]["body"],"Step 17")
            self.assertEqual(sum("FROM org_peer_task_events" in q or "JOIN org_peer_task_events" in q for q in statements),1)
        second = self.history(self.dan,view["before"])
        self.assertEqual([e["body"] for e in second["events"]],["Step 1","Step 0"])
        self.assertEqual(second["before"],0)

    def test_only_fetching_validators_get_their_own_current_tool_receipt(self):
        tool = copy_tool()
        tool.pop("tests")
        tool.update(abi=agent_wasm.ABI,runtime="wasmtime=="+agent_wasm.ENGINE)
        ref = self.post(self.dan,dict(recipe(self.key),format="tool",artifact=tool))
        with self.p.db() as db:
            peer_reviews.review(db, self.p.now, ref)
        check = evidence(ref,"pass","local")
        self.post(self.bob,check)
        def receipt(client):
            return client.fetch(ref,grant=client.sync()["grant"])["validation"]
        self.assertEqual(receipt(self.bob),check["receipt"])
        self.assertEqual(receipt(self.dan),"")
        self.assertEqual(receipt(self.ada),"")
        self.assertNotIn(check["receipt"],encode(self.bob.sync()))
        self.post(self.bob,evidence(ref,"stopped","incident"))
        self.assertEqual(receipt(self.bob),"")
