"""Native signed chronological replay over one current recipient's open routes."""
from contextlib import nullcontext
from statistics import median
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch
from studio import org_arrival_mail, org_chat, org_chat_sources, org_peer_access, org_replies, org_shared_work, org_store
from tests.borrowed_fixture import setup_fixture
from tests.test_event_replay import Events
from tests.native_pg_metrics import measure_reads
from tests.native_signed_checks import advance_identity


def legacy(db, now, actor, after, limit, events=None):
    return sorted(org_replies.pending(db, now, actor=actor, after=after,
        incoming_groups=True, events=events, committed=True),key=lambda r:r["event"])


def old_replay():
    return patch.object(org_replies,"replay_routes",side_effect=legacy) if hasattr(org_replies,"replay_routes") else nullcontext()


def cte_rows(work):
    def visit(plan):
        if plan.get("Subplan Name")=="CTE open_routes":
            yield plan["Actual Rows"]*plan["Actual Loops"]
        for child in plan.get("Plans",()):
            yield from visit(child)
    return [n for plan in work.plans for n in visit(plan)]


class ChronologicalRoutes(TestCase):
    def fixture(self):
        return setup_fixture(self,Events())

    def seed(self, db, f, room, count, *, sender="owner"):
        base=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
        db.execute("""INSERT INTO org_events(id,member_id,kind,title,body,created_at)
            SELECT %s::bigint+i,%s,'group','Workshop','Synthetic current addressed group.',%s
            FROM generate_series(1,%s::integer) n(i)""",(base,sender,f.team.now,count))
        db.execute("""INSERT INTO org_chat_log(event_id,thread)
            SELECT %s::bigint+i,%s FROM generate_series(1,%s::integer) n(i) ORDER BY i""",
            (base,"group:"+str(room),count))
        db.execute("""INSERT INTO org_chat_routes(event,member,room)
            SELECT %s::bigint+i,%s,%s FROM generate_series(1,%s::integer) n(i)""",
            (base,f.member,room,count))
        advance_identity(db,"org_events")
        return list(range(base+1,base+count+1))

    def incoming(self, f, after, limit, *, candidates=None):
        with org_store.database(f.team.path) as db:
            who=org_store.member(db,f.member)
            applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(f.member,)).fetchone()
            scope=org_peer_access.Scope.current_actors(db,f.team.now,f.member,read_only=True)
            return list(org_arrival_mail._incoming(db,f.team.now,who,applicant,org_shared_work.access(db),
                replay_after=after,replay_limit=limit,scope=scope,candidates=candidates))

    def test_chronological_replay_past_raw_rejections(self):
        f=self.fixture()
        room=f.room(["coordinator",f.member])
        closed=f.act("group_message",group_id=room,revision=1,body="A settled question.",mentions=[f.member])["event_id"]
        msg=next(m for m in f.client.inbox()["result"]["messages"] if m["id"]==closed)
        f.client.reply(closed,"Acknowledged.",source=msg["source"])
        with f.team.db() as db:
            self.assertTrue(db.execute("SELECT answer IS NOT NULL FROM org_chat_routes WHERE event=%s AND member=%s",(closed,f.member)).fetchone()[0])
            stale=self.seed(db,f,room,6)
        f.act("remove_group",group_id=room,revision=1,members=[f.member])
        f.act("add_group",group_id=room,revision=2,members=[f.member])
        with f.team.db() as db:
            # Real source correction and its dependent question after the new
            # stay; both remain historical routes, not current requests.
            parent=org_chat.post(db,f.team.now,dict(group_id=room,revision=3,
                body="Earlier request to replace.",mentions=["coordinator"]),actor="owner")["event_id"]
            child=org_chat.post(db,f.team.now,dict(group_id=room,revision=3,
                body="Question relying on that request.",mentions=[f.member]),actor="coordinator",
                question=dict(event=parent))["event_id"]
            revision=org_chat.post(db,f.team.now,dict(group_id=room,revision=3,
                body="Revised request.",supersedes=parent),actor="owner",passive=True)["event_id"]
            ordinary=org_chat.post(db,f.team.now,dict(group_id=room,revision=3,
                body="Earlier current peer request.",mentions=[f.member]),actor="coordinator")["event_id"]
        owner=f.act("group_message",group_id=room,revision=3,body="Later current owner request.",mentions=[f.member])["event_id"]
        after=closed-1
        valid=[ordinary,owner]
        with old_replay():
            expected=self.incoming(f,after,2)
            exact=self.incoming(f,after,2,candidates=[closed,*stale,parent,child,*valid])
            signed=f.client.events(after=after,limit=20)
            stamps=f.client.event_stamps([closed,*stale,parent,child,revision,*valid])
            inbox=f.client.inbox()["result"]
        self.assertEqual([r["id"] for r in expected],valid)
        self.assertEqual([r["id"] for r in exact],valid)
        self.assertNotIn(stale[0],stamps)
        self.assertTrue(set(valid)<=set(stamps))
        with measure_reads() as work:
            actual=self.incoming(f,after,2)
        self.assertEqual(actual,expected)
        self.assertEqual(self.incoming(f,after,2,candidates=[closed,*stale,parent,child,*valid]),exact)
        self.assertEqual(f.client.events(after=after,limit=20),signed)
        self.assertEqual(f.client.event_stamps([closed,*stale,parent,child,revision,*valid]),stamps)
        current=f.client.inbox()["result"]
        self.assertEqual(current,inbox)
        # Ordinary inbox priority is deliberately distinct from chronological replay.
        seen=[r["id"] for r in current["messages"] if r["id"] in valid]
        self.assertEqual(seen,[owner,ordinary])
        rows=cte_rows(work)
        print("REPLAY_ROUTE_REJECTED_PREFIX",rows,work.blocks,valid,flush=True)
        self.assertTrue(rows)
        self.assertLessEqual(max(rows),2,"Chronological replay materialized the full open route queue")

    def test_small_replay_batches_past_long_ineligible_prefix(self):
        f=self.fixture()
        room=f.room(["coordinator",f.member])
        with f.team.db() as db:
            old=self.seed(db,f,room,1000)
        f.act("remove_group",group_id=room,revision=1,members=[f.member])
        f.act("add_group",group_id=room,revision=2,members=[f.member])
        with f.team.db() as db:
            parent=org_chat.post(db,f.team.now,dict(group_id=room,revision=3,
                body="Original request.",mentions=["coordinator"]))["event_id"]
            linked=self.seed(db,f,room,1000,sender="coordinator")
            db.execute("""UPDATE org_chat_routes SET question=%s
                WHERE member=%s AND event BETWEEN %s AND %s""",(parent,f.member,linked[0],linked[-1]))
            org_chat.post(db,f.team.now,dict(group_id=room,revision=3,
                body="Updated request.",supersedes=parent),passive=True)
            current=self.seed(db,f,room,2)
        after=old[0]-1
        # The signed one-event page asks its streams for one extra visible row.
        with old_replay():
            expected=self.incoming(f,after,2)
        self.assertEqual([item["id"] for item in expected],current)
        with patch.object(org_replies,"pending",wraps=org_replies.pending) as check:
            self.assertEqual(self.incoming(f,after,2),expected)
        batches=[call.kwargs["events"] for call in check.call_args_list]
        self.assertEqual(batches,[current])
        with patch.object(org_replies,"pending",wraps=org_replies.pending) as check:
            self.assertEqual(self.incoming(f,linked[-1],2),expected)
        self.assertEqual([call.kwargs["events"] for call in check.call_args_list],[current])

        # The immutable correction predicate excludes only direct roots and
        # questions. A two-level dependency still requires the existing
        # recursive authority check. Grow only while the consumer needs rows.
        with f.team.db() as db:
            root=org_chat.post(db,f.team.now,dict(group_id=room,revision=3,
                body="Original root request.",mentions=[f.member]),actor="owner")["event_id"]
            intermediate=org_chat.post(db,f.team.now,dict(group_id=room,revision=3,
                body="Delegated request.",mentions=["coordinator"]),actor=f.member,
                question=dict(event=root))["event_id"]
            descendants=self.seed(db,f,room,6,sender="coordinator")
            db.execute("""UPDATE org_chat_routes SET question=%s
                WHERE member=%s AND event BETWEEN %s AND %s""",(intermediate,f.member,descendants[0],descendants[-1]))
            org_chat.post(db,f.team.now,dict(group_id=room,revision=3,
                body="Updated root request.",supersedes=root),actor="owner",passive=True)
            visible=self.seed(db,f,room,8)
        with old_replay():
            expected=self.incoming(f,root-1,2)
            signed=f.client.events(after=root-1,limit=1)
            exact=self.incoming(f,root-1,2,candidates=[root,*descendants,*visible])
        self.assertEqual([item["id"] for item in expected],visible[:2])
        with patch.object(org_replies,"pending",wraps=org_replies.pending) as check:
            self.assertEqual(self.incoming(f,root-1,2),expected)
        self.assertEqual([call.kwargs["events"] for call in check.call_args_list],
                         [descendants[:2],descendants[2:],visible])
        self.assertEqual(self.incoming(f,root-1,2,candidates=[root,*descendants,*visible]),exact)
        self.assertEqual(f.client.events(after=root-1,limit=1),signed)
