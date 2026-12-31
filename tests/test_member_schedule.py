"""Independent members never inherit a hosted model schedule."""
from unittest import TestCase

from studio import org_store as store
from tests.signed_service_fixture import SignedServiceHistory


class MemberSchedule(TestCase):
    def test_current_independent_messages_do_not_project_old_model_wake_as_activity(self):
        import json
        from studio import cloud
        f=SignedServiceHistory(self)
        with store.database(f.path) as db:
            self.assertFalse(db.execute("""SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema()
                  AND table_name='org_minds' AND column_name='next_at'""").fetchone())
        response=cloud.Service.owner_action(f.service,"messages",{},f.actor)
        self.assertEqual(response.status_code,200)
        page=json.loads(response.body)
        self.assertNotIn("schedule",page)
        self.assertNotIn("schedule",page.get("preferences",{}))
        self.assertFalse(f.rows("SELECT 1 WHERE to_regclass('org_turns') IS NOT NULL"))
