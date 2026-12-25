"""One current signed scope for an exact task-linked discussion read."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, org_arrival_context, org_chat, org_peer_access
from studio import org_peer_dialogue as dialogue, org_peer_resources as resources, org_projects
from studio import org_store as store, org_worklog
from tests.test_peer_records import need
from tests.test_worklog import Worklog


class TaskDiscussion:
    def test_exact_task_page_and_private_check(self):
        f=Worklog()
        self.addCleanup(f.doCleanups)
        f.setUp()
        p=f.p
        if self.postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=p.path.read_bytes()):
                p.path=p.service.swarm.db_path=pg_workspace.Workspace(pool,None)
        actor=f.person
        thread=org_chat.pair(actor,f.other)
        hidden="peer:"+str(f.t.post(f.t.bob,need(audience="team")))
        with p.db() as db:
            manager=store.member(db,store.member(db,actor)["parent_id"])
            project="project:"+str(org_projects.apply(db,manager,p.now,dict(action="create",id=0,title="Fixture project",
                           body="Synthetic work reference.",status="active",lead_id=actor)))
            def link(key,event,operation):
                view=org_worklog.View(db,p.now,"owner")
                card=view.card(key)
                return view.change(dict(key=key,thread=thread,event=event,stamp=card["stamp"],link=True,operation=operation))
            events=[]
            for i in range(9):
                event=store.event(db,p.now,actor,"handoff","Build",f"Synthetic result {i}.",peer=f.other)
                events.append(event)
                link(f.key,event,f"fixture-link-{i}")
            link(hidden,events[0],"fixture-team")
            link(project,events[0],"fixture-project")
        original=dialogue.read
        measurements=[]

        def compare(fn):
            def wrapped(db,*args,**kwargs):
                def previous(d,a,n,data,**kw):
                    return original(d,a,n,data)
                def run(legacy):
                    queries,work=[],[]
                    db.set_trace_callback(lambda _:queries.append(1));db.set_progress_handler(lambda:work.append(1),100)
                    try:
                        with (patch.object(dialogue,"read",previous if legacy else original),
                              patch.object(org_peer_access,"Scope",wraps=org_peer_access.Scope) as scopes):
                            result=fn(db,*args,**kwargs)
                    finally:
                        db.set_trace_callback(None);db.set_progress_handler(None,0)
                    return result,(scopes.call_count,len(queries),len(work))
                changes=db.total_changes
                expected,before=run(True)
                current,after=run(False)
                self.assertEqual(expected,current)
                self.assertEqual(db.total_changes,changes)
                self.assertEqual((before[0],after[0]),(2,1))
                self.assertLess(after[1],before[1]-5)
                measurements.append((before,after))
                return current
            return wrapped

        original_exchange=resources.exchange
        def read(client,key,before=0):
            with patch.object(resources,"exchange",compare(original_exchange)):
                return client.conversations(thread="task:"+key,before=before)

        page=read(f.bob,f.key)
        self.assertEqual([item["id"] for item in page["items"]],events[:0:-1])
        self.assertEqual(page["before"],events[1])
        self.assertEqual([item["id"] for item in read(f.bob,f.key,page["before"])["items"]],[events[0]])
        self.assertEqual([item["id"] for item in read(f.bob,hidden)["items"]],[events[0]])
        self.assertEqual([item["id"] for item in read(f.bob,project)["items"]],[events[0]])
        self.assertEqual([item["id"] for item in read(f.aster,hidden)["items"]],[events[0]])
        self.assertRaises(ValueError,f.dan.conversations,thread="task:"+hidden)
        self.assertFalse(read(f.ada,f.key)["items"])  # Task oversight is not unrestricted chat access.
        with p.db() as db:
            data=dict(action="conversations",thread="task:"+f.key)
            wrong=org_peer_access.Scope(db,p.now,f.other)
            self.assertEqual(dialogue.read(db,actor,p.now,data,scope=wrong),dialogue.read(db,actor,p.now,data))
            question=store.event(db,p.now,"owner","message","Question","Synthetic current question?",peer=actor,notify=True)
        inbox=agent_arrival.call(f.bob.agent,"poll",{},p.exchange)["result"]
        msg=next(item for item in inbox["messages"] if item["id"]==question)
        lookup=dict(event=question,source=msg["source"],lookup=dict(action="conversations",thread="task:"+f.key))
        original_private=org_arrival_context.read
        def private():
            with patch.object(org_arrival_context,"read",compare(original_private)):
                return agent_arrival.call(f.bob.agent,"poll",lookup,p.exchange)["result"]
        private_before=private()
        self.assertEqual(private_before["page"],page)
        with p.db() as db:
            view=org_worklog.View(db,p.now,"owner")
            card=view.card(f.key)
            view.change(dict(key=f.key,thread=thread,event=events[-1],stamp=card["stamp"],link=False,operation="fixture-unlink"))
        private_after=private()
        self.assertNotEqual(private_before["check"],private_after["check"])
        self.assertNotIn(events[-1],{item["id"] for item in private_after["page"]["items"]})
        self.assertEqual(private_after["page"],read(f.bob,f.key))
        p.share(False)
        self.assertRaises(ValueError,f.bob.conversations,thread="task:"+f.key)
        self.assertRaises(ValueError,private)
        p.share(True)
        self.assertEqual(read(f.bob,f.key),private_after["page"])
        self.assertGreaterEqual(len(measurements),10)


class SQLiteDiscussion(TaskDiscussion,TestCase):
    postgres=False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL")
class PostgresDiscussion(TaskDiscussion,TestCase):
    postgres=True
