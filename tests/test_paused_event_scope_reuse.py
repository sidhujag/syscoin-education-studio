"""The actual signed paused event route reuses its one current passive scope."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_agent_history as history, org_arrival_mail as mail, org_peer_access as access
from studio import org_store as store
from tests import test_agent_chat as fixture


class EventScope:
    def test_current_page_and_exact_stamps(self):
        f=self.fixture()
        self.addCleanup(f.doCleanups)
        f.setUp()
        room=f.create()
        f.join(room,f.ada,f.bob)
        actor=f.ids["Bob"]
        with f.team.db() as db:
            dm=store.event(db,f.team.now,"owner","message","Question","Synthetic build question.",peer=actor,notify=True)
        group=f.ada.chat.post(f.ada.chat.get(room),"Synthetic build answer.",operation="synthetic-page")["event_id"]
        handle=mail.handle
        events=history.events
        metrics=[]

        def compare(db, *args, **kwargs):
            def previous(d,n,a,data,**kw):
                return events(d,n,a,data)

            def run(legacy):
                queries,work=[],[]
                db.set_trace_callback(lambda _:queries.append(1))
                db.set_progress_handler(lambda:work.append(1),100)
                try:
                    with (patch.object(history,"events",previous if legacy else events),
                          patch.object(access,"Scope",wraps=access.Scope) as scopes):
                        result=handle(db,*args,**kwargs)
                finally:
                    db.set_trace_callback(None);db.set_progress_handler(None,0)
                count=sum(c.kwargs.get("read_only") is True and c.args[2]==actor for c in scopes.call_args_list)
                return result,(count,len(queries),len(work))
            prior=db.total_changes
            old,before=run(True)
            current,after=run(False)
            self.assertEqual(old,current)
            self.assertEqual(db.total_changes,prior)
            metrics.append((before,after))
            return current

        def read():
            with patch.object(mail,"handle",compare):
                first=f.bob.events(after=0)
                stamps=f.bob.event_stamps([dm,group])
                final=f.bob.events(cursor=first["cursor"])
            self.assertFalse(final["events"])
            return first,stamps

        active=read()
        self.assertIn(dm,active[1]);self.assertIn(group,active[1])
        self.assertTrue(all(a[0]==b[0]==1 for a,b in metrics))
        f.team.share(False)
        paused=read()
        self.assertIn(dm,paused[1]);self.assertIn(group,paused[1])
        self.assertTrue(all(a[0]==2 and b[0]==1 and b[1]<a[1] for a,b in metrics[-3:]))

        # A complete current synthetic roster remains under the supported
        # 100-person limit and current per-manager capacity. These extra
        # seats are fixture rows only; no network, invocation or invitation.
        with f.team.db() as db:
            for parent in range(4):
                lead=f"fixture-manager-{parent}"
                department,sector=(f.ids["Ada"],"engineering") if parent<2 else (f.ids["Cam"],"community")
                rows=[(lead,department,"manager")]+[(f"fixture-staff-{parent}-{i}",lead,"staff") for i in range(14)]
                for i,(key,manager,rank) in enumerate(rows):
                    index=parent*15+i+1
                    db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,personality,interests,created_at)
                        VALUES(?,?,?,?,?, 'Fixture role','Global','','',?)""",(key,manager,sector,rank,key,f.team.now))
                    db.execute("""INSERT INTO org_arrivals(batch,identity,public_key,state,member,reference,invite_hash,expires,placed)
                        VALUES(?,?,?,'placed',?,?, 'fixture',?,?)""",
                        (f.team.batch,f"{index+1000:032x}",f"{index+1000:064x}",key,f"fixture-{index}",f.team.now+100,f.team.now))
            scope=access.Scope(db,f.team.now,actor,read_only=True)
            self.assertEqual(len(scope._members),65)
            self.assertTrue(all(scope.seat(key) for key in scope._members))
        self.assertEqual(read(),paused)
        self.assertTrue(all(a[0]==2 and b[0]==1 and b[2]<a[2] for a,b in metrics[-3:]))
        self.assertGreater(metrics[-3][0][2]-metrics[-3][1][2],50)

        # A reopened active scope and changed visibility both still use the
        # original current replay path. A stale proposed scope is ignored.
        f.team.share(True)
        with f.team.db() as db:
            row=db.execute("SELECT * FROM org_arrivals WHERE member=? AND state='placed'",(actor,)).fetchone()
            wrong=access.Scope(db,f.team.now,f.ids["Cam"],read_only=True)
            expected=history.events(db,f.team.now,row,dict(ids=[dm,group]))
            self.assertEqual(history.events(db,f.team.now,row,dict(ids=[dm,group]),scope=wrong),expected)
        self.assertEqual(read(),active)
        f.bob.chat.leave(f.bob.chat.get(room),operation="synthetic-leave")
        f.team.share(False)
        page,stamps=read()
        self.assertIn(dm,stamps);self.assertNotIn(group,stamps)
        self.assertNotIn(group,{r["id"] for r in page["events"]})
        with f.team.db() as db:
            store.retire(db,f.team.now,store.member(db,actor),"Synthetic retirement.",False,owner=True)
        self.assertRaises(ValueError,f.bob.event_stamps,[dm,group])


class SQLiteScope(EventScope,TestCase):
    fixture=fixture.Channels


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL")
class PostgresScope(EventScope,TestCase):
    fixture=fixture.PostgresChannels
