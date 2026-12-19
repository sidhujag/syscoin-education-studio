"""The operator stores, signs and retries as N independent personal clients."""
from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, local
from time import perf_counter
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

import studio
from studio import agent_arrival, cloud_arrival_host as host, cloud_personal_slots, org_arrivals, org_pods, org_store
from studio.agent import Agent
from studio.agent_postgres import StoreError


BATCH = "b"*32
ROOT = urlsafe_b64encode(b"w"*32).decode()
NOW = 1_800_000_000
ACTOR = "coordinator"


class _SQL:
    """Translate the two encrypted block tables only. The workspace is SQLite."""
    def __init__(self, db):
        self.db = db

    def transaction(self):
        return nullcontext()

    def cursor(self):
        return nullcontext(self)

    def execute(self, sql, args=()):
        if "to_regclass" in sql:
            return self.db.execute("SELECT 1,1")
        if "s.slot=ANY(%s)" in sql:
            # Model the first-revision fingerprint using the encrypted seal.
            # PostgreSQL tests exercise the complete block fingerprint SQL.
            return [(slot, image) for slot, image in self.db.execute(
                "SELECT slot,CASE WHEN revision=1 THEN hex(seal) END FROM agent_snapshots")
                if slot in args[0]]
        if "pg_advisory_xact_lock" in sql:
            return self.db.execute("SELECT 1")  # already under BEGIN IMMEDIATE
        sql = sql.replace(" FOR UPDATE", "").replace(" FOR SHARE", "").replace("octet_length", "length")
        return self.db.execute(sql.replace("%s", "?"), args)

    def executemany(self, sql, args):
        return self.db.executemany(sql.replace("%s", "?"), args)


class _Fixture:
    def __init__(self, directory):
        self.local = local()
        self.pool = self
        self.record_namespace = "c"*48
        self.team = Path(directory)/"studio"
        self.personal = Path(directory)/"slots"
        org_store.init(self.team, NOW)
        with org_store.database(self.personal, write=True) as db:
            db.execute("CREATE TABLE agent_snapshots(slot PRIMARY KEY,format,revision,size,seal)")
            db.execute("CREATE TABLE agent_snapshot_blocks(slot,ordinal,revision,payload,PRIMARY KEY(slot,ordinal))")

    @contextmanager
    def _checkout(self, path, write):
        if getattr(self.local, "connection", None) is not None:
            raise AssertionError("Nested personal/workspace transactions")
        self.local.connection = True
        try:
            with org_store.database(path, write=write) as db:
                yield db
        finally:
            del self.local.connection

    @contextmanager
    def connection(self):
        with self._checkout(self.personal, True) as db:
            yield _SQL(db)

    def org_database(self, write=False):
        return self._checkout(self.team, write)


def _enrolling(db, batch):
    return db.execute("""SELECT 1 FROM org_assembly a JOIN org_control c ON c.version=a.version
        WHERE a.state='enrolling' AND a.batch=? AND NOT c.enabled""",(batch,)).fetchone() is not None


def _current(db):
    return db.execute("SELECT * FROM org_assembly ORDER BY rowid DESC LIMIT 1").fetchone()


class _Cases(TestCase):
    def setup_team(self, workspace, *, full=False, prepared=False):
        assembly = SimpleNamespace(enrolling=_enrolling, current=_current)
        self.enterContext(patch.object(studio, "cloud_assembly", assembly, create=True))
        self.service = SimpleNamespace(pool=workspace.pool, config=SimpleNamespace(encryption=ROOT, deployment="fixture"),
                                       swarm=SimpleNamespace(db_path=workspace))
        self.workspace = workspace
        with workspace.org_database(write=True) as db:
            if not full:
                db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id!=?",(NOW,ACTOR))
            if prepared:
                org_pods.configure(db, ACTOR, revision=0, voice="ash", recall=3)
                org_store.event(db,NOW,"owner","message","Old subject","Earlier personal message",
                                peer=ACTOR,notify=True)
            self.people = [dict(member=member, name=name, role=role, region=region or "Global",
                                 qualifications="Product review and writing.",
                                 introduction=f"I am {name}. I can review the release checklist.")
                           for member,name,role,region in db.execute(
                               "SELECT id,name,role,region FROM org_members WHERE active ORDER BY id")]
        self.prior = {}
        if prepared:
            preview = cloud_personal_slots.status(self.service)["preview"]
            cloud_personal_slots.change(self.service, {"preview": preview}, authorize=lambda: True)
            for person in self.people:
                actor = person["member"]
                self.prior[actor] = Agent(cloud_personal_slots.slot(self.service,actor)).inspect()["person"]
            self.assertEqual(self.prior[ACTOR]["preferences"],dict(voice="ash",recall=3))
        with workspace.org_database(write=True) as db:
            db.execute("CREATE TABLE org_assembly(batch TEXT PRIMARY KEY,state TEXT,version INTEGER,lease TEXT)")
            db.execute("INSERT INTO org_assembly SELECT ?,'enrolling',version,'first' FROM org_control",(BATCH,))

    def prepare(self, **kwargs):
        return host.prepare(self.service, BATCH, self.people, clock=lambda: NOW, **kwargs)

    def rows(self):
        with self.workspace.org_database() as db:
            return host._rows(db, BATCH)

    def client(self):
        return host.agent(self.service, BATCH, ACTOR)

    def publish(self):
        with self.workspace.org_database(write=True) as db:
            db.execute("UPDATE org_assembly SET state='active'")
            db.execute("UPDATE org_arrivals SET state='placed',member=sponsor")
            db.execute("UPDATE org_arrivals SET state='declined',member='' WHERE sponsor='engineering'")
            org_arrivals.invite(db, NOW, batch=BATCH)  # external application, outside this operator

    def sync(self):
        return host.sync(self.service, BATCH, clock=lambda: NOW)

    def next_approval(self):
        renewed = "d"*32
        with self.workspace.org_database(write=True) as db:
            db.execute("UPDATE org_assembly SET state='held'")
            db.execute("UPDATE org_control SET version=version+1")
            org_store.event(db,NOW+1,"owner","message","A followup","Keep this in mind.",peer=ACTOR)
            db.execute("INSERT INTO org_assembly SELECT ?,'enrolling',version,'second' FROM org_control",(renewed,))
        return renewed

    def recover_renewal(self):
        self.prepare()
        earlier = self.rows()[ACTOR]
        new = self.next_approval()
        with patch.object(agent_arrival,"join",side_effect=AssertionError("Duplicate application")):
            self.assertEqual(host.prepare(self.service,new,self.people,lease="second",clock=lambda: NOW+2),
                             dict(submitted=1,missing=0))
        with self.workspace.org_database() as db:
            current = host._rows(db,new)[ACTOR]
            for key in ("id","identity","public_key","reference","submitted"):
                self.assertEqual(earlier[key],current[key])
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals").fetchone()[0],1)
        self.assertEqual(host.agent(self.service,new,ACTOR).inspect()["person"], self.prior[ACTOR])
        with self.assertRaises(org_store.Conflict):
            self.client()

    def whole_team(self):
        self.assertEqual(len(self.people), 42)
        begin = perf_counter()
        self.assertEqual(self.prepare(lease="first"), dict(submitted=42,missing=0))
        first = perf_counter()
        original = self.rows()
        self.assertEqual(len(original), 42)
        for field in ("identity","public_key","reference"):
            self.assertEqual(len({r[field] for r in original.values()}), 42)
        for person in self.people:
            row = original[person["member"]]
            self.assertEqual((row["introduction"],row["state"],row["member"]),
                             (person["introduction"],"submitted",""))
        self.people.reverse()
        again = perf_counter()
        with patch.object(org_arrivals, "exchange", side_effect=AssertionError("Redundant application")):
            self.assertEqual(self.prepare(), dict(submitted=42,missing=0))
        print(f"42 encrypted agents {type(self.workspace).__name__} ({len(self.prior)} prepared): "
              f"enroll {first-begin:.3f}s, reopen {perf_counter()-again:.3f}s", flush=True)
        self.assertEqual(original, self.rows())
        client = self.client()
        self.assertEqual((client.identity,client.actor), (original[ACTOR]["identity"],ACTOR))
        self.assertTrue(client.inspect()["person"]["paused"])
        for actor, person in self.prior.items():
            snapshot = host.agent(self.service,BATCH,actor).inspect()
            self.assertEqual(snapshot["person"],person)
            self.assertFalse(snapshot["goals"] or snapshot["memories"] or snapshot["selected"])
        self.assertEqual(host.agent(self.service,BATCH,"engineering").inspect()["goals"], [])
        self.publish()
        started = perf_counter()
        self.assertEqual(self.sync(), dict(placed=41, declined=1, missing=0))
        print(f"42 signed status checks: {perf_counter()-started:.3f}s", flush=True)
        with patch.object(org_arrivals, "exchange", side_effect=AssertionError("Already signed")):
            self.assertEqual(self.sync(), dict(placed=41, declined=1, missing=0))
        engineer = host.agent(self.service, BATCH, "engineering")
        self.assertEqual(agent_arrival.receipt(engineer)["state"], "declined")
        self.assertEqual(agent_arrival.receipt(client)["member"], ACTOR)
        self.assertTrue(engineer.inspect()["person"]["paused"])
        self.assertTrue(client.inspect()["person"]["paused"])
        client.resume()
        goal = client.goal("Which color?", text="The color is green.")
        answer = self.client().run(goal=goal,route="local:extractive")
        self.assertEqual((answer["state"],answer["receipt"]["route"]), ("completed","local:extractive"))
        self.assertIn("green",answer["text"])


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Needs disposable loopback PostgreSQL")
class PostgreSQL(_Cases):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, STUDIO_INITIAL_ROSTER="demo"))

    def test_team(self):
        from tests.pg_fixture import pg_pool
        from studio.pg_workspace import Workspace
        self.setup_team(Workspace(self.enterContext(pg_pool()), None), full=True)
        self.whole_team()

    def test_prepared_team(self):
        from tests.pg_fixture import pg_pool
        from studio.pg_workspace import Workspace
        self.setup_team(Workspace(self.enterContext(pg_pool()), None), full=True, prepared=True)
        self.whole_team()
        with self.service.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT count(*) FROM agent_snapshots").fetchone()[0],42)

    def test_rolled_back_handoff_and_new_approval(self):
        from tests.pg_fixture import pg_pool
        from studio.pg_workspace import Workspace
        self.setup_team(Workspace(self.enterContext(pg_pool()), None), prepared=True)
        mark = host._mark
        def interrupt(*args):
            mark(*args)
            raise OSError("No claim")
        with patch.object(host,"_mark",interrupt), self.assertRaises(OSError):
            self.prepare()
        self.recover_renewal()

    def test_already_used(self):
        from tests.pg_fixture import pg_pool
        from studio.pg_workspace import Workspace
        self.setup_team(Workspace(self.enterContext(pg_pool()), None), prepared=True)
        old = Agent(cloud_personal_slots.slot(self.service,ACTOR))
        old.resume()
        old.pause()
        with self.assertRaises(org_store.Conflict):
            self.prepare()
        self.assertFalse(self.rows())
        self.assertFalse(agent_arrival.public_key(old,create=False))


class Operator(_Cases):
    def setUp(self):
        self.setup_team(_Fixture(self.enterContext(TemporaryDirectory())), full=self._testMethodName=="test_team")

    def test_team(self):
        self.whole_team()

    def test_fresh_private_slot(self):
        old = Agent.create(cloud_personal_slots.slot(self.service, ACTOR), "Old", actor=ACTOR)
        old.goal("Earlier request", text="Previous release notes.")
        self.prepare()
        client = self.client()
        self.assertNotEqual(client.identity, old.identity)
        self.assertEqual(client.inspect()["goals"], [])
        self.assertEqual(len(old.inspect()["goals"]), 1)
        with client.store() as db:
            key = db.execute("SELECT signer FROM arrival_link").fetchone()[0]
        with self.workspace.org_database() as db:
            self.assertNotIn(key,db.serialize())
        with org_store.database(self.workspace.personal) as db:
            for payload, in db.execute("SELECT payload FROM agent_snapshot_blocks"):
                for private in (key,client.identity.encode(),b"SQLite format"):
                    self.assertNotIn(private,payload)
        self.service.config.encryption = urlsafe_b64encode(b"a"*32).decode()
        with self.assertRaises(StoreError):
            self.prepare()
        self.service.config.encryption = ROOT
        self.assertEqual(self.client().identity,client.identity)

    def test_unmarked_prior_slot(self):
        existing = Agent.create(host._slot(self.service,BATCH,ACTOR), "Do not replace", actor=ACTOR)
        with self.assertRaises(org_store.Conflict):
            self.prepare()
        self.assertEqual(self.rows(), {})
        self.assertEqual(Agent(existing.path).identity, existing.identity)

    def test_interruption_after_creation(self):
        create = host._create
        def interrupt(*args):
            create(*args)
            raise OSError("Lost create reply")
        with patch.object(host,"_create",interrupt), self.assertRaises(OSError):
            self.prepare()
        before = self.client()
        self.assertEqual(self.rows(), {})
        self.assertEqual(self.prepare(), dict(submitted=1,missing=0))
        self.assertEqual(before.identity,self.client().identity)

    def test_interruption_before_join(self):
        with patch.object(agent_arrival,"join",side_effect=OSError), self.assertRaises(OSError):
            self.prepare()
        old = self.rows()[ACTOR]
        self.assertEqual(old["state"],"invited")
        self.prepare()
        new = self.rows()[ACTOR]
        for key in ("id","identity","public_key","reference"):
            self.assertEqual(old[key],new[key])
        self.assertNotEqual(old["invite_hash"],new["invite_hash"])

    def test_new_lease_after_personal_commit(self):
        create = host._create
        def takeover(*args):
            create(*args)
            with self.workspace.org_database(write=True) as db:
                db.execute("UPDATE org_assembly SET lease='second'")
        with patch.object(host,"_create",takeover), self.assertRaises(org_store.Conflict):
            self.prepare(lease="first")
        before = self.client()
        self.assertFalse(self.rows())
        self.assertEqual(self.prepare(lease="second"),dict(submitted=1,missing=0))
        self.assertEqual(before.identity,self.client().identity)

    def test_new_lease_before_submission(self):
        join = agent_arrival.join
        def takeover(*args):
            with self.workspace.org_database(write=True) as db:
                db.execute("UPDATE org_assembly SET lease='second'")
            return join(*args)
        with patch.object(agent_arrival,"join",takeover), self.assertRaises(org_store.Conflict):
            self.prepare(lease="first")
        self.assertEqual(self.rows()[ACTOR]["state"],"invited")
        self.assertEqual(self.prepare(lease="second"),dict(submitted=1,missing=0))

    def test_new_serial_while_recording_verified_receipt(self):
        join = agent_arrival.join
        def delayed(client, invitation, profile, transport):
            def recover(message):
                response = transport(message)
                # A second worker signs its check and stops before dispatch.
                agent_arrival._request(client, "status", {}, "")
                return response
            return join(client,invitation,profile,recover)
        with patch.object(agent_arrival,"join",delayed), patch.object(
                org_arrivals,"exchange",wraps=org_arrivals.exchange) as exchange:
            self.assertEqual(self.prepare(),dict(submitted=1,missing=0))
            self.assertEqual([c.args[2]["action"] for c in exchange.call_args_list],["join","status"])
        self.assertEqual(agent_arrival.receipt(self.client())["state"],"submitted")

    def test_lost_reply_uses_status(self):
        join = agent_arrival.join
        def interrupted(client, invitation, profile, transport):
            def lost(message):
                transport(message)
                raise OSError("No acknowledgement")
            join(client,invitation,profile,lost)
        with patch.object(agent_arrival,"join",interrupted), self.assertRaises(OSError):
            self.prepare()
        old = self.rows()
        self.assertEqual(old[ACTOR]["state"], "submitted")
        self.assertIsNone(agent_arrival.receipt(self.client()))
        with patch.object(agent_arrival,"call",wraps=agent_arrival.call) as call:
            self.assertEqual(self.prepare(), dict(submitted=1,missing=0))
            self.assertEqual([c.args[1] for c in call.call_args_list], ["status"])
        self.assertEqual(old,self.rows())
        self.assertEqual(agent_arrival.receipt(self.client())["id"], old[ACTOR]["id"])

    def test_missing_key(self):
        self.prepare()
        with self.client().store(write=True) as db:
            db.execute("DELETE FROM arrival_link")
        with self.assertRaises(org_store.Conflict):
            self.prepare()
        with self.assertRaises(org_store.Conflict):
            self.client()

    def test_no_pending_approval(self):
        for col in ("enabled=1", "enabled=0,version=version+1"):
            with self.workspace.org_database(write=True) as db:
                db.execute("UPDATE org_control SET "+col)
            with self.assertRaises(org_store.Conflict):
                self.prepare()
        with self.assertRaises(FileNotFoundError):
            self.client()

    def test_commit_guard(self):
        exchange = org_arrivals.exchange
        def cancel(db,*args):
            result = exchange(db,*args)
            db.execute("UPDATE org_assembly SET state='cancelled'")
            return result
        with patch.object(org_arrivals,"exchange",cancel), self.assertRaises(org_store.Conflict):
            self.prepare()
        self.assertEqual(self.rows()[ACTOR]["state"], "invited")
        self.prepare()

    def test_no_nested_transactions(self):
        with self.workspace.org_database():
            with self.assertRaises(org_store.Conflict):
                self.prepare()
            with self.assertRaises(org_store.Conflict):
                self.client()

    def test_sync_authenticates_actual_decision(self):
        self.prepare()
        with self.assertRaises(org_store.Conflict):
            self.sync()
        self.publish()
        with self.workspace.org_database(write=True) as db:
            db.execute("UPDATE org_members SET active=1,retired_at=NULL WHERE id='engineering'")
            db.execute("UPDATE org_arrivals SET member='engineering' WHERE sponsor=?", (ACTOR,))
        exchange = org_arrivals.exchange
        def corrupt(*args):
            return dict(exchange(*args), member=ACTOR)
        with patch.object(org_arrivals,"exchange",corrupt):
            self.assertEqual(self.sync(),dict(placed=0,declined=0,missing=1))
        self.assertEqual(agent_arrival.receipt(self.client())["state"],"submitted")
        self.assertEqual(self.sync(),dict(placed=1,declined=0,missing=0))
        self.assertEqual(agent_arrival.receipt(self.client())["member"],"engineering")
        with self.workspace.org_database(write=True) as db:
            db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id='engineering'",(NOW+1,))
        self.assertEqual(self.sync(),dict(placed=0,declined=0,missing=0))
        self.assertEqual(agent_arrival.receipt(self.client())["state"],"left")

    def test_sync_missing_personal_store(self):
        self.prepare()
        self.publish()
        with org_store.database(self.workspace.personal,write=True) as db:
            db.execute("DELETE FROM agent_snapshots")
        with patch.object(org_arrivals,"exchange",side_effect=AssertionError("Missing client")):
            self.assertEqual(self.sync(),dict(placed=0,declined=0,missing=1))
        with self.assertRaises(FileNotFoundError):
            self.client()

    def test_roster_and_profile_immutable(self):
        before = dict(self.people[0])
        for change in (dict(member="engineering"), dict(role="Replacement"),dict(region="Mars")):
            self.people[0] = dict(before, **change)
            with self.assertRaises(org_store.Conflict):
                self.prepare()
        self.people[0] = before
        self.prepare()
        self.people[0] = dict(before, introduction="Different applicant.")
        with self.assertRaises(org_store.Conflict):
            self.prepare()
        self.assertEqual(self.rows()[ACTOR]["introduction"],before["introduction"])

    def test_overlapping_preparation(self):
        ready = Barrier(2, timeout=10)
        submit = host._submit
        def overlap(*args):
            ready.wait()
            return submit(*args)
        with patch.object(host,"_submit",overlap), ThreadPoolExecutor(2) as workers:
            jobs = [workers.submit(self.prepare) for _ in range(2)]
            counts = [job.result()["submitted"] for job in jobs]
        self.assertIn(1, counts)
        self.assertEqual(self.prepare(),dict(submitted=1,missing=0))
        self.assertEqual(self.rows()[ACTOR]["identity"],self.client().identity)
        with self.workspace.org_database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals").fetchone()[0],1)


class Prepared(_Cases):
    def setUp(self):
        from tests.test_assembly_journey import _Pool, _Workspace
        pool = _Pool()
        self.addCleanup(pool.db.close)
        pool.db.execute("CREATE TABLE studio_record_namespace(id PRIMARY KEY,namespace)")
        pool.db.execute("INSERT INTO studio_record_namespace VALUES(1,?)",("e"*48,))
        pool.db.commit()
        self.setup_team(_Workspace(pool), prepared=True)
        self.old = Agent(cloud_personal_slots.slot(self.service,ACTOR))

    def count(self):
        return self.service.pool.db.execute("SELECT count(*) FROM agent_snapshots").fetchone()[0]

    def test_existing_submission_survives_another_approval(self):
        self.recover_renewal()
        self.assertEqual(self.count(),1)

    def test_claimed_personal_key_and_receipt_are_atomic(self):
        mark = host._mark
        def interrupt(*args):
            mark(*args)
            raise OSError("Lost personal write")
        with patch.object(host,"_mark",interrupt), self.assertRaises(OSError):
            self.prepare()
        with self.workspace.org_database() as db:
            self.assertFalse(host._hosts(db))
        self.assertFalse(agent_arrival.public_key(self.old,create=False))
        self.assertEqual(self.old.inspect()["person"],self.prior[ACTOR])
        self.prepare()
        self.assertEqual(self.client().identity,self.old.identity)

    def test_interrupted_after_claim_before_issuing(self):
        with patch.object(host,"_open",side_effect=OSError), self.assertRaises(OSError):
            self.prepare()
        self.assertFalse(self.rows())
        self.assertEqual(self.client().identity,self.old.identity)
        key = agent_arrival.public_key(self.old,create=False)
        self.assertTrue(key)
        new = self.next_approval()
        self.assertEqual(host.prepare(self.service,new,self.people,lease="second"),dict(submitted=1,missing=0))
        self.assertEqual(agent_arrival.public_key(self.old,create=False),key)
        self.assertEqual(self.count(),1)

    def test_interrupted_after_inviting(self):
        with patch.object(agent_arrival,"join",side_effect=OSError), self.assertRaises(OSError):
            self.prepare()
        invitation = self.rows()[ACTOR]
        self.assertEqual(invitation["identity"],self.old.identity)
        new = self.next_approval()
        self.assertEqual(host.prepare(self.service,new,self.people,lease="second"),dict(submitted=1,missing=0))
        with self.workspace.org_database() as db:
            self.assertEqual(host._rows(db,new)[ACTOR]["reference"],invitation["reference"])
        self.assertEqual(self.count(),1)

    def test_mutation_is_not_an_invitation_to_start_over(self):
        self.old.remember("Private memory")
        with self.assertRaises(org_store.Conflict):
            self.prepare()
        self.assertFalse(self.rows())
        self.assertEqual(self.count(),1)
        self.assertFalse(agent_arrival.public_key(self.old,create=False))
        self.assertEqual(self.old.inspect()["memories"][0]["text"],"Private memory")

    def test_resume_then_pause_is_not_pristine(self):
        self.old.resume()
        self.old.pause()
        with self.assertRaises(org_store.Conflict):
            self.prepare()
        self.assertFalse(self.rows())
        self.assertEqual(self.count(),1)

    def test_missing_before_claim_never_recreated(self):
        self.service.pool.db.execute("DELETE FROM agent_snapshots")
        self.service.pool.db.commit()
        with self.assertRaises(org_store.Conflict):
            self.prepare()
        self.assertEqual(self.count(),0)

    def test_personal_work_after_claim_blocks_resubmission(self):
        self.prepare()
        self.old.remember("Personal review")
        new = self.next_approval()
        with self.assertRaises(org_store.Conflict):
            host.prepare(self.service,new,self.people)
        self.assertEqual(self.count(),1)
        self.assertEqual(self.old.inspect()["memories"][0]["text"],"Personal review")

    def test_mixed_team(self):
        with self.workspace.org_database(write=True) as db:
            db.execute("UPDATE org_members SET active=1,retired_at=NULL WHERE id='engineering'")
            role = org_store.member(db,"engineering")
            self.people.append(dict(self.people[0],member="engineering",name=role["name"],
                                    role=role["role"],region=role["region"] or "Global"))
        self.assertEqual(self.prepare(),dict(submitted=2,missing=0))
        self.assertEqual(self.count(),2)
        self.assertEqual(self.client().inspect()["person"],self.prior[ACTOR])
        engineer = host.agent(self.service,BATCH,"engineering")
        self.assertTrue(engineer.inspect()["person"]["paused"])
        self.assertNotEqual(self.old.identity,engineer.identity)
        with self.workspace.org_database() as db:
            self.assertEqual({k:r["prepared"] for k,r in host._hosts(db).items()},{ACTOR:1,"engineering":0})

    def test_simultaneous_claim(self):
        ready = Barrier(2,timeout=10)
        adopt = host._adopt
        def overlap(*args):
            ready.wait()
            return adopt(*args)
        with patch.object(host,"_adopt",overlap), ThreadPoolExecutor(2) as workers:
            jobs = [workers.submit(self.prepare) for _ in range(2)]
            self.assertIn(1,[job.result()["submitted"] for job in jobs])
        self.assertEqual(self.count(),1)
        self.assertEqual(self.client().identity,self.old.identity)
        self.assertEqual(self.rows()[ACTOR]["identity"],self.old.identity)
