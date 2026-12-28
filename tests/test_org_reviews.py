"""A review is a decision about evidence, independent of time spent or new hires."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tests import historical_brain_fixture as brain
from studio import org_growth as growth, org_reviews as reviews
from studio import org_store as store, org_work
from tests import seeded_roster

NOW=1_800_000_000


def packet(db,actor,now):
    who=store.member(db,actor)
    context,schema,_=brain.prepare(db,who,{},now)
    reviews.attach(db,who,now,context,schema)
    return context


def assess(item,choice="continue"):
    return dict(member_id=item["id"],receipt=item["receipt"],outcome=choice,
                reason="Compare with another example from the release notes.")


def submit(db,actor,now,context,answers):
    key=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                    VALUES(?,1,?,?,'fixture','completed')""",(actor,now,now+60)).lastrowid
    when=reviews.record(db,store.member(db,actor),now,key,context,dict(assessments=answers),now+reviews.INTERVAL)
    db.execute("UPDATE org_minds SET review_at=? WHERE id=?",(when,actor))
    return when


class Reviews(TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"staff.sqlite"
        seeded_roster.init(self.path,NOW-30)
        with store.database(self.path,write=True) as db:
            reviews.install(db)
            db.execute("UPDATE org_minds SET review_at=? WHERE id IN "
                       "(SELECT id FROM org_members WHERE rank!='staff')",(NOW,))
            db.execute("UPDATE org_control SET staffing=1")


class RetiredHostedHiring(TestCase):
    def test_retired_expert_hire_no_longer_creates_a_hosted_role(self):
        workspace=seeded_roster.init(self,now=NOW-30)
        with store.database(workspace,write=True) as db:
            before=db.execute("SELECT count(*) FROM org_members").fetchone()[0]
            with self.assertRaises(ValueError):
                store.hire(db,NOW,store.member(db,"engineering-team"),"expert",
                           role="Dev toolchain compiler reviewer")
            self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0],before)
            self.assertFalse(db.table_exists("org_assessments"))
