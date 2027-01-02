"""Synthetic signed linked-post projection diagnostic; native loopback only."""
import json
import unittest
from unittest.mock import patch
from itertools import count
from studio import org_peers, org_peer_tasks
from tests import test_peer_tasks as board
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import measure_reads, is_pure_read, advance_fixture_identity

class LinkedRecordScale(unittest.TestCase):
    def test_signed_linked_record_write_scope(self):
        t=setup_fixture(self,board.Tasks())
        public=t.key
        team=t.post(t.bob,board.need(audience="team"))
        events={}
        progress=dict(next_action="Run tests",wake_reason="When ready",evidence_outstanding="Log",
                      blockers="Runner quota",intervention=dict(when="Now",requested=True))
        for key in (public,team):
            t.key=key
            t.act(t.ada,"offer",t.bob)
            t.act(t.bob,"accept")
            r=t.bob.task(**t.request(t.bob,"update"),progress=progress)
            events[key]=r["id"]
            self.assertEqual(t.worker(t.bob)["own_help_id"],r["id"])
        parent=t.post(t.ada,dict(kind="record",target=public,title="Earlier reply",body="Prior discussion."))
        archive=t.post(t.cam,board.need())
        t.key=archive
        t.act(t.dan,"volunteer")
        prior=t.act(t.dan,"update",body="Closed historical work.")
        t.cam.close(archive,grant=t.cam.sync()["grant"],operation="unrelated-archive-close")
        t.key=public
        grant=t.ada.sync()["grant"]
        other_grant=t.dan.sync()["grant"]
        cases=[]
        for target,audience in ((public,"studio"),(team,"team")):
            for directed in (False,True):
                item=dict(kind="record",target=target,title="Answer",body="Use the exact available runner.")
                if directed:item["reply_to_help"]=events[target]
                cases.append((item,audience))
        cases.append((dict(kind="record",target=parent,title="Follow-up",body="The runner is ready."),"studio"))
        def write(label):
            out=[]
            for i,(item,audience) in enumerate(cases):
                op=f"linked-{label}-{i}"
                with measure_reads() as work, patch.object(org_peer_tasks,"_project",wraps=org_peer_tasks._project) as project:
                    result=t.ada.publish(item,grant=grant,operation=op)
                plans=[p for q,p in zip((q for q in work.statements if is_pure_read(q)),work.plans)
                       if "SELECT e.*, c.actor claimant" in q]
                self.assertEqual(len(plans),1,[(q[:100]) for q in work.statements])
                self.assertEqual(result["state"],"active")
                with t.p.db() as db:
                    row=db.execute("SELECT target,audience,details,state FROM org_peer_entries WHERE id=%s",(result["id"],)).fetchone()
                data=json.loads(row["details"])
                self.assertEqual((row["target"],row["audience"],row["state"]),(item["target"],audience,"active"))
                self.assertEqual(data["body"],item["body"])
                self.assertEqual(data.get("reply_to_help"),item.get("reply_to_help"))
                self.assertEqual(t.ada.publish(item,grant=grant,operation=op),result)
                self.assertEqual(t.ada.reconcile(op),result)
                metrics=(int(plans[0]["Actual Rows"]),work.blocks,project.call_count)
                print("LINKED_RECORD_SCOPE",label,i,audience,bool(item.get("reply_to_help")),metrics,flush=True)
                out.append(metrics)
            return out
        small=write("small")
        with t.p.db() as db:
            entry_columns=("goal","actor","seat","name","created","kind","target","audience","circle","details","state","reason","changed","title_key")
            event_columns=("actor","seat","name","at","step","member","recipient","body","through","output","submission","reservation")
            entry=tuple(db.execute("SELECT "+",".join(entry_columns)+" FROM org_peer_entries WHERE id=%s",(archive,)).fetchone())
            event=tuple(db.execute("SELECT "+",".join(event_columns)+" FROM org_peer_task_events WHERE id=%s",(prior["id"],)).fetchone())
            base=db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
            event_base=db.execute("SELECT max(id) FROM org_peer_task_events").fetchone()[0]
            ids=range(base+1,base+4097)
            db.executemany("INSERT INTO org_peer_entries(id,"+",".join(entry_columns)+") VALUES("+",".join("%s" for _ in range(15))+")",
                           ((key,*entry) for key in ids))
            db.executemany("INSERT INTO org_peer_task_events(id,target,"+",".join(event_columns)+") VALUES("+",".join("%s" for _ in range(14))+")",
                           ((event_base+i+1,key,*event) for i,key in enumerate(ids)))
            advance_fixture_identity(db,"org_peer_entries")
            advance_fixture_identity(db,"org_peer_task_events")
            db.execute("ANALYZE org_peer_entries, org_peer_task_events")
        dense=write("dense")
        self.assertEqual(len(small),len(dense))
        for i,(before,after) in enumerate(zip(small,dense)):
            self.assertEqual((before[0],after[0]),(2,2) if i==4 else (1,1))
            self.assertEqual((before[2],after[2]),(1,1))
            self.assertLessEqual(after[1],before[1]+100,(i,before,after))
        for i,(item,audience) in enumerate(cases):
            if audience=="team":
                with self.assertRaises(ValueError):
                    t.dan.publish(item,grant=other_grant,operation=f"denied-linked-{i}")
        with self.assertRaises(ValueError):
            t.ada.publish(dict(cases[1][0],reply_to_help=events[team]),grant=grant,operation="wrong-help")
        with self.assertRaises(ValueError):
            t.ada.publish(dict(cases[0][0],target=2**62),grant=grant,operation="absent-parent")
        print("LINKED_RECORD_SCALE",small,dense,flush=True)

    def test_linked_record_ancestry_and_current_authority(self):
        t=setup_fixture(self,board.Tasks())
        from tests.test_peer_records import recipe, evidence
        root=t.key
        output=t.post(t.dan,recipe(root))
        check=t.post(t.bob,evidence(output,"fail","Synthetic retained check"))
        base=dict(kind="record",title="Discussion",body="Review the same original source.")
        one=t.post(t.ada,dict(base,target=output))
        two=t.post(t.ada,dict(base,target=check))
        third=t.post(t.ada,dict(base,target=two))
        note=t.post(t.ada,base)
        child=t.post(t.ada,dict(base,target=note))
        grand=t.post(t.ada,dict(base,target=child))
        grant=t.ada.sync()["grant"]
        with t.p.db() as db:
            ids=(one,two,third,child,grand)
            expected=(output,check,two,note,child)
            for ident,target in zip(ids,expected):
                row=db.execute("SELECT target,audience,details,state FROM org_peer_entries WHERE id=%s",(ident,)).fetchone()
                self.assertEqual((row["target"],row["audience"],row["state"]),(target,"studio","active"))
                self.assertEqual(json.loads(row["details"])["body"],base["body"])
        t.bob.withdraw(check,grant=t.bob.sync()["grant"],operation="retire-check",reason="No current result.")
        with self.assertRaises(ValueError):
            t.ada.publish(dict(base,target=check),grant=grant,operation="withdrawn-parent")
        for n,target in enumerate((True,"1",0,-1,None)):
            with self.assertRaises(ValueError):
                t.ada.publish(dict(base,target=target),grant=grant,operation=f"malformed-parent-{n}")
        with self.assertRaises(ValueError):
            t.ada.publish(dict(base,reply_to_help=1),grant=grant,operation="no-parent-edge")
