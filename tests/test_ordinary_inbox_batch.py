"""Ordinary signed direct inbox shares exact batch source validation."""
from contextlib import contextmanager
from inspect import getsource
from itertools import chain
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch

from studio import org_arrival_mail as mail, org_arrival_media, org_chat, org_chat_sources, org_replies, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import advance_fixture_identity, measure_reads
from tests.test_agent_chat import Channels
from tests.test_event_replay import Events


# Only restore the exact old direct-iteration source; do not replace any
# authority checks, signed transport, storage, cursor or projection.
_OLD="        rows = cursor if exact else chain.from_iterable(iter(lambda: cursor.fetchmany(limit or _PAGE), []))\n        # Exact signed stamp requests bound the selected rows. Normal inbox and\n        # cursor replay keep their original streaming checks.\n        current=None\n        if replay_after is not None and candidates is not None and not media:\n            rows=list(rows)\n            current=_current_direct(db,now,[r for r in rows\n                if r[\"thread\"]==(\"dm:\"+actor if r[\"sender\"]==\"owner\" else org_chat.pair(actor,r[\"sender\"]))\n                and r[\"sender\"]!=actor])"
_NEW="        current=None\n        def current_batch(rows):\n            return _current_direct(db,now,[r for r in rows\n                if r[\"thread\"]==(\"dm:\"+actor if r[\"sender\"]==\"owner\" else org_chat.pair(actor,r[\"sender\"]))\n                and r[\"sender\"]!=actor])\n\n        def batches():\n            nonlocal current\n            for batch in iter(lambda: cursor.fetchmany(limit or _PAGE), []):\n                # Ordinary inbox uses the same exact source checks as signed\n                # stamp replay, bounded to the already fetched page batch.\n                if replay_after is None:\n                    current=current_batch(batch)\n                yield from batch\n\n        rows = cursor if exact else batches()\n        if replay_after is not None and candidates is not None and not media:\n            rows=list(rows)\n            current=current_batch(rows)"


@contextmanager
def original_inbox():
    source=getsource(mail._incoming)
    assert source.count(_NEW)==1
    namespace=dict(vars(mail),chain=chain)
    exec(compile(source.replace(_NEW,_OLD,1),"<original direct inbox>","exec"),namespace)
    with patch.object(mail,"_incoming",side_effect=namespace["_incoming"]):
        yield


class OrdinaryInboxBatch(TestCase):
    def compare(self, label, call, count, *, batches=True):
        start=perf_counter()
        with original_inbox(),measure_reads() as before:
            old=call()
        old_s=perf_counter()-start
        start=perf_counter()
        with patch.object(mail,"_current_direct",wraps=mail._current_direct) as checked,measure_reads() as after:
            actual=call()
        new_s=perf_counter()-start
        self.assertEqual(actual,old)
        if batches:
            self.assertTrue(checked.call_count)
            self.assertTrue(all(len(c.args[2])<=12 for c in checked.call_args_list))
        print("ORDINARY_INBOX_BATCH_PG",dict(operation=label,unread=count,
            before=dict(queries=len(before.statements),blocks=before.blocks,traced_s=round(old_s,4)),
            after=dict(queries=len(after.statements),blocks=after.blocks,traced_s=round(new_s,4)),
            batches=[len(c.args[2]) for c in checked.call_args_list]),flush=True)
        if count>12:
            self.assertLess(after.blocks,before.blocks)
            self.assertLess(len(after.statements),len(before.statements))
        return actual

    def test_sparse_and_dense_signed_current_pages_keep_exact_order_and_receipt(self):
        f=setup_fixture(self,Events())
        original=f.dm("Original current owner question.")
        initial=self.compare("sparse",lambda:f.client.inbox()["result"],1)
        self.assertEqual([m["id"] for m in initial["messages"]],[original])
        actor=f.member
        body="Synthetic retained owner question. "+"x"*900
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
            db.execute("ANALYZE org_events,org_chat_log,org_chat_routes,org_members")
        dense=self.compare("dense first page",lambda:f.client.inbox()["result"],count+1)
        self.assertEqual([m["id"] for m in dense["messages"]],[original,*range(tail+1,tail+12)])
        with f.team.db() as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            bad=[original,*range(tail+1,tail+25),tail+27,tail+40]
            db.executemany("UPDATE org_events SET body=chr(1)||substr(body,2) WHERE id=%s",
                           ((key,) for key in bad))
            db.execute("UPDATE org_chat_log SET thread=%s WHERE event_id=%s",("dm:coordinator",tail+31))
        expected=[key for key in range(tail+25,tail+45) if key not in (tail+27,tail+31,tail+40)][:12]
        rejected=self.compare("dense rejected prefix and late invalid",lambda:f.client.inbox()["result"],count+1)
        self.assertEqual([m["id"] for m in rejected["messages"]],expected)
        pending=rejected["messages"][0]
        self.assertEqual(f.client.exchange("poll",dict(event=pending["id"],source=pending["source"]))["messages"],[pending])
        result=f.client.reply(pending["id"],"Synthetic exact answer.",source=pending["source"])["result"]
        self.assertEqual(result["state"],"delivered")
        self.assertEqual(f.reopen().reply(pending["id"],"Synthetic exact answer.",source=pending["source"])["result"],result)
        with f.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_mail WHERE event=%s",(result["event"],)).fetchone()[0],1)

    def test_mixed_sources_retired_sender_group_card_and_media_projection(self):
        f=setup_fixture(self,Channels())
        actor,ada,dan=f.ids["Bob"],f.ids["Ada"],f.ids["Dan"]
        peer=f.ada.post(actor,"Check the current build.",operation="batch-peer",needs_reply=True)["result"]["event"]
        retired=f.dan.post(actor,"Old retired colleague message.",operation="batch-retired",needs_reply=True)["result"]["event"]
        self.assertEqual(f.dan.leave()["state"],"left")
        room=f.ada.chat.create("Current report",operation="batch-room")["group_id"]
        f.join(room,f.ada,f.bob,"batch-join")
        group=f.ada.chat.post(f.ada.chat.get(room),"Check the current report.",
                               operation="batch-group",mentions=[actor])["event_id"]
        with f.team.db() as db:
            owner=store.event(db,f.team.now,"owner","message","Question","Show a private report.",peer=actor,notify=True)
            marked=store.event(db,f.team.now,"owner","message","Question","Current attachment caption.",peer=actor,notify=True)
            org_arrival_media.mark(db,marked)
            origin=store.event(db,f.team.now,"owner","message","Private direction","Private upstream text.",peer=ada,notify=True)
            stale=store.event(db,f.team.now,ada,"handoff","Prior request","No longer current.",peer=actor,notify=True)
            org_replies._save(db,stale,actor,None,{"event":origin})
            corrected=store.event(db,f.team.now,"owner","message","Updated direction","Replacement.",peer=ada,notify=True,reply_to=origin)
            org_chat_sources.add(db,f.team.now,"owner",corrected,origin)
        def poll():
            response=f.bob.inbox()
            return response["result"],response["groups_after"]
        result,cursor=self.compare("mixed owner peer source",poll,5)
        ids=[m["id"] for m in result["messages"]]
        self.assertIn(owner,ids)
        self.assertIn(peer,ids)
        self.assertLess(ids.index(owner),ids.index(peer))
        self.assertNotIn(retired,ids)
        self.assertNotIn(stale,ids)
        self.assertNotIn(group,ids)
        self.assertNotIn("Private upstream text.",str(result))
        owner_msg=next(m for m in result["messages"] if m["id"]==owner)
        self.assertIn("reply_card",owner_msg)
        self.assertTrue(cursor)
        groups=self.compare("mixed group continuation",
            lambda:f.bob.inbox(groups_after=cursor)["result"],5)
        self.assertIn(group,[m["id"] for m in groups["messages"]])
        self.assertTrue(next(m for m in groups["messages"] if m["id"]==group)["reply_card"])
        # Replay/current stamps are their existing independent source path.
        with original_inbox():
            expected=(f.bob.events(after=0),f.bob.event_stamps([owner,peer,group,marked,retired,stale]))
        actual=(f.bob.events(after=0),f.bob.event_stamps([owner,peer,group,marked,retired,stale]))
        self.assertEqual(actual,expected)
        # Replay visibility may retain an exact historical author; preserve its
        # existing result rather than applying the current inbox rule to history.
        self.assertEqual(f.bob.exchange("poll",dict(event=owner,source=owner_msg["source"]))["messages"],[owner_msg])
        f.team.share(False)
        paused,_=self.compare("mixed paused",poll,5)
        self.assertFalse(any("reply_card" in m for m in paused["messages"]))
        self.assertIn(peer,[m["id"] for m in paused["messages"]])
