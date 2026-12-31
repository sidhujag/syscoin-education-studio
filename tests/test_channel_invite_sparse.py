"""Bound the real signed invitation inbox by a complete small set of rooms."""
import json
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from studio import org_agent_chat, org_store as store
from studio.client_invites import TTL
from tests import test_agent_chat
from tests.independent_fixtures import place
from tests.native_signed_checks import advance_identity, measured, relations


class Scenario:
    def setUp(self):
        self.fixture=f=self.fixture_type()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.team=f.team
        self.sender,self.target=f.ada,f.bob
        self.serial=0
        self.contact=f.contact(self.sender,self.target)

    def invite(self, title=None, *, room=None):
        self.serial+=1
        if room is None:
            room=self.sender.chat.create(title,operation=f"room-{self.serial}")["group_id"]
        receipt=self.sender.chat.invite(self.sender.chat.get(room),self.contact,operation=f"invite-{self.serial}")
        return room,receipt["invitation"]

    def archive(self, source, rooms, state):
        # Use a genuine signed invitation as the retained schema template.
        # Simulate successive expired/declined invitations in the same rooms,
        # long after their creation, without thousands of unnecessary SDK hops.
        count=12000
        with self.team.db() as db:
            invite=dict(db.execute("SELECT * FROM org_channel_invites WHERE event=%s",(source,)).fetchone())
            event=dict(db.execute("SELECT * FROM org_events WHERE id=%s",(source,)).fetchone())
            payload=json.loads(db.execute("SELECT payload FROM org_coord_events WHERE event=%s",(source,)).fetchone()[0])
            audience=list(db.execute("SELECT applicant,pin FROM org_coord_audience WHERE event=%s",(source,)))
            start=db.execute("SELECT max(id) FROM org_events").fetchone()[0]+1
            keys=range(start,start+count)
            def at(k):
                return self.team.now-(count//len(rooms)-(k-start)//len(rooms)+3)*TTL
            db.executemany("INSERT INTO org_events("+",".join(event)+") VALUES("+",".join("%s" for _ in event)+")",
                (tuple(dict(event,id=k,created_at=at(k))[field] for field in event) for k in keys))
            advance_identity(db,"org_events")
            db.executemany("INSERT INTO org_coord_events(event,payload) VALUES(%s,%s)",
                ((k,store.compact(dict(payload,object=f"group:{rooms[(k-start)%len(rooms)]}",expires=at(k)+TTL))) for k in keys))
            db.executemany("INSERT INTO org_coord_audience VALUES(%s,%s,%s)",((a,k,pin) for k in keys for a,pin in audience))
            db.executemany("INSERT INTO org_channel_invites("+",".join(invite)+") VALUES("+",".join("%s" for _ in invite)+")",
                (tuple(dict(invite,event=k,room=rooms[(k-start)%len(rooms)],expires=at(k)+TTL,state=state)[field]
                       for field in invite) for k in keys))

    def inbox(self, before=0, *, complete=True):
        original=store.database
        work,sql=[],[]
        @contextmanager
        def counted(path,write=False,**options):
            with original(path,write=write,**options) as db, measured(db,work=work,sql=sql):
                yield db
        with patch.object(store,"database",counted):
            page=self.target.chat.invitations(before=before)
        query=[q for q in sql if "SELECT * FROM org_channel_invites" in q and "ORDER BY event DESC" in q]
        self.assertEqual(len(query),1)
        self.assertEqual("AND room IN" in query[0],complete)
        self.assertFalse(any(q.lstrip().upper().startswith(("CREATE INDEX","CREATE TABLE","DROP INDEX")) for q in sql))
        return page,sum(work)

    def test_sparse_invite_history_and_exact_dense_fallback(self):
        f,p=self.fixture,self.team
        with store.database(p.path) as db:
            self.assertIn("org_channel_invite_room",relations(db,"i"))
        self.assertEqual(self.target.chat.invitations(),dict(items=[],before=0))
        room1,declined=self.invite("Previously declined")
        self.target.chat.decline(declined,operation="decline-old")
        room2,expired=self.invite("Previous expiry")
        self.team.now+=TTL+1
        rooms=[room1,room2]+[self.invite(f"Earlier room {i}")[0] for i in range(14)]
        p.now+=(12000//len(rooms)+5)*TTL
        self.archive(expired,rooms,"pending")
        self.archive(declined,rooms,"declined")
        room,fresh=self.invite("Fresh after archive")
        with p.db() as db:
            db.execute("ANALYZE")
        page,work=self.inbox()
        self.assertEqual([r["id"] for r in page["items"]],[fresh])
        self.assertEqual(page["before"],0)
        self.assertEqual(self.inbox(before=fresh)[0],dict(items=[],before=0))
        self.assertEqual(f.dan.chat.invitations(),dict(items=[],before=0))
        self.assertRaises(ValueError,self.target.chat.get,room)

        # A removed optional index changes only the native planner's path,
        # not the complete selected-room predicate, preview or read-only scope.
        with p.db() as db:
            db.execute("DROP INDEX org_channel_invite_room")
        unindexed,unindexed_work=self.inbox()
        self.assertEqual(unindexed,page)
        self.assertLess(work,unindexed_work//2)
        with store.database(p.path) as db:
            self.assertNotIn("org_channel_invite_room",relations(db,"i"))
        # A fresh invitation still works without repairing the dropped index.
        self.sender.chat.withdraw(fresh,operation="withdraw-fresh")
        _,fresh=self.invite(room=room)
        page,_=self.inbox()
        self.assertEqual([r["id"] for r in page["items"]],[fresh])
        invitation=page["items"][0]
        with p.db() as db:
            self.assertNotIn("org_channel_invite_room",relations(db,"i"))
            org_agent_chat.install(db)
            self.assertIn("org_channel_invite_room",relations(db,"i"))
        self.assertEqual(self.inbox()[0],page)

        # Changing the target's real placement cannot revive an old room
        # invitation just because the group is in the complete probe set.
        offer=f.lead.work.placements()
        ids={r["name"]:r["application"] for r in offer["packet"]["applications"]}
        p.now+=1
        f.lead.work.place(offer,dict(partial=True,placements=[place(ids["Bob"],ids["Cam"],"community",role="Build investigator")]),operation="move-target")
        self.assertEqual(self.inbox()[0],dict(items=[],before=0))
        self.assertRaises(ValueError,self.target.chat.accept,invitation,operation="stale-accept")
        self.sender=f.cam
        self.contact=f.contact(self.sender,self.target)
        # Exactly 20 rooms still form a complete seek. Beyond that the old
        # ordered stream preserves both pages through the exclusive cursor.
        current=[self.invite(f"New manager room {i}")[1] for i in range(3)]
        self.assertEqual([r["id"] for r in self.inbox()[0]["items"]],current[::-1])
        current.extend(self.invite(f"More manager room {i}")[1] for i in range(20))
        first,_=self.inbox(complete=False)
        self.assertEqual([r["id"] for r in first["items"]],current[:2:-1])
        self.assertEqual(first["before"],current[3])
        last,_=self.inbox(before=first["before"],complete=False)
        self.assertEqual([r["id"] for r in last["items"]],current[:3][::-1])
        self.assertEqual(last["before"],0)


class SparseInvites(Scenario,TestCase):
    fixture_type=test_agent_chat.Channels

    def setUp(self):
        super().setUp()
        from studio import pg_workspace
        self.assertIsInstance(self.team.path,pg_workspace.Workspace)
