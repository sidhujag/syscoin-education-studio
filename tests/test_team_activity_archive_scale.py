"""Team activity reads use exact work and member markers, even with a long private history."""
import json
from unittest import TestCase
from unittest.mock import patch
from studio import cloud_view, org_chat, org_store as store, org_work
from studio.pg_org import Database
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import advance_fixture_identity, index_exists, plan_blocks
from tests import test_cloud_view as fixture

NOW, PRIVATE = fixture.NOW, fixture.PRIVATE

OLD="org_work_creation"
WIDE="org_work_member_event"


def nodes(plan):
    result=[]
    if plan.get("Relation Name") in ("org_events","org_chat_log"):
        result.append(dict(alias=plan.get("Alias"),node=plan.get("Node Type"),
                           index=plan.get("Index Name"),rows=plan.get("Actual Rows"),
                           loops=plan.get("Actual Loops"),rejected=plan.get("Rows Removed by Filter",0),
                           blocks=plan_blocks(plan)))
    for child in plan.get("Plans",[]):
        result.extend(nodes(child))
    return result


class TeamActivityArchiveScale(TestCase):
    def test_exact_activity_and_creation_stay_bounded_with_private_history(self):
        f=setup_fixture(self,fixture.CloudView())
        actor,peer="engineering","marketing"
        def work(db,at):
            spec=org_work.prepare(dict(kind="brief",title=PRIVATE,body=PRIVATE,revision_of=0,code=""),None)
            key=org_work.save(db,at,store.member(db,actor),spec,[])
            event=db.execute("SELECT id FROM org_events WHERE kind='work' AND work_id=%s",(key,)).fetchone()[0]
            return key,event
        def private_reply(db,key,at):
            reply=store.event(db,at,actor,"progress",PRIVATE,PRIVATE,work_id=key)
            db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",(reply,"dm:"+actor))
        with store.database(f.path,write=True) as db:
            self.assertTrue(index_exists(db,OLD))
            public,visible=work(db,NOW-100)
            private,hidden=work(db,NOW-90)
            private_reply(db,private,NOW-89)

        def inspect(label, *, bounded=False, predicate=None):
            original=Database.execute
            snapshots=[]
            report={}
            for owner in (False,True):
                plans=[]
                def observe(db,query,params=None):
                    if isinstance(query,str) and "r.member_id=e.member_id" in query:
                        plan=original(db,"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query,params).fetchone()[0][0]["Plan"]
                        plans.append(dict(blocks=plan_blocks(plan),nodes=nodes(plan)))
                    return original(db,query,params)
                with patch.object(Database,"execute",observe), patch.object(
                        cloud_view,"_SHARED_EVENT",predicate or current_predicate):
                    snapshot=cloud_view.snapshot(f.swarm,NOW,owner=owner)
                self.assertTrue(plans)
                self.assertNotIn(PRIVATE,json.dumps(snapshot))
                if bounded:
                    self.assertEqual(len(plans),2 if snapshot["activity"] else 1)
                    self.assertLessEqual(max(p["blocks"] for p in plans),160,plans)
                report["owner" if owner else "viewer"]=plans
                snapshots.append(snapshot)
            with store.database(f.path) as db:
                creation={}
                for key,event in ((public,visible),(private,hidden)):
                    statement="SELECT id FROM org_events WHERE kind='work' AND work_id=%s"
                    self.assertEqual([r[0] for r in db.execute(statement,(key,))],[event])
                    plan=db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+statement,(key,)).fetchone()[0][0]["Plan"]
                    if bounded:
                        self.assertLessEqual(plan_blocks(plan),16)
                    creation[str(key)]=dict(blocks=plan_blocks(plan),nodes=nodes(plan))
                report["creation"]=creation
                report["index_bytes"]={name:size for name,size in db.execute("""SELECT c.relname,pg_relation_size(c.oid)
                    FROM pg_class c WHERE c.relnamespace=to_regnamespace(current_schema())
                    AND c.relname=ANY(%s::text[])""",([OLD,WIDE],))}
                report["entries"] = dict(zip(("all","creation","work_linked"),db.execute("""
                    SELECT count(*),count(*) FILTER(WHERE kind='work'),
                    count(*) FILTER(WHERE work_id IS NOT NULL) FROM org_events""").fetchone()))
            print("TEAM_ACTIVITY_ARCHIVE",label,json.dumps(report,sort_keys=True),flush=True)
            return snapshots

        current_predicate=cloud_view._SHARED_EVENT
        exact_marker="""SELECT 1 FROM org_events r
        WHERE r.member_id=e.member_id AND r.id>e.id AND r.work_id=e.work_id
        AND (SELECT c.event_id FROM org_chat_log c WHERE c.event_id=r.id) IS NOT NULL"""
        self.assertIn(exact_marker,current_predicate)
        old_predicate=current_predicate.replace(exact_marker,"""SELECT 1 FROM org_events r JOIN org_chat_log c ON c.event_id=r.id
        WHERE r.member_id=e.member_id AND r.id>e.id AND r.work_id=e.work_id""")
        initial=inspect("small",bounded=True)
        self.assertEqual(inspect("small_join",predicate=old_predicate),initial)
        for result in initial:
            member=next(m for m in result["members"] if m["id"]==actor)
            self.assertEqual(member["last_at"],NOW-100)
            visible_ids={e["id"] for e in result["activity"]}
            self.assertIn(visible,visible_ids)
            self.assertNotIn(hidden,visible_ids)
        with store.database(f.path,write=True) as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            tail=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            count=12000
            # One third link work; half of those belong to a different
            # member referencing the public result. Neither a wrong work
            # ID nor a different member may veto its source.
            def retained():
                for i in range(count):
                    if i%6==0: sender,recipient,key=actor,peer,private
                    elif i%6==1: sender,recipient,key=peer,actor,public
                    else: sender,recipient,key=actor,peer,None
                    yield tail+i+1,sender,recipient,NOW-10,key
            db.executemany("""INSERT INTO org_events(id,member_id,peer_id,kind,title,body,created_at,work_id)
                VALUES(%s,%s,%s,'handoff','Private history','Unrelated internal chat.',%s,%s)""",retained())
            db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",
                ((tail+i+1,org_chat.pair(actor,peer)) for i in range(count)))
            advance_fixture_identity(db,"org_events")
            db.execute("ANALYZE org_events,org_chat_log")
        self.assertEqual(inspect("large",bounded=True),initial)
        self.assertEqual(inspect("large_join",predicate=old_predicate),initial)
        with store.database(f.path) as db:
            self.assertTrue(index_exists(db,WIDE))

        # A real later private reply by the same author, for the exact work,
        # still suppresses both the feed entry and the author's last_at.
        with store.database(f.path,write=True) as db:
            private_reply(db,public,NOW-1)
        matched=inspect("related",bounded=True)
        self.assertEqual(inspect("related_join",predicate=old_predicate),matched)
        for result in matched:
            member=next(m for m in result["members"] if m["id"]==actor)
            self.assertIsNone(member["last_at"])
            self.assertNotIn(visible,{e["id"] for e in result["activity"]})
        with store.database(f.path,write=True) as db:
            db.execute(f"DROP INDEX {WIDE}")
        self.assertEqual(inspect("related_without_index"),matched)
