"""A stale plain owner message retry is refused only after its exact receipt lookup."""
from unittest import TestCase
from uuid import uuid4

from studio import org_store as store
from tests import test_cloud_discussions as hosted


class OwnerMessageVersion(TestCase):
    def setUp(self):
        self.fixture=hosted.Discussion()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def test_absent_receipt_conflict_and_exact_committed_replay(self):
        f=self.fixture
        for dm in (True,False):
            with self.subTest(dm=dm):
                url="/api/studio?op="+("message" if dm else "group-message")
                target=dict(member_id="protocol") if dm else dict(group_id=f.room,revision=1)
                label="DM" if dm else "channel"
                with store.database(f.path) as db:
                    version=store.settings(db)["version"]
                data=dict(target,version=version,request_id=uuid4().hex,body="Confirmed earlier direction. "+label)
                absent=dict(data,request_id=uuid4().hex,body="Not yet delivered direction. "+label)
                result=f.client.post(url,json=data,headers=f.headers)
                self.assertEqual(result.status_code,200,result.text)
                saved=result.json()
                with store.database(f.path,write=True) as db:
                    db.execute("UPDATE org_control SET version=version+1")
                replay=f.client.post(url,json=data,headers=f.headers)
                self.assertEqual(replay.status_code,200,replay.text)
                self.assertEqual(replay.json(),saved)
                changed=f.client.post(url,json=dict(data,body="Different action."),headers=f.headers)
                self.assertEqual(changed.status_code,409,changed.text)
                self.assertNotIn("code",changed.json())
                rejected=f.client.post(url,json=absent,headers=f.headers)
                self.assertEqual(rejected.status_code,409,rejected.text)
                self.assertEqual(rejected.json().get("code"),"owner_message_version_changed")
                # A request that cannot prove this exact text-only stale
                # integer version must not clear an uncertain receipt.
                for invalid in (dict(absent,version=True),dict(absent,version=str(version)),
                                dict(absent,version=version+2),dict(absent,media=[uuid4().hex])):
                    refused=f.client.post(url,json=invalid,headers=f.headers)
                    self.assertEqual(refused.status_code,409,refused.text)
                    self.assertNotIn("code",refused.json())
                if not dm:
                    audience=f.client.post(url,json=dict(absent,version=version+1,revision=2),headers=f.headers)
                    self.assertEqual(audience.status_code,409,audience.text)
                    self.assertNotEqual(audience.json().get("code"),"owner_message_version_changed")
                with store.database(f.path) as db:
                    self.assertIsNone(db.execute("SELECT request_id FROM org_receipts WHERE request_id=%s",(absent["request_id"],)).fetchone())
                    self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE body=%s",(absent["body"],)).fetchone()[0],0)
                fresh=dict(absent,version=version+1,request_id=uuid4().hex)
                result=f.client.post(url,json=fresh,headers=f.headers)
                self.assertEqual(result.status_code,200,result.text)
                self.assertEqual(f.client.post(url,json=fresh,headers=f.headers).json(),result.json())
                with store.database(f.path) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE body=%s",(fresh["body"],)).fetchone()[0],1)
                    self.assertEqual(db.execute("SELECT count(*) FROM org_receipts WHERE request_id IN (%s,%s)",
                                                (data["request_id"],fresh["request_id"])).fetchone()[0],2)
