"""Independent members never inherit a hosted model schedule."""
from unittest import TestCase

from studio import org_store as store
from tests.signed_service_fixture import SignedServiceHistory


class MemberSchedule(TestCase):
    def test_current_independent_messages_do_not_project_old_model_wake_as_activity(self):
        import json
        from studio import cloud
        f=SignedServiceHistory(self)
        with store.database(f.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=%s WHERE id=%s",(f.now+1800,f.actor))
        response=cloud.Service.owner_action(f.service,"messages",{},f.actor)
        self.assertEqual(response.status_code,200)
        page=json.loads(response.body)
        self.assertNotIn("schedule",page)
        self.assertNotIn("schedule",page.get("preferences",{}))
        self.assertFalse(f.rows("SELECT 1 FROM org_turns"))
