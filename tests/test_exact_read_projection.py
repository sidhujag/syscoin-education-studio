"""Actual signed exact-read parity and native roster work, no providers."""
from base64 import b64decode
from unittest import TestCase
from unittest.mock import patch

from studio import org_arrival_mail as mail
from tests import test_agent_channel_media as channel, test_arrival_context as owner
from tests import test_arrival_media as uploads, test_agent_mail_media as worker
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import is_pure_read, measure_reads, plan_blocks


def roster(f, size, count):
    with f.p.db() as db:
        active=db.execute("SELECT count(*) FROM org_members WHERE active=1").fetchone()[0]
        add=max(0,size-active)
        db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
            personality,interests,active,created_at)
            VALUES(%s,'coordinator','studio','staff',%s,'Fixture reviewer','Global','','',1,%s)""",
            [(f"exact-read-{count+i}",f"Unrelated member {count+i}",f.p.now) for i in range(add)])
        db.execute("ANALYZE org_members,org_reading,org_events")
        eligible=db.execute("""SELECT count(*) FROM org_members m WHERE active=1
            AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id)""").fetchone()[0]
    return count+add,eligible


def measured(read):
    with measure_reads() as work:
        result=read()
    plans=[p for q,p in zip((q for q in work.statements if is_pure_read(q)),work.plans)
           if "a.id AS arrival_id" in q and "FROM org_members m LEFT JOIN LATERAL" in q]
    return result, (sum(p["Actual Rows"] for p in plans),sum(plan_blocks(p) for p in plans),
                    work.blocks,len(work.statements),len(plans))


def full_question():
    # Restore both parts of the historical measurement. Requesting the
    # offer alone now reuses the owner DM's narrow receiving seat.
    original=mail._question
    audience=mail._card_audience
    def full_audience(db, now, applicant, room, *, scope=None):
        if room is None and getattr(scope, "narrow", False):
            scope=None  # Let the original audience check build its full scope.
        return audience(db, now, applicant, room, scope=scope)
    def with_offer(*args, **kwargs):
        kwargs["source_only"]=False
        with patch.object(mail, "_card_audience", full_audience):
            return original(*args,**kwargs)
    return patch.object(mail,"_question",side_effect=with_offer)


class ExactReadProjection(TestCase):
    def compare(self,f,reads):
        count=0
        samples=[]
        for size in (10,100,1000):
            count,active=roster(f,size,count)
            for label,read in reads:
                with full_question():
                    read()
                    old=measured(read)
                with patch.object(mail, "_card_audience", side_effect=AssertionError("Source-only read requested a card")):
                    read()
                    new=measured(read)
                self.assertEqual(old[0],new[0],label)
                self.assertEqual(old[1][4]-new[1][4],1,(label,old[1],new[1]))
                self.assertEqual(old[1][0]-new[1][0],active,(label,old[1],new[1]))
                if size==1000:
                    self.assertLess(new[1][2],old[1][2],(label,old[1],new[1]))
                samples.append((size,label,old[1],new[1]))
        print("EXACT_READ_SOURCE_ONLY_WORK",samples,flush=True)

    def test_owner_lookup_exact_read_parity_and_real_roster_work(self):
        f=setup_fixture(self,owner.Context())
        source=f.ask(f.bob)
        def read(lookup):
            return f.call(f.bob,"poll",dict(source,lookup=lookup))
        reads=[("owner worklog",lambda:read(owner.WORK)),
               ("owner resources",lambda:read(dict(action="resources")))]
        self.compare(f,reads)
        page,reply=f.read(f.bob,source,owner.WORK)
        with full_question():
            self.assertEqual(read(owner.WORK)["page"],page)
            self.assertRaises(ValueError,f.call,f.dan,"poll",dict(source,lookup=owner.WORK))
            self.assertRaises(ValueError,f.call,f.bob,"poll",dict(source,source="0"*64,lookup=owner.WORK))
        # Delivery still uses the ordinary full source/path and exact proof.
        sent=f.call(f.bob,"deliver",reply)
        self.assertEqual(f.call(f.bob,"deliver",reply),sent)
        self.assertRaises(ValueError,read,owner.WORK)
        with full_question():
            self.assertRaises(ValueError,read,owner.WORK)

    def test_group_image_preview_and_recheck_exact_native_roster_work(self):
        c=setup_fixture(self,channel.Channel())
        f=c.f
        source=c.source()
        def preview():
            return f.call(f.bob,"poll",dict(source,preview=0))
        def check():
            return f.call(f.bob,"poll",dict(source,preview_check=True))
        self.assertEqual(b64decode(preview()["preview"],validate=True),uploads.JPEG)
        self.assertEqual(check(),source)
        self.compare(f,[("group preview",preview),("group preview check",check)])
        for use_full in (False,True):
            from contextlib import nullcontext
            with full_question() if use_full else nullcontext():
                self.assertRaises(ValueError,f.call,f.dan,"poll",dict(source,preview=0))
                self.assertRaises(ValueError,f.call,f.bob,"poll",dict(source,source="0"*64,preview_check=True))
        c.files.add(source["event"],worker._VIDEO,mime="video/webm")
        self.assertRaises(ValueError,preview)
        self.assertRaises(ValueError,check)
        with full_question():
            self.assertRaises(ValueError,preview)
            self.assertRaises(ValueError,check)
        # The new exact media source is still eligible and keeps its bytes.
        fresh=f.request(f.bob,source["event"])
        self.assertNotEqual(fresh,source)
        expected=f.call(f.bob,"poll",dict(fresh,preview=0))
        with full_question():
            self.assertEqual(f.call(f.bob,"poll",dict(fresh,preview=0)),expected)
            self.assertEqual(f.call(f.bob,"poll",dict(fresh,preview_check=True)),fresh)
