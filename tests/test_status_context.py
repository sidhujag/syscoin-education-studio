"""A signed current placement pointer, not a board-sized authority read."""
import os
from unittest import TestCase, skipUnless

from studio import agent_arrival as wire, org_arrivals, org_peer_access
from tests.peer_workspace import peer_workspace
from tests.native_signed_checks import measured,assert_read_only


class StatusContext(TestCase):
    def _exercise(self, count):
        with peer_workspace() as team:
            actor=team.agents[0]
            request=wire._request(actor, "status", {}, invitation="")
            def read(db):
                return wire._verify(request["workspace"],b"reply",org_arrivals.exchange(db,team.now,request))
            with team.db(write=True) as db:
                who=db.execute("SELECT * FROM org_arrivals WHERE reference=%s", (request["reference"],)).fetchone()
                def expected():
                    return org_peer_access.Scope(db,team.now,who["member"]).organization_context()
                def status():
                    with team.db() as projection:
                        self.assertEqual(projection.execute("SHOW transaction_read_only").fetchone()[0],"on")
                        work,statements=[],[]
                        with measured(projection,work=work,sql=statements):
                            result=read(projection)
                        assert_read_only(statements)
                    return result,sum(work)
                first,baseline=status()
                self.assertEqual(first["state"],"placed")
                self.assertEqual({k:first["result"][k] for k in expected()},expected())
                self.assertNotIn("grant",first["result"])
                db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                    VALUES(%s,'coordinator','engineering','staff',%s,'Old role','Global','','',0,1,2)""",
                    ((f"archive-{i}",f"Archived person {i}") for i in range(count)))
                db.executemany("""INSERT INTO org_arrivals(batch,reference,invite_hash,expires,state,member)
                    VALUES(%s,%s,%s,1,'left',%s)""",
                    ((team.batch,f"archive-ref-{i}",f"archive-hash-{i}",f"archive-{i}") for i in range(count)))
                db.executemany("INSERT INTO org_peer_positions(actor,revision) VALUES(%s,1)",
                    ((f"archive-{i}",) for i in range(count)))
                db.executemany("INSERT INTO org_reading(member_id) VALUES(%s)",
                    ((f"archive-{i}",) for i in range(count)))
                after,rows=status()
                self.assertLess(rows,baseline*2+20,(baseline,rows))
                self.assertEqual(after,first)
                self.assertEqual({k:after["result"][k] for k in expected()},expected())
                db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(who["member"],))
                self.assertNotIn("direction",status()[0]["result"])
                db.execute("DELETE FROM org_reading WHERE member_id=%s",(who["member"],))
                self.assertEqual(status()[0],first)
                # A newer non-placed application fences the former exact signer.
                db.execute("""INSERT INTO org_arrivals(batch,reference,invite_hash,expires,state,member)
                    VALUES(%s,'newer-ref','newer-hash',1,'left',%s)""",(team.batch,who["member"]))
                self.assertNotIn("direction",status()[0]["result"])
            team.share(False)
            self.assertNotIn("direction",wire.call(actor,"status",{},team.transport)["result"])

    def test_native_status_projection_is_bounded_and_exact(self):
        self._exercise(24000)

    @skipUnless(os.environ.get("STUDIO_TEST_PG_URL"),"Disposable PostgreSQL not configured")
    def test_postgres_status_projection_is_exact(self):
        self._exercise(200)
