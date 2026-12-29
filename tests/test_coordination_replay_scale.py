"""A signed page must not buffer its recipient's whole coordination backlog."""
from unittest import TestCase

from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import advance_fixture_identity, is_pure_read, measure_reads, plan_blocks
from tests import test_agent_chat as fixture


class CoordinationReplayScale(TestCase):
    def test_current_coordination_pages_seek_bounded_candidates_and_keep_exact_stamps(self):
        f = setup_fixture(self,fixture.Channels())
        room = f.create()
        f.join(room,f.ada,f.bob)
        with f.team.db() as db:
            floor = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
        for n in range(12):
            f.ada.chat.post(f.ada.chat.get(room),f"Current report {n}.",operation=f"scale-mention-{n}",
                            mentions=[f.ids["Bob"]])

        def observed(**where):
            with measure_reads() as work:
                page = f.bob.events(limit=7,**where)
            plans = [p for q,p in zip((s for s in work.statements if is_pure_read(s)),work.plans)
                     if "FROM org_coord_audience a JOIN org_coord_events c" in q]
            self.assertTrue(plans)
            # Seven returned events plus one visible lookahead; each native
            # candidate query must materialize no more than that batch.
            self.assertTrue(all(p["Actual Rows"]<=8 for p in plans))
            return page,sum(plan_blocks(p) for p in plans),sum(p["Actual Rows"] for p in plans)

        first,small,_ = observed(after=floor)
        with f.team.db() as db:
            sample=db.execute("""SELECT c.payload,a.pin,a.applicant,e.member_id FROM org_coord_events c
                JOIN org_coord_audience a ON a.event=c.event JOIN org_events e ON e.id=c.event
                WHERE e.id>%s AND c.payload::jsonb->>'type'='channel.mention' ORDER BY e.id LIMIT 1""",
                (floor,)).fetchone()
            tail=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            count,rejected=12000,25
            # Import retained fixture history, not new participant actions or
            # wake hints. The current stay, source and pin came from a real
            # signed mention; the first cloned run has an obsolete pin.
            db.execute("SELECT set_config('studio.watch','off',true)")
            db.executemany("""INSERT INTO org_events(id,member_id,kind,title,body,created_at)
                VALUES(%s,%s,'coordination','Coordination update','',%s)""",
                ((tail+i+1,sample["member_id"],f.team.now) for i in range(count+rejected)))
            advance_fixture_identity(db,"org_events")
            db.executemany("INSERT INTO org_coord_events VALUES(%s,%s)",
                ((tail+i+1,sample["payload"]) for i in range(count+rejected)))
            db.executemany("INSERT INTO org_coord_audience VALUES(%s,%s,%s)",
                ((sample["applicant"],tail+i+1,"obsolete" if i<rejected else sample["pin"])
                 for i in range(count+rejected)))
            db.execute("ANALYZE org_events, org_coord_events, org_coord_audience")

        page,large,_ = observed(after=floor)
        self.assertEqual(page,first)
        # Allow generous index-height/plan overhead, not the thousands of
        # unrelated retained rows on the same recipient's suffix or prefix.
        self.assertLessEqual(large,small+64)
        page,_,scanned=observed(after=tail)
        start=tail+rejected+1
        self.assertEqual([e["id"] for e in page["events"]],list(range(start,start+7)))
        self.assertLessEqual(scanned,rejected+8+7)
        following,_,_=observed(cursor=page["cursor"])
        self.assertEqual([e["id"] for e in following["events"]],list(range(start+7,start+14)))
        self.assertEqual(following,f.bob.events(after=start+6,limit=7))

        depth=tail+rejected+11000
        deep,blocks,_=observed(after=depth)
        self.assertEqual([e["id"] for e in deep["events"]],list(range(depth+1,depth+8)))
        self.assertLessEqual(blocks,small+64)
        ids=[tail+1,start,depth+1,depth+7]
        self.assertEqual(set(f.bob.event_stamps(ids)),set(ids[1:]))
        # An original delivery audience is not a surviving authorization
        # after the current stay has ended, even for exact source stamps.
        f.bob.chat.leave(f.bob.chat.get(room),operation="scale-leave")
        self.assertFalse(f.bob.event_stamps(ids))
