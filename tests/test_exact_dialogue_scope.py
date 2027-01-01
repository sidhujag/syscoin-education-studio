"""Native signed coordinator conversation projection without unrelated roster hydration."""
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch
from studio import org_chat, org_peer_access as access, org_peer_resources as resources, org_roster
from studio import org_store as store
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import measure_reads
from tests.test_agent_chat import Channels
from tests.test_worklog import Worklog
from tests.test_peer_records import need


class DialogueScope(TestCase):
    def test_signed_coordinator_conversation_pages_bound_current_actor(self):
        f = setup_fixture(self, Channels())
        actor, a, b = f.ids["lead"], f.ids["Ada"], f.ids["Bob"]
        pair = org_chat.pair(a,b)
        posts = []
        for i in range(10):
            event=f.ada.post(b,f"Packaging reference {i}.",operation=f"scope-pair-{i}")["result"]["event"]
            msg=next(m for m in f.bob.inbox()["result"]["messages"] if m["id"]==event)
            f.bob.acknowledge(event,source=msg["source"])
            posts.append(event)
        room = f.create()
        f.join(room,f.ada,f.bob,"scope-room")
        f.join(room,f.ada,f.lead,"scope-room-lead")
        shared = f.ada.chat.post(f.ada.chat.get(room),"Current packaging group.",operation="scope-group")["event_id"]
        page = f.lead.work.conversations(thread=pair)
        self.assertEqual([r["id"] for r in page["items"]], list(reversed(posts[-8:])))
        self.assertTrue(page["before"])
        queries=[{},dict(thread=pair),dict(thread=pair,before=page["before"]),dict(thread=pair,query="Packaging"),
                 dict(thread="group:"+str(room))]
        expected=[f.lead.work.conversations(**q) for q in queries]
        self.assertEqual([r["id"] for r in expected[2]["items"]], list(reversed(posts[:2])))
        self.assertEqual([r["id"] for r in expected[4]["items"]],[shared])
        original=resources._scope
        def broad(db, now, member, *, actor_only=False, targets=None):
            return original(db,now,member,actor_only=False,targets=targets)
        for count in (0,1000):
            with self.subTest(unrelated=count):
                if count:
                    with f.team.db() as db:
                        db.executemany(org_roster._INSERT,((f"dialogue-other-{i:05d}",actor,"studio","staff",
                            f"Other {i:05d}","Reviewer","Global","","",f.team.now) for i in range(count)))
                        db.execute("ANALYZE org_members,org_arrivals,org_reading")
                with f.team.db() as db:
                    full=access.Scope(db,f.team.now,actor)
                    narrow=access.Scope.current_actors(db,f.team.now,actor)
                    self.assertEqual(full.seat(actor),narrow.seat(actor))
                    self.assertEqual(full.grant,narrow.seat(actor).grant)
                    self.assertEqual(len(narrow._members),1)
                    self.assertGreaterEqual(len(full._members),count+5)
                for query,wanted in zip(queries,expected):
                    start=perf_counter()
                    with patch.object(resources,"_scope",side_effect=broad),measure_reads() as before:
                        old=f.lead.work.conversations(**query)
                    old_s=perf_counter()-start
                    start=perf_counter()
                    with patch.object(access,"_full_roster",wraps=access._full_roster) as wide,measure_reads() as after:
                        actual=f.lead.work.conversations(**query)
                    new_s=perf_counter()-start
                    wide.assert_not_called()
                    self.assertEqual(actual,old)
                    self.assertEqual(actual,wanted)
                    print("DIALOGUE_SCOPE_PG",dict(unrelated=count,query=query,
                        before=dict(queries=len(before.statements),blocks=before.blocks,traced_s=round(old_s,4)),
                        after=dict(queries=len(after.statements),blocks=after.blocks,traced_s=round(new_s,4))),flush=True)
                    if count:
                        self.assertLess(after.blocks,before.blocks)
        for client in (f.bob,f.cam):
            for query in ({},dict(thread=pair)):
                with patch.object(resources,"_scope",side_effect=broad):
                    self.assertRaises(ValueError,client.work.conversations,**query)
                self.assertRaises(ValueError,client.work.conversations,**query)
        f.team.share(False)
        with patch.object(resources,"_scope",side_effect=broad):
            self.assertRaises(ValueError,f.lead.work.conversations,thread=pair)
        self.assertRaises(ValueError,f.lead.work.conversations,thread=pair)

    def test_linked_task_conversation_keeps_full_current_work_scope(self):
        f=setup_fixture(self,Worklog())
        key="peer:"+str(f.t.post(f.t.bob,need(audience="team")))
        with f.p.db() as db:
            event=store.event(db,f.p.now,f.person,"handoff","Build","The exact compact target passes.",peer=f.other)
        thread=org_chat.pair(f.person,f.other)
        op=dict(op="task-link",key=key,thread=thread,event=event,stamp=f.owner(item=key)["card"]["stamp"],
                link=True,operation="scope-link")
        f.owner(**op)
        query=dict(thread="task:"+key)
        with patch.object(resources,"_scope",wraps=resources._scope) as scopes:
            page=f.aster.conversations(**query)
        self.assertTrue(scopes.call_args_list)
        self.assertTrue(all(not c.kwargs.get("actor_only",False) for c in scopes.call_args_list))
        self.assertEqual([r["id"] for r in page["items"]],[event])
        self.assertEqual(page["items"][0]["text"],"The exact compact target passes.")
        self.assertRaises(ValueError,f.dan.conversations,**query)
        f.owner(**dict(op,operation="scope-unlink",link=False))
        self.assertEqual(f.aster.conversations(**query)["items"],[])
