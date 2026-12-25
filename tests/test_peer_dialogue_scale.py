"""Current signed conversation heads stay bounded by threads, not retained posts."""
import os
from unittest import TestCase, skipUnless

from studio import org_chat, org_peer_dialogue as dialogue, org_store as store
from tests import test_agent_chat as channels


class Scale:
    def setUp(self):
        f = self.f = self.fixture()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def read(self, **options):
        f = self.f
        with store.database(f.team.path) as db:
            db.execute("PRAGMA query_only=ON")
            request = dict(action="conversations",**options)
            dialogue.read(db,"coordinator",f.team.now,request)
            ticks = []
            db.set_progress_handler(lambda: ticks.append(1) or 0,100)
            try:
                page = dialogue.read(db,"coordinator",f.team.now,request)
            finally:
                db.set_progress_handler(None,0)
            return page,len(ticks)

    def retained(self, sender, peer, kind, thread):
        # Bulk insert ordinary retained events using the same indexed thread
        # mapping as live messages; avoid thousands of signed transport calls.
        with self.f.team.db() as db:
            base = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            db.execute("""WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<4000)
                INSERT INTO org_events(id,member_id,peer_id,kind,title,body,created_at)
                SELECT ?+i,?,?,?,'Build notes','Packaging history '||i,? FROM n""",
                (base,sender,peer,kind,self.f.team.now))
            db.execute("""INSERT INTO org_chat_log(event_id,thread,inferred)
                SELECT id,?,0 FROM org_events WHERE id>? AND id<=?""",(thread,base,base+4000))

    def test_short_index_seeks_exact_eligible_heads(self):
        f = self.f
        a,b,c,d = (f.ids[n] for n in ("Ada","Bob","Cam","Dan"))
        pair,quiet = org_chat.pair(a,b),org_chat.pair(c,d)
        room = f.create()
        ref = "group:"+str(room)
        f.join(room,f.ada,f.bob)
        prejoin = f.ada.chat.post(f.ada.chat.get(room),"Private packaging before coordinator joined.",
                                  operation="prejoin")["event_id"]
        f.join(room,f.ada,f.lead,"lead")
        hidden_room = f.create(f.cam)
        f.join(hidden_room,f.cam,f.dan,"hidden-invite")
        f.cam.chat.post(f.cam.chat.get(hidden_room),"Packaging in another closed audience.",operation="hidden")
        f.dan.post(c,"Packaging quiet team report.",operation="quiet-first")
        f.ada.chat.post(f.ada.chat.get(room),"Packaging visible group report.",operation="visible-first")
        pair_first = f.bob.post(a,"Packaging current pair report.",operation="pair-first")["result"]["event"]
        small,small_work = self.read()
        self.assertEqual({item["thread"] for item in small["items"]},{pair,quiet,ref})

        self.retained(d,c,"handoff",quiet)
        quiet_id = f.dan.post(c,"Packaging quiet team's last report.",operation="quiet-last")["result"]["event"]
        self.retained(a,None,"group",ref)
        visible = f.ada.chat.post(f.ada.chat.get(room),"Packaging shared result.",operation="visible-last")["event_id"]
        self.retained(b,a,"handoff",pair)
        latest = f.bob.post(a,"Packaging pair result.",operation="pair-last")["result"]["event"]
        self.retained("owner",a,"message","dm:"+a)
        with f.team.db() as db:
            store.event(db,f.team.now+1,b,"handoff","Future","Packaging next day.",peer=a)
            inferred = store.event(db,f.team.now,b,"handoff","Old inference","Packaging unconfirmed.",peer=a)
            db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=?",(inferred,))
            hidden = store.event(db,f.team.now,a,"group","Release discussion","Packaging prejoin branch.",
                                 reply_to=prejoin)
            db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(?,?)",(hidden,ref))

        page,work = self.read()
        self.assertEqual([i["id"] for i in page["items"]],[latest,visible,quiet_id])
        self.assertEqual(page["before"],0)
        self.assertLess(work,small_work+30)
        self.assertEqual([i["id"] for i in self.read(before=latest)[0]["items"]],[visible,quiet_id])
        self.assertEqual(self.read(query="PACKAGING")[0],page)
        self.assertEqual(self.read(query="not in any observation")[0]["items"],[])
        self.assertEqual([i["id"] for i in self.read(query="current pair report")[0]["items"]],[pair_first])
        self.assertEqual(self.read(query="current pair report",before=pair_first)[0]["items"],[])
        self.assertEqual(self.read(thread=pair)[0]["items"][0]["id"],latest)
        self.assertEqual(f.lead.work.conversations(),page)
        with self.assertRaises(ValueError):
            f.bob.work.conversations()

        # A held current head has to fall back within the same thread without
        # widening the audience or reviving a hidden prior branch.
        with f.team.db() as db:
            db.execute("INSERT INTO org_held_events VALUES(?,?)",(visible,f.team.now+60))
        held,_ = self.read()
        self.assertEqual({i["thread"] for i in held["items"]},{pair,quiet,ref})
        self.assertNotIn(visible,[i["id"] for i in held["items"]])
        self.assertNotIn(hidden,[i["id"] for i in held["items"]])
        with f.team.db() as db:
            db.execute("DELETE FROM org_held_events WHERE event_id=?",(visible,))
        f.lead.chat.leave(f.lead.chat.get(room),operation="leave")
        self.assertEqual([i["id"] for i in self.read()[0]["items"]],[latest,quiet_id])
        f.join(room,f.ada,f.lead,"lead-rejoin")
        self.assertEqual([i["id"] for i in self.read()[0]["items"]],[latest,quiet_id])
        visible = f.ada.chat.post(f.ada.chat.get(room),"Packaging new shared result.",operation="after-rejoin")["event_id"]
        self.assertEqual([i["id"] for i in self.read()[0]["items"]],[visible,latest,quiet_id])
        with f.team.db() as db:
            # More than one page of normal owner-created shared groups uses
            # the ordinary event-order scan and the same before cursor.
            extra = []
            for i in range(6):
                group = org_chat.change(db,f.team.now,dict(action="create_group",title=f"Review {i}",
                                            members=[a,b]))["group_id"]
                extra.append(org_chat.post(db,f.team.now,dict(group_id=group,revision=1,
                                            body=f"Packaging extra review {i}."))["event_id"])
        full,_ = self.read()
        self.assertEqual([i["id"] for i in full["items"]],[*reversed(extra),visible,latest])
        self.assertEqual(full["before"],latest)
        older,_ = self.read(before=full["before"])
        self.assertEqual([i["id"] for i in older["items"]],[quiet_id])
        self.assertEqual(older["before"],0)


class SQLite(Scale,TestCase):
    fixture = channels.Channels


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use an isolated PostgreSQL workspace.")
class Postgres(Scale,TestCase):
    fixture = channels.PostgresChannels
