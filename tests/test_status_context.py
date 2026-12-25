"""A signed current placement pointer, not a board-sized authority read."""
import os
from unittest import TestCase, skipUnless

from studio import agent_arrival as wire, org_arrivals, org_peer_access
from tests.peer_workspace import peer_workspace
from tests.test_event_replay_scale import instruction_count


class StatusContext(TestCase):
    def _exercise(self, postgres):
        with peer_workspace(postgres=postgres) as team:
            actor=team.agents[0]
            request=wire._request(actor, "status", {}, invitation="")
            def read(db):
                return wire._verify(request["workspace"],b"reply",org_arrivals.exchange(db,team.now,request))
            with team.db(write=True) as db:
                who=db.execute("SELECT * FROM org_arrivals WHERE reference=?", (request["reference"],)).fetchone()
                def expected():
                    return org_peer_access.Scope(db,team.now,who["member"]).organization_context()
                def status():
                    return read(db)
                if postgres:
                    first=status()
                else:
                    first,baseline=instruction_count(db,status)
                self.assertEqual(first["state"],"placed")
                self.assertEqual({k:first["result"][k] for k in expected()},expected())
                self.assertNotIn("grant",first["result"])
                count=200 if postgres else 24000
                db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                    VALUES(?,'coordinator','engineering','staff',?,'Old role','Global','','',0,1,2)""",
                    ((f"archive-{i}",f"Archived person {i}") for i in range(count)))
                db.executemany("""INSERT INTO org_arrivals(batch,reference,invite_hash,expires,state,member)
                    VALUES(?,?,?,1,'left',?)""",
                    ((team.batch,f"archive-ref-{i}",f"archive-hash-{i}",f"archive-{i}") for i in range(count)))
                db.executemany("INSERT INTO org_peer_positions(actor,revision) VALUES(?,1)",
                    ((f"archive-{i}",) for i in range(count)))
                db.executemany("INSERT INTO org_reading(member_id) VALUES(?)",
                    ((f"archive-{i}",) for i in range(count)))
                if postgres:
                    after=status()
                else:
                    after,ticks=instruction_count(db,status)
                    self.assertLess(ticks,baseline*2+20,(baseline,ticks))
                self.assertEqual(after,first)
                self.assertEqual({k:after["result"][k] for k in expected()},expected())
                db.execute("INSERT INTO org_reading(member_id) VALUES(?)",(who["member"],))
                self.assertNotIn("direction",status()["result"])
                db.execute("DELETE FROM org_reading WHERE member_id=?",(who["member"],))
                self.assertEqual(status(),first)
                # A newer non-placed application fences the former exact signer.
                db.execute("""INSERT INTO org_arrivals(batch,reference,invite_hash,expires,state,member)
                    VALUES(?,'newer-ref','newer-hash',1,'left',?)""",(team.batch,who["member"]))
                self.assertNotIn("direction",status()["result"])
            team.share(False)
            self.assertNotIn("direction",wire.call(actor,"status",{},team.transport)["result"])

    def test_native_status_projection_is_bounded_and_exact(self):
        self._exercise(False)

    @skipUnless(os.environ.get("STUDIO_TEST_PG_URL"),"Disposable PostgreSQL not configured")
    def test_postgres_status_projection_is_exact(self):
        self._exercise(True)
