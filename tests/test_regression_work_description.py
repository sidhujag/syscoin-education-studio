"""No provider execution: exact text limit plus historical rejection projections."""
from unittest import TestCase

from studio import cloud_briefing, cloud_view, org_store as store, org_work
from tests import historical_workspace_fixture as fixture

CAUSE = "The work description exceeds 4500 characters."


class WorkDescriptionLimit(TestCase):
    def setUp(self):
        self.f = fixture.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def reject(self, body):
        f=self.f
        with self.assertRaises(store.TextLengthError) as caught:
            org_work.prepare(dict(fixture.BRIEF,body=body,fixture="",revision_of=0),None)
        err=caught.exception
        self.assertEqual((err.label,err.limit,err.length),("work description",4500,len(body.strip())))
        self.assertNotIn(body.strip()[:40],str(err))
        # Prior stored count/cause only. No call or rejected private bytes are
        # necessary to render the earlier interruption.
        with store.database(f.path,write=True) as db:
            key=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,sent_at,
                finished_at,input_tokens,output_tokens,result,charged)
                VALUES('engineering',1,%s,%s,%s,'failed',%s,%s,1,1,%s,1) RETURNING id""",
                (f.now,f.now+60,"historical",f.now,f.now,f"Turn rejected. {CAUSE} No changes applied.")).fetchone()[0]
            db.execute("""CREATE TABLE IF NOT EXISTS org_work_lengths(
                turn BIGINT PRIMARY KEY REFERENCES org_turns(id),field TEXT NOT NULL,measured INTEGER NOT NULL,maximum INTEGER NOT NULL)""")
            db.execute("INSERT INTO org_work_lengths VALUES(%s,%s,%s,%s)",(key,err.label,err.length,err.limit))
        self.assertFalse(f.rows("SELECT id FROM org_work"))
        notices=[r["title"] for r in cloud_briefing.read(f.swarm,now=f.now)["items"]
                   if r["category"]=="Turn" and r["lead_id"]=="engineering"]
        self.assertEqual(len(notices),1)
        self.assertNotIn(body.strip()[:40],notices[0])
        f.request.assert_not_called()
        return notices[0]

    def test_one_character_over_then_exactly_at_limit(self):
        f=self.f
        body="word " * 899 + "draft!"
        self.assertEqual(len(body),4501)
        self.assertIn("Received 4501 characters. Remove 1 character.",self.reject(body))
        f.now+=900
        f.restart()
        spec=org_work.prepare(dict(fixture.BRIEF,body=body[:-1],fixture="",revision_of=0),None)
        with store.database(f.path,write=True) as db:
            org_work.save(db,f.now,store.member(db,"engineering"),spec,[])
            db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,finished_at)
                VALUES('engineering',1,%s,%s,%s,'completed',%s)""",(f.now,f.now+60,"historical",f.now))
        self.assertEqual(f.one("SELECT body FROM org_work")[0],body[:-1])
        self.assertFalse([r for r in cloud_briefing.read(f.swarm,now=f.now)["items"] if r["category"]=="Turn"])

    def test_count_uses_trimmed_characters_and_reports_full_excess(self):
        body="  " + "écho " * 899 + "draft!!  "
        self.assertEqual(len(body.strip()),4502)
        self.assertIn("Received 4502 characters. Remove 2 characters.",self.reject(body))

    def test_latest_rejection_has_only_counts_and_fixed_public_fields(self):
        self.reject("x"*4501)
        self.f.now+=900
        title=self.reject("y"*12000)
        self.assertEqual(title,f"{CAUSE} Received 12000 characters. Remove 7500 characters.")
        self.f.restart()
        activity=cloud_view.snapshot(self.f.swarm,now=self.f.now)["activity"]
        for entry in activity:
            self.assertEqual(set(entry),{"id","member_id","kind","at"})
