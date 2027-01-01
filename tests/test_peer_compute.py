"""A placed outside worker, owner permission and synthetic isolated runner."""
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studio import agent_arrival as wire, cloud_assembly, org_arrivals, org_fleet, org_peer_compute as cpu
from studio import org_shared_work, org_store as store
from tests import seeded_roster
from tests.native_pg_metrics import measure_reads,index_exists,trace_statements


NOW = 1800000000
SLOT = "server-2222222222222222"
IMAGE = "sha256:"+"e"*64
HEALTH = dict(cores=4, load100=100, ram_available_mib=3000, disk_total_mib=20000, disk_free_mib=12000)
PURPOSE = "Compare the public sample counts."
PROGRAM = "print([sum(range(5)),2+2])"


class Applicant:
    def __init__(self, db, now, actor="auxpow"):
        self.actor = actor
        self.key = Ed25519PrivateKey.generate()
        self.identity, self.reference = token_hex(16), token_hex(16)
        self.workspace = wire._public(org_arrivals._signer(db))
        self.serial = 0
        db.execute("""INSERT INTO org_arrivals(batch,identity,public_key,name,state,member,
            reference,invite_hash,expires,placed) VALUES(%s,%s,%s,%s,'placed',%s,%s,'',%s,%s)""",
            (cloud_assembly.current(db)["batch"], self.identity, wire._public(self.key),
             actor, actor, self.reference, now+10000, now))

    def sign(self, **data):
        self.serial += 1
        return wire._signed(self.key, b"request", dict(action="compute", data=data, workspace=self.workspace,
            reference=self.reference, public_key=wire._public(self.key), identity=self.identity, invitation="",
            nonce=token_hex(16), serial=self.serial))

    def call(self, db, now, **data):
        packet = self.sign(**data)
        row = db.execute("SELECT * FROM org_arrivals WHERE reference=%s", (self.reference,)).fetchone()
        return cpu.exchange(db, now, row, packet["data"], org_arrivals._state(db,row), signed=packet)

    def submit(self, db, now, operation="job-1", program=PROGRAM, purpose=PURPOSE):
        token = self.call(db,now,action="status")["grants"][0]["grant"]
        return self.call(db,now,action="submit",grant=token,operation=operation,program=program,purpose=purpose)


def prepare(db, now, actor="auxpow"):
    db.execute("""INSERT INTO org_assembly(batch,state,created,version,roster,build,model,revision,cap)
        VALUES('fixture','active',%s,1,'existing','','',0,0)""",(now,))
    goal=store.settings(db)["goal"]
    if not org_shared_work.access(db)["explicit"]:
        org_shared_work.change(db,now,goal,False,initial=True)
    org_shared_work.change(db,now,goal,True)
    return Applicant(db,now,actor)


def sample(db, now, slot=SLOT, revision=1, image=IMAGE, **metrics):
    org_fleet.sample(db,slot,revision,"Build worker",now,dict(HEALTH,**metrics),jobs=True,offer=True)
    cpu.offer(db,slot,revision,now,image)


def authorize(db, now, slot=SLOT, revision=1, deployment="fixture", actor="auxpow", **options):
    view = cpu.owner(db,now,deployment=deployment)
    seat = next(row for row in view["actors"] if row["actor"]==actor)
    data = dict(action="grant",actor=actor,scope=seat["scope"],slot=slot,revision=revision,
                limit=4,minutes=30,operation="owner-1")
    cpu.decide(db,now,dict(data,**options),deployment=deployment)
    return cpu.owner(db,now,deployment=deployment)


class Queue(TestCase):
    def setUp(self):
        for name in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(name,side_effect=AssertionError("Offline workspace only")))
        self.path = seeded_roster.init(self,NOW)
        with self.write() as db:
            self.member = prepare(db,NOW)
            sample(db,NOW)

    def write(self):
        return store.database(self.path,write=True)

    def grant(self, **options):
        with self.write() as db:
            authorize(db,NOW,**options)
            self.token = self.member.call(db,NOW,action="status")["grants"][0]["grant"]

    def submit(self, db, key="job-1", now=NOW, **options):
        return self.member.call(db,now,**dict(dict(action="submit",grant=self.token,operation=key,
                                               purpose=PURPOSE,program=PROGRAM),**options))

    def claim(self, db, now=NOW):
        return cpu.claim(db,now,SLOT,1,IMAGE,deployment="fixture")

    def start(self, db, task, now=NOW):
        return cpu.preflight(db,now,SLOT,1,task,deployment="fixture")

    def pull(self, db, now=NOW, ident=1):
        return self.member.call(db,now,action="pull",grant=self.token,id=ident)

    def test_exact_cpu_actor_scope_preserves_signed_actions_and_runner_authority(self):
        from studio import org_peer_access
        self.grant(limit=2)
        with self.write() as db:
            expected=self.member.call(db,NOW,action="status")
            original=cpu._View(db,NOW,"fixture")
            actor=self.member.actor
            # Parent managers still contribute the exact seat and grant pin.
            self.assertEqual(set(original.members[actor][2]),{"protocol","engineering","coordinator"})
            with patch.object(org_peer_access,"_roster_projection",wraps=org_peer_access._roster_projection) as roster:
                packet=self.member.sign(action="status")
                reply=org_arrivals.exchange(db,NOW,packet,handler=True,deployment="fixture")
                self.assertEqual(wire._verify(self.member.workspace,b"reply",reply)["result"],expected)
            selected=[c.args[1] if len(c.args)>1 else None for c in roster.call_args_list]
            self.assertEqual(len(selected),1,selected)
            self.assertIsNotNone(selected[0],"Exact signed CPU status opened the full roster")
            self.assertEqual(set(selected[0]),{actor,"protocol","engineering","coordinator"})
            job=self.submit(db)
            task=self.claim(db)
            with patch.object(org_peer_access,"_roster_projection",wraps=org_peer_access._roster_projection) as roster:
                self.assertTrue(cpu.eligible(db,NOW,SLOT,1,task,deployment="fixture"))
            selected=[c.args[1] if len(c.args)>1 else None for c in roster.call_args_list]
            self.assertEqual(len(selected),1,selected)
            self.assertEqual(set(selected[0]),{actor,"protocol","engineering","coordinator"})
            self.assertTrue(self.start(db,task))
            self.assertTrue(cpu.finish(db,NOW+1,SLOT,1,task,"[10,4]"))
            result=self.pull(db,NOW+2,job["id"])
            self.assertEqual(result["output"],"[10,4]")
            self.assertEqual(cpu.inspect(db,NOW+2,job["id"])["request"],result["request"])
            # A current reporting/approval action still needs the full view.
            with patch.object(org_peer_access,"_roster_projection",wraps=org_peer_access._roster_projection) as roster:
                self.assertTrue(cpu.owner(db,NOW+2,deployment="fixture")["actors"])
            self.assertTrue(any(len(c.args)==1 for c in roster.call_args_list))

    def test_exact_cpu_receipt_inspection_measures_unrelated_current_roster(self):
        from studio import org_peer_access, org_coord_events, org_roster
        from tests.native_signed_checks import measured, assert_read_only

        with self.write() as db:
            manager=Applicant(db,NOW,"protocol")
            wrong=Applicant(db,NOW,"marketing")
        self.grant(limit=1)
        with self.write() as db:
            job=self.submit(db)
            task=self.claim(db)
            self.assertTrue(self.start(db,task))
            self.assertTrue(cpu.finish(db,NOW+1,SLOT,1,task,"[10,4]"))
            ident=job["id"]
            roster,placements=org_peer_access._roster_projection,org_coord_events.current_placements

            def signed(who, job_id=ident):
                packet=who.sign(action="inspect",id=job_id)
                return wire._verify(who.workspace,b"reply",org_arrivals.exchange(
                    db,NOW+2,packet,handler=True,deployment="fixture"))["result"]

            def sample(label,read):
                projections,current=[],[]
                def observe_roster(db,actors=None):
                    work,sql=[],[]
                    with measured(db,work=work,sql=sql):
                        result=roster(db,actors)
                    assert_read_only(sql)
                    projections.append((None if actors is None else sorted(actors),len(result[0]),sum(work)))
                    return result
                def observe_placements(db,actors):
                    work,sql=[],[]
                    with measured(db,work=work,sql=sql):
                        result=placements(db,actors)
                    assert_read_only(sql)
                    current.append((len(actors),len(result),sum(work)))
                    return result
                with patch.object(org_peer_access,"_roster_projection",side_effect=observe_roster), patch.object(
                        org_coord_events,"current_placements",side_effect=observe_placements):
                    value=read()
                print("CPU_EXACT_INSPECTION_ROSTER",label,projections,current,flush=True)
                self.assertEqual(value["program"],PROGRAM)
                self.assertEqual(value["output"],"[10,4]")
                self.assertEqual(value["state"],"completed")
                return value,projections,current

            def controls(label):
                owner=sample(label+"-owner",lambda:cpu.inspect(db,NOW+2,ident,deployment="fixture"))
                supervisor=sample(label+"-signed",lambda:signed(manager))
                self.assertEqual(owner[0],supervisor[0])
                with self.assertRaises(store.Conflict):
                    signed(wrong)
                return owner,supervisor

            before=controls("small")
            db.executemany(org_roster._INSERT,((f"other-cpu-{i:05d}","coordinator","studio","staff",
                f"Unrelated CPU worker {i}","Reviewer","Global","","",NOW) for i in range(4096)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,identity,public_key,reference,
                invite_hash,expires,placed) VALUES('fixture','placed',%s,%s,%s,%s,'fixture',%s,%s)""",
                ((f"other-cpu-{i:05d}",f"{i+10000:032x}",f"{i+20000:064x}",
                  f"{i+30000:032x}",NOW+3600,NOW) for i in range(4096)))
            db.execute("ANALYZE org_members,org_arrivals")
            after=controls("dense")
            for small,dense in zip(before,after):
                self.assertEqual(small[0],dense[0])
                self.assertEqual(len(small[1]),len(dense[1]))
                self.assertEqual([(r[0],r[1]) for r in small[1]],[(r[0],r[1]) for r in dense[1]])
                self.assertTrue(all(row[0] is not None and len(row[0])<=4 for row in dense[1]))
                self.assertEqual(set().union(*(set(r[0]) for r in dense[1])),
                                 {"auxpow","protocol","engineering","coordinator"})
                self.assertEqual([r[:2] for r in small[2]],[r[:2] for r in dense[2]])
                self.assertTrue(all(r[0]<=4 and r[1]<=1 for r in dense[2]))
                for sparse,loaded in zip(small[1]+small[2],dense[1]+dense[2]):
                    self.assertLessEqual(loaded[2],2*sparse[2]+128)
            with self.assertRaises(store.Conflict):
                cpu.inspect(db,NOW+2,ident+99999,deployment="fixture")
            with self.assertRaises(store.Conflict):
                signed(manager,ident+99999)
            with self.assertRaises(ValueError):
                signed(manager,0)
            db.execute("UPDATE org_members SET role='Changed role' WHERE id='auxpow'")
            with self.assertRaises(store.Conflict):
                signed(manager)
            stale=cpu.inspect(db,NOW+2,ident,deployment="fixture")
            self.assertEqual(stale["request"],before[0][0]["request"])
            self.assertEqual(stale["output"],"[10,4]")
            self.assertEqual(stale["grant_state"],"stale")

    def test_signed_status_with_other_worker_and_old_receipt(self):
        from studio import org_peer_access
        self.grant()
        with self.write() as db:
            other=Applicant(db,NOW,"spanish-glossary")
            authorize(db,NOW,actor=other.actor,operation="other-permission")
            own={self.member.actor,"protocol","engineering","coordinator"}
            theirs={other.actor,"community-spanish","community","coordinator"}
            def status(now):
                expected=cpu._status(cpu._View(db,now,"fixture"),self.member.actor)
                packet=self.member.sign(action="status")
                with patch.object(org_peer_access,"_roster_projection",wraps=org_peer_access._roster_projection) as reads:
                    reply=org_arrivals.exchange(db,now,packet,handler=True,deployment="fixture")
                result=wire._verify(self.member.workspace,b"reply",reply)["result"]
                self.assertEqual(result,expected)
                self.assertEqual(result["jobs"],[])
                return [set(c.args[1]) if len(c.args)>1 else None for c in reads.call_args_list]

            queued=other.submit(db,NOW,operation="other-job")
            pending=status(NOW)
            task=self.claim(db)
            self.assertEqual(task["job"],queued["id"])
            claimed=status(NOW)
            self.assertTrue(self.start(db,task))
            running=status(NOW)
            self.assertTrue(cpu.finish(db,NOW+1,SLOT,1,task,"[10,4]"))
            completed=status(NOW+2)
            for state,reads,needed in (("running",running,own),("completed",completed,own),
                                       ("queued",pending,own|theirs),("claimed",claimed,own|theirs)):
                with self.subTest(state=state):
                    self.assertNotIn(None,reads,"A single unsettled job opened every unrelated member")
                    self.assertEqual(set().union(*reads),needed)

    def test_empty_claim_skips_roster_but_still_expires_other_jobs(self):
        with self.write() as db:
            with patch.object(cpu,"_View",wraps=cpu._View) as view, measure_reads() as work:
                self.assertIsNone(self.claim(db))
            self.assertFalse(view.called,"Empty CPU queue opened the current roster")
            self.assertFalse(any("FROM org_members" in sql for sql in work.statements))
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_jobs").fetchone()[0],0)
        self.grant(limit=1)
        with self.write() as db:
            job=self.submit(db)
            # A real signed job for another slot still undergoes the existing
            # global expiry check, without a second independent roster read.
            with patch.object(cpu,"_View",wraps=cpu._View) as view:
                self.assertIsNone(cpu.claim(db,NOW,"server-3333333333333333",1,IMAGE,deployment="fixture"))
            self.assertEqual(view.call_count,1)
            self.assertEqual(cpu.inspect(db,NOW,job["id"])["state"],"queued")
        with self.write() as db:
            # Even when no eligible job remains, its original cancellation
            # receipt must be settled before the fast empty return.
            with patch.object(cpu,"_View",wraps=cpu._View) as view:
                self.assertIsNone(self.claim(db,NOW+1801))
            self.assertFalse(view.called)
            self.assertEqual(cpu.inspect(db,NOW+1801,job["id"])["state"],"cancelled")


    def test_expiry_projects_metadata_but_reseals_exact_signed_program(self):
        from studio import client_peer_numeric
        suffix="\nprint(value)"
        prefix="value=1\n# "
        program=prefix+"n"*(6000-len(prefix)-len(suffix))+suffix
        self.assertEqual(len(program.encode()),6000)
        self.assertEqual(client_peer_numeric.program(program),program)
        self.grant(limit=2,minutes=60)
        with self.write() as db:
            older=self.submit(db,key="expiry-metadata-older",program=program)
            sample(db,NOW+1790)
            current=self.submit(db,key="expiry-metadata-current",now=NOW+1790,program=program)
            previous=cpu.inspect(db,NOW+1790,older["id"])
            unchanged=cpu.inspect(db,NOW+1790,current["id"])
            self.assertEqual(previous["state"],"queued")
            self.assertEqual(unchanged["state"],"queued")
        with self.write() as db:
            sample(db,NOW+1801)
            with trace_statements() as reads:
                cpu.expire(db,NOW+1801)
            cancelled=cpu.inspect(db,NOW+1801,older["id"])
            surviving=cpu.inspect(db,NOW+1801,current["id"])
            self.assertEqual(cancelled["state"],"cancelled")
            self.assertEqual(cancelled["request"],previous["request"])
            self.assertEqual(cancelled["program_sha256"],previous["program_sha256"])
            self.assertNotEqual(cancelled["proof"],previous["proof"])
            self.assertEqual(cancelled["request"]["data"]["program"],program)
            self.assertEqual(surviving,unchanged)
            sweep=[q for q in reads if "WHERE state IN ('queued','claimed')" in q]
            self.assertEqual(len(sweep),1,sweep)
            self.assertEqual(reads.count("SELECT * FROM org_peer_cpu_jobs WHERE id=%s"),1)
            self.assertIn("SELECT id,grant_id,state,deadline,created FROM org_peer_cpu_jobs",sweep[0])

    def test_default_off_explicit_only_and_reporter_cannot_enable_ssh(self):
        with self.write() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_grants").fetchone()[0],0)
            self.assertFalse(cpu.claim(db,NOW,SLOT,1,IMAGE,deployment="fixture"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_grants").fetchone()[0],0)
            self.assertEqual(self.member.call(db,NOW,action="status"),dict(grants=[],jobs=[]))
            self.assertNotIn("enabled",store.settings(db).keys())
            original=tuple(db.execute("SELECT * FROM org_shared_work").fetchone())
            db.execute("DELETE FROM org_shared_work")
            self.assertFalse(cpu.owner(db,NOW)["enabled"])
            self.assertFalse(cpu.offer(db,SLOT,1,NOW,IMAGE))
            db.execute("INSERT INTO org_shared_work VALUES(%s,%s,%s)",original)
            org_shared_work.change(db,NOW,store.settings(db)["goal"],True)
            org_fleet.sample(db,SLOT,1,"Reporter",NOW,HEALTH,offer=True)
            self.assertFalse(cpu.owner(db,NOW)["hosts"][0]["available"])
            with self.assertRaises(store.Conflict):
                authorize(db,NOW)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_grants").fetchone()[0],0)

    def test_approval_exact_current_external_seat_and_slot(self):
        with self.write() as db:
            other = Applicant(db,NOW,"rpc")
            db.execute("UPDATE org_arrivals SET sponsor='hosted' WHERE reference=%s",(other.reference,))
            view = cpu.owner(db,NOW,deployment="fixture")
            actor, = view["actors"]
            self.assertEqual(actor["actor"],"auxpow")
            self.assertEqual((view["cores"],view["cpu_seconds"],view["memory_mib"]),(1,90,512))
            data = dict(action="grant",actor="auxpow",scope=actor["scope"],slot=SLOT,
                        revision=1,limit=1,minutes=10,operation="allow")
            for change in (dict(actor="rpc"),dict(limit=0),dict(limit=9),dict(limit=True),dict(minutes=61),
                           dict(minutes=0),dict(scope="0"*64),dict(slot="other"),dict(revision=2)):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    cpu.decide(db,NOW,dict(data,**change),deployment="fixture")
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_grants").fetchone()[0],0)
            receipt = cpu.decide(db,NOW,data,deployment="fixture")
            initial = cpu.owner(db,NOW,deployment="fixture")
            self.assertEqual(cpu.decide(db,NOW,data,deployment="fixture"),receipt)
            self.assertEqual(cpu.owner(db,NOW,deployment="fixture"),initial)
            with self.assertRaises(store.Conflict):
                cpu.decide(db,NOW,dict(data,minutes=30),deployment="fixture")
            with self.assertRaises(store.Conflict):
                cpu.decide(db,NOW,dict(data,operation="again"),deployment="fixture")
            with self.assertRaises(store.Conflict):
                other.call(db,NOW,action="status")
            self.assertEqual(len(initial["grants"]),1)
            self.assertEqual(initial["grants"][0]["expires"],NOW+600)

    def test_signed_status_seeks_current_grants_on_retained_ledgers(self):
        index = "org_peer_cpu_current_permissions"

        with self.write() as db:
            self.assertTrue(index_exists(db,index))
            view=cpu._View(db,NOW,"fixture")
            name,binding,_,_=view.members[self.member.actor]
            # Preserve old grants, including identical expired index keys.
            # Neither an old receipt nor an expired permission is current.
            db.executemany("""INSERT INTO org_peer_cpu_grants(actor,name,binding,slot,revision,image,
                deployment,created,expires,quota,revoked,revoker,reason)
                VALUES(%s,%s,%s,%s,1,%s,'fixture',%s,%s,1,%s,%s,%s)""",
                ((self.member.actor,name,binding,SLOT,IMAGE,NOW-1_000_000+60*(i//2),
                  NOW-999_940+60*(i//2),0 if i%4<2 else NOW-900_000+60*(i//2),
                  "" if i%4<2 else "owner","" if i%4<2 else "Former permission.")
                 for i in range(12000)))
        self.grant(limit=2)
        with self.write() as db:
            first=self.submit(db)
            second=self.submit(db,key="job-2")
            expected=self.member.call(db,NOW,action="status")
            self.assertEqual([g["grant"] for g in expected["grants"]],[self.token])
            self.assertEqual([j["id"] for j in expected["jobs"]],[second["id"],first["id"]])
        with self.write() as db:
            # The diagnostic drop/rebuild needs a heap without pre-existing
            # HOT chains. A concurrent older XID can otherwise defer the new
            # index despite identical visible grants and a valid index.
            db.execute("CLUSTER org_peer_cpu_grants USING org_peer_cpu_grants_pkey")
            db.execute("ANALYZE org_peer_cpu_grants,org_peer_cpu_jobs")
        def read(indexed):
            with store.database(self.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                self.assertEqual(index_exists(db,index),indexed)
                view=cpu._View(db,NOW,"fixture")
                with measure_reads() as work:
                    result=cpu._status(view,self.member.actor)
                self.assertEqual(result,expected)
                return work.blocks
        indexed=read(True)
        with self.write() as db:
            db.execute("DROP INDEX "+index)
        before=read(False)
        self.assertGreater(before,indexed)
        with self.assertRaisesRegex(RuntimeError,"abort receipt"):
            with self.write() as db:
                self.assertEqual(self.member.call(db,NOW,action="status"),expected)
                self.assertFalse(index_exists(db,index))
                raise RuntimeError("abort receipt")
        # The first sequential pass can count more buffer hits than a repeat.
        # Check the index state and exact status on each side of the abort.
        rolled_back=read(False)
        self.assertGreater(rolled_back,indexed)
        with self.write() as db:
            db.execute(cpu._PERMISSIONS_INDEX)
            packet=self.member.sign(action="status")
            reply=org_arrivals.exchange(db,NOW,packet,handler=True,deployment="fixture")
            self.assertEqual(wire._verify(self.member.workspace,b"reply",reply)["result"],expected)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_grants").fetchone()[0],12001)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_jobs").fetchone()[0],2)
        self.assertLess(read(True),min(before,rolled_back))

    def test_signed_submission_quota_retry_and_public_inspection(self):
        self.grant(limit=1)
        data = dict(action="submit",grant=self.token,operation="job-1",purpose=PURPOSE,program=PROGRAM)
        packet = self.member.sign(**data)
        with self.write() as db:
            result = org_arrivals.exchange(db,NOW,packet,handler=True,deployment="fixture")
            receipt = wire._verify(self.member.workspace,b"reply",result)["result"]
            with self.assertRaises(ValueError):
                org_arrivals.exchange(db,NOW,packet,handler=True,deployment="fixture")
        with self.write() as db:
            # Retry signs a new packet but keeps the original job and evidence.
            fresh = self.member.sign(**data)
            retry = org_arrivals.exchange(db,NOW+1,fresh,handler=True,deployment="fixture")
            self.assertEqual(retry["result"],receipt)
            with self.assertRaises(store.Conflict):
                self.submit(db,program="print(3)")
            with self.assertRaises(store.Conflict):
                self.submit(db,key="job-2")
            job = self.claim(db,NOW+1)
            self.assertTrue(self.start(db,job,NOW+2))
        with self.write() as db:
            self.assertFalse(self.start(db,job,NOW+3))
            self.assertTrue(cpu.finish(db,NOW+4,SLOT,1,job,"[10, 4]"))
            self.assertFalse(cpu.finish(db,NOW+5,SLOT,1,job,"[2]"))
            self.assertIsNone(self.claim(db,NOW+5))
        with self.write() as db:
            from hashlib import sha256
            from studio.agent_store import digest
            result = self.pull(db,NOW+6)
            detail = cpu.inspect(db,NOW+6,1)
            self.assertEqual((detail["request"],result["request"]),(packet,packet))
            self.assertEqual(wire._verify(packet["public_key"],b"request",result["request"])["data"],data)
            proof = wire._verify(self.member.workspace,b"compute",result["proof"])
            self.assertEqual(result["proof"],detail["proof"])
            self.assertEqual((proof["state"],proof["started"],proof["finished"]),("completed",NOW+2,NOW+4))
            self.assertEqual(proof["request_sha256"],digest(packet))
            self.assertEqual(proof["program_sha256"],sha256(PROGRAM.encode()).hexdigest())
            self.assertEqual(proof["output_sha256"],sha256(b"[10,4]").hexdigest())
            self.assertEqual(result["output"],"[10,4]")
            self.assertEqual(cpu.owner(db,NOW+6)["grants"][0]["used"],1)
            self.assertFalse(db.table_exists("org_compute"))
            self.assertFalse(db.table_exists("org_turns"))

    def test_two_signed_operations_compete_for_one_slot_then_reopen_and_replay(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        self.grant(limit=1)
        requests = [self.member.sign(action="submit",grant=self.token,operation=f"job-{i}",
                                     purpose=PURPOSE,program=f"print({i})") for i in (1,2)]
        rendezvous = Barrier(2,timeout=10)

        def send(packet):
            rendezvous.wait()
            try:
                with self.write() as db:
                    return org_arrivals.exchange(db,NOW,packet,handler=True,deployment="fixture")
            except ValueError:  # The other signature or the final remaining job won.
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(send,requests))
        winner, = (i for i,reply in enumerate(replies) if reply)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(cpu.owner(db,NOW)["grants"][0]["used"],1)
            self.assertEqual(cpu.inspect(db,NOW,1)["request"],requests[winner])
            self.assertEqual(len(cpu.overview(db,"protocol",NOW)["jobs"]),1)
        with self.write() as db:
            for index in (winner,1-winner):
                retry = self.member.sign(**requests[index]["data"])
                if index==winner:
                    reply = org_arrivals.exchange(db,NOW+1,retry,handler=True,deployment="fixture")
                    self.assertEqual(reply["result"],replies[winner]["result"])
                else:
                    with self.assertRaises(store.Conflict):
                        org_arrivals.exchange(db,NOW+1,retry,handler=True,deployment="fixture")
            self.assertEqual(self.claim(db,NOW+1)["program"],requests[winner]["data"]["program"])
            self.assertFalse(self.claim(db,NOW+1))

    def test_foreign_goal_audience_and_program_change_are_held(self):
        self.grant()
        with self.write() as db:
            requester = Applicant(db,NOW,"rpc")
            authorize(db,NOW,actor="rpc",operation="owner-2")
            self.submit(db)
            other = requester.call(db,NOW,action="status")
            self.assertEqual(other["jobs"],[])
            with self.assertRaises(store.Conflict):
                requester.call(db,NOW,action="pull",grant=self.token,id=1)
            with self.assertRaises(store.Conflict):
                requester.call(db,NOW,action="pull",grant=other["grants"][0]["grant"],id=1)
            packet = self.member.sign(action="submit",grant=self.token,purpose=PURPOSE,
                                      operation="job-2",program=PROGRAM)
            row = db.execute("SELECT * FROM org_arrivals WHERE member='auxpow'").fetchone()
            for fields in (dict(program="print(9)"),dict(purpose="Different"),dict(grant="f"*64)):
                with self.assertRaises(store.Conflict):
                    cpu.exchange(db,NOW,row,dict(packet["data"],**fields),"placed",signed=packet)
            packet["workspace"] = "f"*64
            with self.assertRaises(ValueError):
                org_arrivals.exchange(db,NOW,packet,handler=True)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_jobs").fetchone()[0],1)

    def test_supervisor_scope_summaries_and_signed_revocation(self):
        self.grant()
        with self.write() as db:
            self.submit(db)
            for actor in ("protocol","engineering","coordinator"):
                summary = cpu.overview(db,actor,NOW)
                self.assertEqual(summary["jobs"][0]["purpose"],PURPOSE)
                self.assertNotIn(PROGRAM,str(summary))
                self.assertNotIn(self.token,str(summary))
                self.assertEqual(cpu.inspect(db,NOW,1,actor=actor)["program"],PROGRAM)
            for wrong in ("rpc","marketing","auxpow"):
                self.assertFalse(cpu.overview(db,wrong,NOW)["jobs"])
                with self.assertRaises(store.Conflict):
                    cpu.inspect(db,NOW,1,actor=wrong)
                with self.assertRaises(store.Conflict):
                    cpu.revoke(db,wrong,NOW,1,"withdraw","Incorrect target.")
            self.assertFalse(cpu.owner(db,NOW)["grants"][0]["revoked"])
            result = cpu.revoke(db,"protocol",NOW+1,1,"withdraw","Use a smaller sample.")
            self.assertEqual(result,cpu.revoke(db,"protocol",NOW+2,1,"withdraw","Use a smaller sample."))
            verified = wire._verify(self.member.workspace,b"compute-revoke",result["proof"])
            self.assertEqual((verified["revoker"],verified["actor"]),("protocol","auxpow"))
            self.assertEqual(cpu.inspect(db,NOW+2,1)["state"],"cancelled")
            self.assertIsNone(self.claim(db,NOW+2))
            with self.assertRaises(store.Conflict):
                self.pull(db,NOW+2)

    def test_summary_projects_preserve_exact_signed_purpose(self):
        self.grant(limit=4)
        purposes=['Review "café" 漢字','Line one\nLine two',
                  'NFD E\u0301, emoji 🧪, quote \\ "','Tab\tvalue']
        with self.write() as db:
            receipts=[self.submit(db,key=f"summary-{i}",now=NOW+i,purpose=purpose)
                      for i,purpose in enumerate(purposes)]
            status=self.member.call(db,NOW+4,action="status")
            self.assertEqual(status["jobs"],list(reversed(receipts)))
            for report in (cpu.owner(db,NOW+4,deployment="fixture"),
                           cpu.overview(db,"protocol",NOW+4,deployment="fixture")):
                self.assertEqual([j["purpose"] for j in report["jobs"]],list(reversed(purposes)))
                self.assertEqual([j["id"] for j in report["jobs"]],
                                 [r["id"] for r in reversed(receipts)])
                for job in report["jobs"]:
                    self.assertFalse({"request","program","proof","output","deadline"} & job.keys())
            self.assertFalse(cpu.overview(db,"marketing",NOW+4,deployment="fixture")["jobs"])
            for receipt,purpose in zip(receipts,purposes):
                detail=cpu.inspect(db,NOW+4,receipt["id"],actor="protocol",deployment="fixture")
                self.assertEqual(detail["request"]["data"]["purpose"],purpose)
                self.assertEqual(detail["program"],PROGRAM)

    def test_supervisor_history_limit_counts_only_current_visible_grants(self):
        with self.write() as db:
            manager = Applicant(db,NOW,"protocol")
            Applicant(db,NOW,"spanish-examples")
        self.grant(limit=1)
        with self.write() as db:
            def signed(**data):
                packet = manager.sign(**data)
                return wire._verify(manager.workspace,b"reply",org_arrivals.exchange(
                    db,NOW+3,packet,handler=True,deployment="fixture"))["result"]
            self.submit(db)
            job = self.claim(db,NOW)
            self.assertTrue(self.start(db,job,NOW+1))
            self.assertTrue(cpu.finish(db,NOW+2,SLOT,1,job,"[10,4]"))
            signed(action="revoke",id=1,operation="done",reason="Completed sample.")
            before = signed(action="overview")
            self.assertEqual([j["id"] for j in before["jobs"]],[1])
            # A different reporting chain can issue and close many permissions
            # without making this manager's own reviewed receipt disappear.
            for i in range(65):
                view=authorize(db,NOW+3,actor="spanish-examples",operation=f"other-{i}",limit=1)
                grant=next(r for r in view["grants"] if r["actor"]=="spanish-examples")
                cpu.decide(db,NOW+3,dict(action="revoke",id=grant["id"],operation=f"close-other-{i}"),
                           deployment="fixture")
            self.assertEqual(signed(action="overview"),before)
            self.assertEqual(signed(action="inspect",id=1)["state"],"completed")
            owner=cpu.owner(db,NOW+3,deployment="fixture")
            self.assertEqual(len(owner["grants"]),64)  # owner's global history unchanged
            self.assertNotIn(1,{g["id"] for g in owner["grants"]})
            db.execute("UPDATE org_members SET role='Changed role' WHERE id='auxpow'")
            self.assertEqual(signed(action="overview"),dict(grants=[],jobs=[]))
            with self.assertRaises(store.Conflict):
                signed(action="inspect",id=1)

    def test_signed_external_supervisor_audits_and_revokes_without_power_to_grant(self):
        with self.write() as db:
            manager = Applicant(db,NOW,"protocol")
            founder = Applicant(db,NOW,"coordinator")
            self.assertIn("coordinator",[r["actor"] for r in cpu.owner(db,NOW)["actors"]])
        self.grant()
        with self.write() as db:
            self.submit(db)
            self.assertTrue(manager.call(db,NOW,action="overview")["jobs"])
            self.assertTrue(founder.call(db,NOW,action="overview")["jobs"])
            self.assertEqual(manager.call(db,NOW,action="inspect",id=1)["program"],PROGRAM)
            with self.assertRaises(ValueError):
                manager.call(db,NOW,action="grant",actor="auxpow",limit=10)
            args = dict(action="revoke",id=1,operation="hold",reason="Lower the load.")
            result = manager.call(db,NOW,**args)
            self.assertEqual(manager.call(db,NOW+1,**args),result)
            self.assertEqual(wire._verify(wire._public(manager.key),b"request",result["request"])["data"],args)
            self.assertIsNone(self.claim(db,NOW+1))

    def test_idle_reading_spikes_claim_and_single_use_send_fence(self):
        self.grant()
        with self.write() as db:
            self.submit(db)
            sample(db,NOW+1,load100=320)
            self.assertIsNone(self.claim(db,NOW+1))
            with self.assertRaises(store.Conflict):
                self.submit(db,"other",NOW+1)
            sample(db,NOW+2)
            for build in ("", "earlier"):
                self.assertFalse(cpu.claim(db,NOW+2,SLOT,1,IMAGE,deployment=build))
            task = self.claim(db,NOW+2)
            self.assertIsNone(self.claim(db,NOW+2))
            self.assertTrue(cpu.eligible(db,NOW+2,SLOT,1,task,deployment="fixture"))
            for changed in (dict(program="print(0)"),dict(image="sha256:"+"a"*64),dict(peer=False)):
                self.assertFalse(self.start(db,dict(task,**changed),NOW+3))
            self.assertFalse(cpu.preflight(db,NOW+3,SLOT,1,task,deployment="old"))
            self.assertFalse(cpu.preflight(db,NOW+3,SLOT,1,task))
            sample(db,NOW+4,ram_available_mib=900)
            self.assertFalse(self.start(db,task,NOW+5))
            self.assertTrue(cpu.cancel(db,NOW+5,SLOT,1,task))
            sample(db,NOW+6)
            self.assertFalse(self.claim(db,NOW+6))
            self.assertEqual(self.pull(db,NOW+6)["state"],"cancelled")
            self.assertFalse(cpu.owner(db,NOW+96)["hosts"][0]["available"])

    def test_manager_move_back_and_shared_reopening_cannot_restore_scope(self):
        self.grant()
        with self.write() as db:
            self.submit(db)
            task = self.claim(db)
            db.execute("UPDATE org_members SET parent_id='engineering-team' WHERE id='auxpow'")
            self.assertFalse(cpu.overview(db,"protocol",NOW)["grants"])
            self.assertFalse(cpu.overview(db,"engineering-team",NOW)["grants"])
            self.assertFalse(self.start(db,task))
            db.execute("UPDATE org_members SET parent_id='protocol' WHERE id='auxpow'")
            self.assertFalse(self.start(db,task))
            self.assertEqual(self.member.call(db,NOW,action="status")["grants"],[])
            self.assertEqual(cpu.inspect(db,NOW,1)["state"],"cancelled")
            authorize(db,NOW,operation="fresh")
            before = self.member.call(db,NOW,action="status")["grants"][0]
            self.assertNotEqual(before["grant"],self.token)
            with self.assertRaises(store.Conflict):
                self.pull(db)
            self.member.submit(db,NOW,"job-2")
            for enabled in (False,True):
                org_shared_work.change(db,NOW,store.settings(db)["goal"],enabled)
            self.assertIsNone(self.claim(db))
            self.assertEqual(cpu.inspect(db,NOW,2)["state"],"cancelled")

    def test_grant_ends_before_pickup_or_between_claim_and_send(self):
        self.grant(minutes=1)
        with self.write() as db:
            self.submit(db)
            self.submit(db,"job-2")
            task = self.claim(db,NOW+55)
            self.assertFalse(self.start(db,task,NOW+60))
            self.assertIsNone(self.claim(db,NOW+60))
            self.assertEqual(cpu.owner(db,NOW+60)["grants"][0]["cancelled"],2)
            self.assertEqual(cpu.owner(db,NOW+60)["grants"][0]["state"],"expired")
            self.assertFalse(self.member.call(db,NOW+60,action="status")["grants"])

    def test_owner_revocation_while_sent_allows_only_original_host_receipt(self):
        self.grant()
        with self.write() as db:
            self.submit(db)
            task = self.claim(db)
            self.assertTrue(self.start(db,task))
            pending = cpu.owner(db,NOW,deployment="fixture")["actors"][0]["scope"]
            withdrawal = dict(action="revoke",id=1,operation="pause")
            receipt = cpu.decide(db,NOW+1,withdrawal,deployment="fixture")
            self.assertEqual(cpu.decide(db,NOW+2,withdrawal,deployment="fixture"),receipt)
            stale = dict(action="grant",actor="auxpow",scope=pending,slot=SLOT,revision=1,
                         limit=8,minutes=30,operation="stale")
            with self.assertRaises(store.Conflict):
                cpu.decide(db,NOW+3,stale,deployment="fixture")
            self.assertTrue(cpu.busy(db,NOW+3,SLOT))
            self.assertFalse(cpu.finish(db,NOW+4,SLOT,2,task,"[1]"))
            self.assertTrue(cpu.finish(db,NOW+5,SLOT,1,task,"[10,4]"))
            with self.assertRaises(store.Conflict):
                self.pull(db,NOW+6)
            self.assertEqual(cpu.inspect(db,NOW+6,1)["output"],"[10,4]")
            self.assertEqual(cpu.inspect(db,NOW+6,1)["grant_state"],"revoked")

    def test_lost_receipt_holds_spare_capacity_then_only_the_next_job_runs(self):
        self.grant()
        with self.write() as db:
            self.submit(db)
            self.submit(db,"job-2")
            task = self.claim(db)
            self.assertTrue(self.start(db,task))
            self.assertTrue(cpu.lost(db,NOW+1,SLOT,1,task))
        with self.write() as db:
            sample(db,NOW+140)
            self.assertIsNone(self.claim(db,NOW+149))
            self.assertTrue(cpu.busy(db,NOW+149,SLOT))
            self.assertFalse(cpu.finish(db,NOW+149,SLOT,1,task,"[2]"))
            self.assertEqual(self.pull(db,NOW+149)["state"],"unknown")
            next_job = self.claim(db,NOW+150)
            self.assertEqual(next_job["job"],2)
            self.assertTrue(self.start(db,next_job,NOW+150))
            cpu.expire(db,NOW+300)
            self.assertEqual(cpu.inspect(db,NOW+301,2)["state"],"unknown")
            self.assertFalse(cpu.finish(db,NOW+302,SLOT,1,next_job,"[7]"))
            sample(db,NOW+303)
            self.assertIsNone(self.claim(db,NOW+303))

    def test_abandoned_presend_reservation_expires_without_old_job_query(self):
        self.grant()
        with self.write() as db:
            self.submit(db)
            from tests.native_pg_metrics import trace_statements
            with trace_statements() as reads:
                task = self.claim(db,NOW+5)
            self.assertIsNotNone(task)
            self.assertFalse(any("FROM org_compute WHERE" in query for query in reads))
            self.assertTrue(cpu.busy(db,NOW+49,SLOT))
        with self.write() as db:
            self.assertFalse(self.start(db,task,NOW+50))
            self.assertIsNone(self.claim(db,NOW+50))
            self.assertEqual(cpu.inspect(db,NOW+50,1)["state"],"cancelled")

    def test_slot_edit_placement_departure_and_replacement_require_new_approval(self):
        self.grant()
        with self.write() as db:
            self.submit(db)
            task = self.claim(db)
            sample(db,NOW+1,revision=2)
            self.assertFalse(self.start(db,task,NOW+1))
            self.assertIsNone(cpu.claim(db,NOW+1,SLOT,2,IMAGE,deployment="fixture"))
            self.assertEqual(cpu.inspect(db,NOW+1,1)["grant_state"],"stale")
            authorize(db,NOW+2,revision=2,operation="new")
            job = self.member.submit(db,NOW+2,"job-2")
            db.execute("UPDATE org_arrivals SET state='left' WHERE reference=%s",(self.member.reference,))
            replacement = Applicant(db,NOW+3)
            self.assertEqual(replacement.call(db,NOW+3,action="status")["grants"],[])
            self.assertIsNone(cpu.claim(db,NOW+3,SLOT,2,IMAGE,deployment="fixture"))
            self.assertEqual(cpu.inspect(db,NOW+3,job["id"])["state"],"cancelled")

    def test_runner_image_changed_and_restored_cannot_revive_pending_jobs(self):
        self.grant()
        with self.write() as db:
            self.submit(db)
            self.submit(db,"job-2")
            task = self.claim(db)
            sample(db,NOW+1,image="sha256:"+"c"*64)
            sample(db,NOW+2)
        with self.write() as db:
            self.assertFalse(self.start(db,task,NOW+3))
            self.assertFalse(self.claim(db,NOW+3))
            self.assertFalse(self.member.call(db,NOW+3,action="status")["grants"])
            old, = cpu.owner(db,NOW+3)["grants"]
            self.assertEqual((old["state"],old["cancelled"]),("revoked",2))
            authorize(db,NOW+3,operation="fresh")
            self.assertEqual(self.member.submit(db,NOW+3,"job-3")["id"],3)
            self.assertEqual(self.claim(db,NOW+3)["job"],3)

    def test_claim_cannot_predate_signed_submission(self):
        self.grant()
        with self.write() as db:
            self.submit(db,now=NOW+2)
            self.assertFalse(self.claim(db,NOW+1))
            task = self.claim(db,NOW+2)
            self.assertFalse(self.start(db,task,NOW+1))
            self.assertTrue(self.start(db,task,NOW+2))

    def test_sustained_pressure_visible_only_to_authorized_supervisors_without_turns(self):
        self.grant()
        with self.write() as db:
            for stamp in (NOW+1,NOW+26):
                org_fleet.sample(db,SLOT,1,"Build worker",stamp,dict(HEALTH,ram_available_mib=600),
                                 jobs=True,offer=False)
            summary = cpu.overview(db,"protocol",NOW+26)
            self.assertEqual(summary["grants"][0]["alert"]["issue"],"Low available memory")
            self.assertFalse(summary["grants"][0]["available"])
            self.assertEqual(cpu.overview(db,"marketing",NOW+26)["grants"],[])
            self.assertFalse(db.table_exists("org_turns"))
            sample(db,NOW+27)
            self.assertNotIn("alert",cpu.overview(db,"protocol",NOW+27)["grants"][0])

    def test_numeric_contract_and_malformed_receipt(self):
        self.grant()
        code = """import statistics
xs=[]
for k in range(20):
    if k%2 == 0:
        xs.append(k*k)
print([statistics.mean(xs), sum(n for n in xs if n > 4)])
"""
        with self.write() as db:
            for changed in (dict(purpose=" "),dict(purpose="a"*241),dict(purpose="https://example.invalid"),
                    dict(purpose=PURPOSE+" "*250),dict(purpose=" "+PURPOSE),
                    dict(program="print('not a number')"),dict(program="import os\nprint(1)"),
                    dict(program="pass"),dict(program="print(1)\nprint(2)"),dict(program="print(1)"+" "*6000)):
                with self.subTest(keys=changed.keys()), self.assertRaises(ValueError):
                    self.submit(db,**changed)
            self.assertEqual(cpu.owner(db,NOW)["grants"][0]["used"],0)
            self.submit(db,program=code)
            task = self.claim(db)
            self.assertEqual(task["program"],code)
            self.assertTrue(self.start(db,task))
            self.assertTrue(cpu.finish(db,NOW+1,SLOT,1,task,"[1.00000000000000001,2]"))
            self.assertEqual(self.pull(db,NOW+1)["output"],"[1.00000000000000001,2]")
            self.submit(db,"job-2",NOW+2)
            task = self.claim(db,NOW+2)
            self.assertTrue(self.start(db,task,NOW+2))
            self.assertTrue(cpu.finish(db,NOW+3,SLOT,1,task,'["oops"]'))
            result = self.pull(db,NOW+4,ident=2)
            self.assertEqual(result["state"],"unknown")
            self.assertNotIn("output",result)
