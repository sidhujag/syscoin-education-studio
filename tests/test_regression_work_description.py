"""No provider execution: exact text limit and safe validation feedback."""
from unittest import TestCase

from studio import cloud_view, org_store as store, org_work
from tests import historical_workspace_fixture as fixture

CAUSE = "Use up to 4500 characters for work description."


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
        self.assertEqual(str(err),CAUSE)
        self.assertFalse(f.rows("SELECT id FROM org_work"))
        f.request.assert_not_called()
        return err.length - err.limit

    def test_one_character_over_then_exactly_at_limit(self):
        f=self.f
        body="word " * 899 + "draft!"
        self.assertEqual(len(body),4501)
        self.assertEqual(self.reject(body),1)
        f.now+=900
        f.restart()
        spec=org_work.prepare(dict(fixture.BRIEF,body=body[:-1],fixture="",revision_of=0),None)
        with store.database(f.path,write=True) as db:
            org_work.save(db,f.now,store.member(db,"engineering"),spec,[])
        self.assertEqual(f.one("SELECT body FROM org_work")[0],body[:-1])

    def test_count_uses_trimmed_characters_and_reports_full_excess(self):
        body="  " + "écho " * 899 + "draft!!  "
        self.assertEqual(len(body.strip()),4502)
        self.assertEqual(self.reject(body),2)

    def test_latest_rejection_has_only_counts_and_fixed_public_fields(self):
        self.reject("x"*4501)
        self.f.now+=900
        self.assertEqual(self.reject("y"*12000),7500)
        self.f.restart()
        activity=cloud_view.snapshot(self.f.swarm,now=self.f.now)["activity"]
        for entry in activity:
            self.assertEqual(set(entry),{"id","member_id","kind","at"})
