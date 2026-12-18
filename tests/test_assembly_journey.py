"""Synthetic approval through the worker, atomic clean image and signed decisions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event, Lock, local
from types import SimpleNamespace
import sqlite3
import unittest
from unittest.mock import patch

from studio import agent_arrival, cloud_arrival_host as operator, cloud_assembly as assembly
from studio import cloud_provider, cloud_usage, model, org_knowledge, org_runtime, org_store as store, pg_workspace
from studio.agent_postgres import StoreError
from tests.test_cloud_arrival_host import _SQL, ROOT, NOW


class _Blocks(_SQL):
    def execute(self, sql, args=()):
        if "FROM unnest(" in sql:
            return self.db.executemany("INSERT OR REPLACE INTO studio_block VALUES(?,?,?)", zip(*args))
        return super().execute(sql, args)


class _Pool:
    """One committed block store, shared by independent worker instances.

    Only the PostgreSQL connection and SQL dialect are simulated. Workspace
    images, incremental block reads and writes and personal sealing are real.
    """
    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.lock = Lock()
        self.local = local()
        self.db.executescript("""
            CREATE TABLE studio_workspace(id PRIMARY KEY,format,revision,nblocks,digest);
            CREATE TABLE studio_block(ordinal PRIMARY KEY,revision,payload);
            CREATE TABLE studio_media(id PRIMARY KEY,event_id,size,preview);
            CREATE TABLE studio_media_chunk(id,part,data);
            CREATE TABLE agent_snapshots(slot PRIMARY KEY,format,revision,size,seal);
            CREATE TABLE agent_snapshot_blocks(slot,ordinal,revision,payload,PRIMARY KEY(slot,ordinal));
        """)
        with self.connection() as pg:
            self.db.execute("INSERT INTO studio_workspace VALUES(1,?,0,0,'')", (pg_workspace.FORMAT,))
            pg_workspace._persist(pg, b"", pg_workspace._bootstrap(None), 1)

    @contextmanager
    def connection(self):
        if getattr(self.local, "connection", None) is not None:
            yield self.local.connection
            return
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.local.connection = _Blocks(self.db)
            try:
                yield self.local.connection
            finally:
                del self.local.connection


class _Workspace(pg_workspace.Workspace):
    def __init__(self, pool):
        self.pool = pool
        self.record_namespace = "e"*48
        self._cache = None
        self._loading = Lock()


def _chart(packet):
    """Aster's deterministic test double chooses from only the offered people."""
    placements = []
    applicants = sorted(packet["applications"], key=lambda r: r["name"])
    sectors = ("engineering", "community", "developers", "marketing")
    for i, person in enumerate(applicants):
        lead = i % len(sectors)
        choice = dict(application=person["application"], manager="founder", sector=sectors[lead],
                      rank="manager", role="Release manager")
        if i == len(applicants)-1:
            choice.update(rank="defer", sector="", role="", manager="")
        elif i >= len(sectors):
            choice.update(rank="staff", manager=applicants[lead]["application"], role="Release editor")
        placements.append(choice)
    return dict(placements=placements)


class _WorkerExit(BaseException):
    pass


class Journey(unittest.TestCase):
    def setUp(self):
        self.pool = _Pool()
        self.addCleanup(self.pool.db.close)
        self.now, self.revision = NOW, 1
        self.enterContext(patch.object(assembly, "time", SimpleNamespace(time=self.clock)))
        self.requests, self.sent = [], []
        self.before = self.during = None
        self.reply = _chart
        self.service = self.worker()
        with self.workspace(write=True) as db:
            db.execute("UPDATE org_control SET budget=10, goal='Prepare the next release'")
            db.execute("UPDATE org_minds SET outlook='Earlier private outlook' WHERE id='coordinator'")
            self.old = store.event(db, self.now-1, "owner", "message", "Earlier question",
                                   "Earlier private request", peer="coordinator", notify=True)
            org_knowledge.remember(db, sector="studio", member_id="coordinator", kind="note",
                title="Earlier notes", body="Earlier private memory", source="operator", now=self.now-1)
            self.names = {r["name"]:r for r in assembly._people(db)}

    def worker(self):
        return SimpleNamespace(pool=self.pool, config=SimpleNamespace(
            deployment="test-build", model="fixture-model", encryption=ROOT),
            vault=SimpleNamespace(metadata=lambda:dict(configured=True, revision=self.revision)),
            swarm=SimpleNamespace(db_path=_Workspace(self.pool), org_parallelism=8,
                                  org_api_request=self.request, org_shutdown=Event()))

    def clock(self):
        return self.now

    def workspace(self, write=False):
        return store.database(self.service.swarm.db_path, write=write)

    def request(self, operation, name, packet, schema, instructions, *, before_send, **options):
        self.requests.append((operation, name, packet, schema, getattr(self.pool.local, "connection", None)))
        if self.before:
            self.before()
        if not before_send():
            raise model.StepError("No longer authorized.", unspent=True)
        self.sent.append(packet)
        if self.during:
            self.during()
        return self.reply(packet), cloud_usage.Usage((203, 89), dict(cached_tokens=70), cost_micros=17000)

    def status(self):
        return assembly.status(self.service)

    def approve(self):
        view = self.status()
        self.assertTrue(view["preview"], view)
        result = assembly.change(self.service, dict(action="form",preview=view["preview"]), authorize=lambda:True)
        return result["batch"]

    def tick(self, seconds=1):
        self.now += seconds
        assembly.tick(self.service, clock=self.clock)
        return self.status()

    def restart(self):
        self.service = self.worker()

    def rows(self):
        with self.workspace() as db:
            return [dict(r) for r in db.execute("SELECT * FROM org_arrivals ORDER BY id")]

    def charges(self):
        with self.workspace() as db:
            return org_runtime.allowance(db,self.now)

    def record(self):
        with self.workspace() as db:
            return dict(assembly.current(db))

    def old_team_intact(self):
        with self.workspace() as db:
            self.assertEqual(db.execute("SELECT body FROM org_events WHERE id=?", (self.old,)).fetchone()[0],
                             "Earlier private request")
            self.assertEqual(db.execute("SELECT count(*) FROM org_members WHERE active").fetchone()[0],42)
            self.assertFalse(db.execute("SELECT 1 FROM org_arrivals WHERE state='placed'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE title='Team formed'").fetchone())

    def new_message(self):
        with self.workspace(write=True) as db:
            store.event(db,self.now,"owner","message","Hold","Please retain this message.",
                        peer="coordinator",notify=True)

    def test_team_enrolls_then_aster_publishes(self):
        batch = self.approve()
        self.assertFalse(self.rows())
        self.assertFalse(self.requests)
        status = self.tick()
        self.assertEqual(status["state"], "review", status)
        self.assertEqual((status["submitted"],status["pending"]), (42,42))
        self.assertEqual(len(self.sent), 1)
        op, name, packet, schema, transaction = self.requests[0]
        self.assertIsNone(transaction)
        self.assertEqual((op,name), ("organization_turn","fixture-model"))
        self.assertTrue(model._matches(_chart(packet),schema))
        self.assertEqual(packet["objective"],"Prepare the next release")
        self.assertEqual(len(packet["applications"]),41)
        self.assertEqual(packet["leads"][0]["manager"],"founder")
        self.assertEqual(packet["leads"][0]["reports"],0)
        for profile in packet["applications"]:
            self.assertEqual(profile["introduction"],self.names[profile["name"]]["introduction"])
            for key in ("identity","public_key","sponsor","member","manager","rank","evidence"):
                self.assertNotIn(key,profile)
        self.assertNotIn("Earlier private",str(packet))
        original = self.rows()
        self.assertEqual(len({r["identity"] for r in original}),42)
        self.assertEqual(len({r["public_key"] for r in original}),42)
        self.assertTrue(all(r["state"]=="submitted" and not r["member"] for r in original))
        with self.workspace() as db:
            self.assertTrue(db.execute("SELECT 1 FROM org_events WHERE id=?", (self.old,)).fetchone())
        self.restart()
        active = self.tick()
        self.assertEqual(active["state"], "active",active)
        self.assertEqual((active["placed"],active["declined"],active["pending"]),(41,1,0))
        self.restart()
        self.assertEqual(self.tick()["state"],"active")
        self.assertEqual(self.record()["synced"],1)
        self.assertEqual(operator.sync(self.service,batch,clock=self.clock),dict(placed=41,declined=1,missing=0))
        self.assertEqual(len(self.sent),1)
        after = self.rows()
        for was, now in zip(original,after):
            for key in ("id","identity","public_key","sponsor"):
                self.assertEqual(was[key],now[key])
            self.assertNotIn(was["public_key"],str(active))
            self.assertNotIn(was["identity"],str(packet))
            client = operator.agent(self.service,batch,was["sponsor"])
            self.assertEqual(client.identity,was["identity"])
            self.assertEqual(agent_arrival.receipt(client),{k:now[k] for k in ("id","state","member")})
        with self.workspace() as db:
            self.assertFalse(store.settings(db)["enabled"])
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE id<=?", (self.old,)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body LIKE 'Earlier%'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_minds WHERE outlook!=''").fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM org_events WHERE title='Team formed'").fetchone())
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchone())
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            members = {r["id"]:r for r in db.execute("SELECT * FROM org_members WHERE active")}
            by_ref = {p["application"]:self.names[p["name"]]["member"] for p in packet["applications"]}
            by_ref["founder"] = "coordinator"
            for item in _chart(packet)["placements"]:
                person = by_ref[item["application"]]
                if item["rank"] == "defer":
                    self.assertNotIn(person,members)
                    continue
                self.assertEqual(members[person]["parent_id"],by_ref[item["manager"]])
                for field in ("rank","sector","role"):
                    self.assertEqual(members[person][field], item[field])
            self.assertEqual(db.execute("SELECT sum(cost_micros) FROM org_cost_receipts").fetchone()[0],17000)
        self.assertEqual(self.charges()["calls"],1)

    def test_false_and_outdated_approval_leave_no_slots(self):
        command = dict(action="form", preview=self.status()["preview"])
        with self.assertRaises(PermissionError):
            assembly.change(self.service, command, authorize=lambda:False)
        self.new_message()
        with self.assertRaises(store.Conflict):
            assembly.change(self.service, command, authorize=lambda:True)
        self.assertEqual(self.tick()["state"],"new")
        self.assertEqual(self.pool.db.execute("SELECT count(*) FROM agent_snapshots").fetchone()[0],0)
        self.assertFalse(self.requests)

    def test_reply_after_preview_or_while_forming_requires_new_approval(self):
        def answer():
            with self.workspace(write=True) as db:
                return store.event(db,self.now,"coordinator","owner","Private reply","New answer",reply_to=self.old)
        command = dict(action="form", preview=self.status()["preview"])
        answer()
        with self.assertRaises(store.Conflict):
            assembly.change(self.service,command,authorize=lambda:True)
        self.approve()
        self.assertEqual(self.tick()["state"],"review")
        report=answer()
        self.restart()
        self.assertEqual(self.tick()["state"],"held")
        with self.workspace() as db:
            self.assertEqual(db.execute("SELECT body FROM org_events WHERE id=?",(report,)).fetchone()[0],"New answer")
        self.assertEqual(self.charges()["calls"],1)
        self.old_team_intact()

    def test_formation_before_first_start_does_not_enable_routine_work(self):
        with self.workspace(write=True) as db:
            db.execute("UPDATE org_control SET budget=0")
        self.assertEqual(self.status()["cap"],3)
        self.assertEqual(self.tick()["state"],"new")
        self.assertFalse(self.sent)
        self.approve()
        self.assertEqual(self.tick()["state"],"review")
        self.restart()
        self.assertEqual(self.tick()["state"],"active")
        self.assertEqual(self.charges()["calls"],1)
        with self.workspace() as db:
            self.assertEqual(tuple(db.execute("SELECT enabled,budget FROM org_control").fetchone()),(0,0))

    def test_unconfigured_routine_work_does_not_remove_the_formation_limit(self):
        with self.workspace(write=True) as db:
            db.execute("UPDATE org_control SET budget=0")
        self.approve()
        self.reply=lambda packet: dict(placements=[])
        for state in ("enrolling","enrolling","held","held"):
            self.restart()
            self.assertEqual(self.tick()["state"],state)
        self.assertEqual(len(self.sent),3)
        self.assertEqual(self.charges()["calls"],3)
        self.old_team_intact()

    def test_expiry_at_claim(self):
        self.approve()
        self.assertEqual(self.tick(assembly._WINDOW)["state"],"held")
        self.assertFalse(self.requests)
        self.assertFalse(self.rows())
        self.old_team_intact()

    def test_model_change_before_send(self):
        self.approve()
        self.before = lambda: setattr(self,"revision",self.revision+1)
        self.assertEqual(self.tick()["state"],"held")
        self.assertFalse(self.sent)
        self.assertEqual(self.charges()["calls"],0)
        self.assertEqual(self.record()["attempts"],0)
        self.old_team_intact()

    def test_fresh_message_during_paid_turn(self):
        self.approve()
        self.during = self.new_message
        self.assertEqual(self.tick()["state"],"held")
        self.assertEqual(self.charges()["calls"],1)
        self.restart()
        self.tick()
        self.assertEqual(len(self.sent),1)
        self.old_team_intact()
        with self.workspace() as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM org_events WHERE body='Please retain this message.'").fetchone())

    def test_owner_terms_change_before_publication(self):
        self.approve()
        self.assertEqual(self.tick()["state"],"review")
        with self.workspace(write=True) as db:
            db.execute("UPDATE org_control SET staffing=0,version=version+1")
        self.restart()
        self.assertEqual(self.tick()["state"],"held")
        self.assertEqual(len(self.sent),1)
        self.old_team_intact()

    def test_terminal_refusal_needs_new_confirmation_and_reuses_agents(self):
        def refuse(packet):
            raise model.StepError("Private refusal reason", usage=(42,7), fatal=True)
        batch = self.approve()
        self.reply = refuse
        held = self.tick()
        self.assertEqual(held["state"],"held")
        self.assertNotIn("Private refusal", str(held))
        old = self.rows()
        self.restart()
        self.assertEqual(self.tick(120)["state"],"held")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.approve(),batch)
        self.reply = _chart
        self.assertEqual(self.tick()["state"],"review")
        self.assertEqual(old,self.rows())
        self.assertEqual(self.tick()["state"],"active")
        self.assertEqual(self.charges()["calls"],2)

    def test_rejected_rate_limit_without_usage_is_not_a_lost_reply(self):
        def rate(packet):
            cloud_provider._reply(429,{},b'{"error":{"code":"rate_limit_exceeded"}}',{},12000)
        batch = self.approve()
        self.reply = rate
        held = self.tick()
        self.assertEqual(held["state"],"held")
        self.assertEqual(self.charges()["calls"],1)
        self.assertEqual(self.charges()["awaiting"],1)
        self.restart()
        self.assertEqual(self.tick(120)["state"],"held")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.approve(),batch)

    def test_unknown_send_does_not_reissue(self):
        def lost(packet):
            raise model.StepError("Lost after submission",uncertain=True)
        self.approve()
        self.reply = lost
        self.assertEqual(self.tick()["state"],"held")
        self.restart()
        after = self.tick(3600)
        self.assertEqual((after["state"],after["preview"]), ("held",""))
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.charges()["awaiting"],1)
        self.old_team_intact()

    def test_bad_chart_is_revised_in_place_until_valid(self):
        def incomplete(packet):
            if "revision_request" in packet:
                return _chart(packet)
            return dict(placements=[])
        self.approve()
        self.reply = incomplete
        self.assertEqual(self.tick()["state"],"enrolling")
        prior = self.rows()
        self.old_team_intact()
        self.restart()
        self.assertEqual(self.tick()["state"],"review")
        self.assertEqual(prior,self.rows())
        self.assertEqual(len(self.sent),2)
        self.assertIn("revision_request",self.sent[1])
        self.assertEqual(self.tick()["state"],"active")
        self.assertEqual(self.charges()["calls"],2)

    def test_repeated_bad_chart_stops_at_owner_limit(self):
        with self.workspace(write=True) as db:
            db.execute("UPDATE org_control SET budget=2")
        self.assertEqual(self.status()["cap"],2)
        self.approve()
        self.reply = lambda packet: dict(placements=[])
        self.assertEqual(self.tick()["state"],"enrolling")
        self.assertEqual(self.tick()["state"],"held")
        self.restart()
        self.assertEqual(self.tick(600)["state"],"held")
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.charges()["calls"],2)
        self.old_team_intact()

    def test_worker_exit_before_send_recovers_the_same_applications(self):
        def crash():
            raise _WorkerExit()
        self.approve()
        self.before = crash
        with self.assertRaises(_WorkerExit):
            self.tick()
        self.assertFalse(self.sent)
        prior = self.rows()
        self.restart()
        self.before = None
        self.assertEqual(self.tick(org_runtime.LEASE+1)["state"],"review")
        self.assertEqual(prior,self.rows())
        self.assertEqual(self.charges()["calls"],1)
        self.assertEqual(self.tick()["state"],"active")

    def test_worker_exit_after_send_awaits_original_result(self):
        def crash():
            raise _WorkerExit()
        self.approve()
        self.during = crash
        with self.assertRaises(_WorkerExit):
            self.tick()
        self.restart()
        self.during = None
        self.assertEqual(self.tick(org_runtime.LEASE+1)["state"],"held")
        self.assertEqual(self.tick(3600)["preview"],"")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.charges()["awaiting"],1)
        self.old_team_intact()

    def test_second_worker_overlaps_a_sent_request(self):
        waiting, finish = Event(), Event()
        def block():
            waiting.set()
            finish.wait(timeout=10)
        self.approve()
        self.during = block
        with ThreadPoolExecutor(1) as other:
            job = other.submit(assembly.tick,self.worker(),clock=self.clock)
            try:
                self.assertTrue(waiting.wait(timeout=5))
                self.assertEqual(self.tick()["state"],"planning")
                self.assertEqual(len(self.sent),1)
                self.assertEqual(self.charges()["calls"],1)
            finally:
                finish.set()
            job.result(timeout=5)
        self.assertEqual(self.status()["state"],"review")
        self.assertEqual(self.tick()["state"],"active")
        self.assertEqual(len(self.sent),1)

    def test_failed_publication_is_atomic_and_retries_only_the_chart(self):
        self.republish()

    def test_failed_publication_with_last_call_retries_only_the_chart(self):
        with self.workspace(write=True) as db:
            db.execute("UPDATE org_control SET budget=1")
        self.republish()

    def republish(self):
        self.approve()
        self.assertEqual(self.tick()["state"],"review")
        old = self.rows()
        settled = self.record()
        persist = pg_workspace._persist
        def interrupt(pg, prior, image, *args, **kwargs):
            persist(pg, prior, image, *args, **kwargs)
            if b"Team formed" in image:
                raise OSError("Fail after final block writes and before commit")
        with patch.object(pg_workspace,"_persist",interrupt):
            self.assertEqual(self.tick()["state"],"held")
        self.restart()
        self.old_team_intact()
        self.assertEqual(old,self.rows())
        preview = self.status()
        self.assertTrue(preview["publish_only"])
        self.assertEqual(preview["cap"],0)
        self.approve()
        self.assertEqual(self.status()["state"],"review")
        recovered = self.record()
        for field in ("batch", "plan", "roster", "cap", "attempts", "turn"):
            self.assertEqual(recovered[field],settled[field])
        self.assertEqual(self.tick()["state"],"active")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.charges()["calls"],1)

    def test_changed_key_revision_requires_a_new_chart(self):
        self.approve()
        self.assertEqual(self.tick()["state"],"review")
        self.revision += 1
        self.restart()
        self.fresh_chart()

    def test_changed_model_requires_a_new_chart(self):
        self.approve()
        self.assertEqual(self.tick()["state"],"review")
        self.restart()
        self.service.config.model = "new-fixture-model"
        self.fresh_chart()
        self.assertEqual(self.requests[-1][1],"new-fixture-model")

    def test_new_deployment_cannot_reuse_previous_workers_chart(self):
        self.approve()
        self.assertEqual(self.tick()["state"],"review")
        self.restart()
        self.service.config.deployment = "new-build"
        self.now += assembly._WINDOW
        self.fresh_chart()

    def test_changed_approval_requires_a_new_chart(self):
        self.approve()
        self.assertEqual(self.tick()["state"],"review")
        with self.workspace(write=True) as db:
            db.execute("UPDATE org_control SET goal='Check updated release scope',version=version+1")
        self.restart()
        self.fresh_chart()
        self.assertEqual(self.sent[-1]["objective"],"Check updated release scope")

    def fresh_chart(self):
        held = self.tick()
        self.assertEqual(held["state"],"held")
        self.assertFalse(held.get("publish_only"))
        self.assertGreater(held["cap"],0)
        self.old_team_intact()
        self.assertEqual(len(self.sent),1)
        self.approve()
        self.assertEqual(self.status()["state"],"enrolling")
        self.assertFalse(self.record()["plan"])
        def changed(packet):
            plan = _chart(packet)
            plan["placements"][0]["role"] = "Updated release manager"
            return plan
        self.reply = changed
        self.assertEqual(self.tick()["state"],"review")
        self.assertEqual(self.tick()["state"],"active")
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.charges()["calls"],2)
        with self.workspace() as db:
            self.assertTrue(db.execute("SELECT 1 FROM org_members WHERE active AND role='Updated release manager'").fetchone())

    def test_partial_post_publish_sync_completes_after_restart(self):
        self.approve()
        self.assertEqual(self.tick()["state"],"review")
        self.assertEqual(self.tick()["state"],"active")
        status = agent_arrival.call
        pending = []
        def unavailable(client,*args):
            if not pending:
                pending.append(client.identity)
                raise StoreError("No receipt yet")
            return status(client,*args)
        with patch.object(agent_arrival,"call",unavailable):
            self.assertEqual(self.tick()["state"],"active")
        self.assertEqual(self.record()["synced"],0)
        self.restart()
        with patch.object(agent_arrival,"call",wraps=status) as tracked:
            self.assertEqual(self.tick(61)["state"],"active")
            self.assertEqual([c.args[0].identity for c in tracked.call_args_list],pending)
        self.assertEqual(self.record()["synced"],1)
        self.assertEqual(len(self.sent),1)

    def test_lost_application_reply_recovers_without_new_identity(self):
        join = agent_arrival.join
        def lost(client, invitation, profile, transport):
            def drop(message):
                transport(message)
                raise StoreError("Worker interrupted after the signed submission")
            join(client,invitation,profile,drop)
        batch = self.approve()
        with patch.object(agent_arrival,"join",lost):
            held = self.tick()
        self.assertEqual((held["state"],held["submitted"]),("held",1))
        self.assertFalse(self.requests)
        prior = self.rows()
        self.restart()
        self.assertEqual(self.approve(),batch)
        self.assertEqual(self.tick()["state"],"review")
        self.assertEqual([r["identity"] for r in self.rows()],[r["identity"] for r in prior])
        self.assertEqual(self.tick()["state"],"active")
        self.assertEqual(len(self.sent),1)

    def test_enrollment_takeover_while_old_worker_holds_an_invitation(self):
        join = agent_arrival.join
        waiting, finish = Event(), Event()
        def pause(*args):
            if not waiting.is_set():
                waiting.set()
                finish.wait(timeout=10)
            return join(*args)
        self.approve()
        with patch.object(agent_arrival,"join",pause), ThreadPoolExecutor(1) as workers:
            job = workers.submit(assembly.tick,self.worker(),clock=self.clock)
            try:
                self.assertTrue(waiting.wait(timeout=5))
                prior = self.rows()
                self.assertEqual(len(prior),42)
                self.assertFalse(self.sent)
                self.assertEqual(self.tick(301)["state"],"review")
            finally:
                finish.set()
            job.result(timeout=5)
        self.restart()
        active = self.tick()
        self.assertEqual((active["state"],active["submitted"]),("active",42))
        self.assertEqual([r["identity"] for r in self.rows()],[r["identity"] for r in prior])
        self.assertEqual(len(self.sent),1)

    def test_late_usage_after_takeover_preserves_hold_without_another_send(self):
        def expire():
            self.now += org_runtime.LEASE+1
            assembly.tick(self.worker(),clock=self.clock)
        self.approve()
        self.during = expire
        self.assertEqual(self.tick()["state"],"held")
        self.restart()
        self.assertEqual(self.tick(120)["state"],"held")
        self.assertEqual(len(self.sent),1)
        self.old_team_intact()
        with self.workspace() as db:
            turn = db.execute("SELECT status,charged,input_tokens,output_tokens FROM org_turns").fetchone()
            self.assertEqual(tuple(turn),("interrupted",1,203,89))
            self.assertEqual(db.execute("SELECT sum(cost_micros) FROM org_cost_receipts").fetchone()[0],17000)
