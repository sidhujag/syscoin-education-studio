"""Ordinary signed inbox reads transfer one visible-page batch at a time."""
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from studio.pg_org import Database
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import advance_fixture_identity
from tests.test_event_replay import Events


class NativeInboxBuffer(TestCase):
    def test_large_unread_inbox_keeps_exact_page_and_rejected_prefix(self):
        f=setup_fixture(self,Events())
        original_text="Original current owner question."
        original=f.dm(original_text)
        actor=f.member
        body="Synthetic retained owner question. "+"x"*900

        def incoming(query):
            return (isinstance(query,str)
                    and "FROM org_events e JOIN org_chat_log l ON l.event_id=e.id" in query
                    and "e.peer_id=%s AND e.unread=1" in query)

        def read(call):
            stream,execute=Database.stream,Database.execute
            streams,exact=[],[]
            @contextmanager
            def observed(db,query,params=None):
                if not incoming(query):
                    with stream(db,query,params) as cursor:
                        yield cursor
                    return
                sample=dict(rows=0,body_bytes=0,batches=[],closed=False)
                streams.append(sample)
                with stream(db,query,params) as cursor:
                    class Batches:
                        def fetchmany(self,size):
                            rows=cursor.fetchmany(size)
                            sample["batches"].append(size)
                            sample["rows"]+=len(rows)
                            sample["body_bytes"]+=sum(len(row["body"].encode()) for row in rows)
                            return rows
                    yield Batches()
                sample["closed"]=True
            def ordinary(db,query,params=None):
                if incoming(query):
                    exact.append(query)
                return execute(db,query,params)
            with patch.object(Database,"stream",observed),patch.object(Database,"execute",ordinary):
                result=call()
            return result,streams,exact

        def inbox(ids,rows,bytes_read):
            result,streams,exact=read(lambda:f.client.inbox()["result"])
            self.assertEqual([m["id"] for m in result["messages"]],ids)
            self.assertEqual(exact,[])
            self.assertEqual(len(streams),1)
            sample=streams[0]
            self.assertTrue(sample["closed"])
            self.assertEqual(sample["rows"],rows)
            self.assertEqual(sample["body_bytes"],bytes_read)
            self.assertTrue(all(size==12 for size in sample["batches"]))
            return result

        inbox([original],1,len(original_text.encode()))
        with f.team.db() as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            tail=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            count=12000
            db.executemany("""INSERT INTO org_events(id,member_id,peer_id,kind,title,body,created_at,unread)
                VALUES(%s,'owner',%s,'message','Synthetic question',%s,%s,1)""",
                ((tail+i+1,actor,body,f.team.now) for i in range(count)))
            db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",
                ((tail+i+1,"dm:"+actor) for i in range(count)))
            advance_fixture_identity(db,"org_events")
        inbox([original,*range(tail+1,tail+12)],12,len(original_text.encode())+11*len(body.encode()))

        # A damaged stored control character is rejected by current mail
        # validation, even when the raw event is still an unread candidate.
        # Preserve byte sizes and require the same bounded visible-page walk.
        with f.team.db() as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            db.executemany("UPDATE org_events SET body=chr(1)||substr(body,2) WHERE id=%s",
                ((key,) for key in [original,*range(tail+1,tail+25)]))
        first=tail+25
        page=inbox(list(range(first,first+12)),48,len(original_text.encode())+47*len(body.encode()))

        history,streams,exact=read(lambda:f.client.events(after=original-1,limit=7))
        self.assertEqual([e["id"] for e in history["events"]],list(range(first,first+7)))
        self.assertTrue(history["more"])
        self.assertEqual(exact,[])
        self.assertEqual(len(streams),1)
        self.assertTrue(streams[0]["closed"])
        self.assertEqual(streams[0]["rows"],40)
        self.assertEqual(streams[0]["batches"],[8]*5)

        stamps,streams,exact=read(lambda:f.client.event_stamps([original,first]))
        self.assertEqual(set(stamps),{first})
        self.assertEqual(streams,[])
        self.assertEqual(len(exact),1)
        self.assertIn("e.id IN (SELECT value::bigint",exact[0])

        message=page["messages"][0]
        receipt,streams,exact=read(lambda:f.client.reply(first,"Synthetic exact answer.",source=message["source"])["result"])
        self.assertEqual(receipt["state"],"delivered")
        self.assertGreater(receipt["event"],first)
        self.assertEqual(streams,[])
        self.assertEqual(len(exact),1)
        self.assertIn("e.id=%s",exact[0])
